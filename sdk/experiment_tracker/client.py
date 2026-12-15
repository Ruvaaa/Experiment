from __future__ import annotations

import os
import time
import uuid
from typing import Any, Mapping
from urllib import error, request
import json
import math
from urllib.parse import urlencode, urlsplit

from . import integrations


class ExperimentTrackerError(RuntimeError):
    pass


class ExperimentTrackerHTTPError(ExperimentTrackerError):
    def __init__(self, message, status=None, response=None):
        super().__init__(message)
        self.status = status
        self.response = response


class Run:
    def __init__(self, client: "ExperimentTracker", run_id: str):
        self.client = client
        self.id = run_id
        self._metric_batch: list[dict[str, Any]] = []
        self._step = 0
        self._epoch_count = 0
        self._latest_metrics: dict[str, int | float] = {}
        self._started_at = time.monotonic()

    def log_params(self, params: Mapping[str, Any]) -> None:
        if not isinstance(params, Mapping):
            raise TypeError("params must be a mapping")
        self.client._request("PATCH", f"/runs/{self.id}", {"hyperparameters": dict(params)})

    def log_config(self, config: Mapping[str, Any]) -> None:
        if not isinstance(config, Mapping):
            raise TypeError("config must be a mapping")
        self.client._request("PATCH", f"/runs/{self.id}", {"model_config": dict(config)})

    def log_metric(self, metrics_or_name: Mapping[str, int | float] | str, value: int | float | None = None, step: int | None = None, epoch: int | None = None, batch_size: int = 100, recorded_at: str | None = None) -> None:
        """Log one named metric or a mapping of metrics."""
        if isinstance(metrics_or_name, Mapping):
            if value is not None:
                raise TypeError("value is only valid when logging a metric name")
            metrics = metrics_or_name
        elif isinstance(metrics_or_name, str) and value is not None:
            metrics = {metrics_or_name: value}
        else:
            raise TypeError("log_metric expects a metric name and value, or a mapping")
        self.log_metrics(metrics, step=step, epoch=epoch, batch_size=batch_size, recorded_at=recorded_at)

    def log_metrics(self, metrics: Mapping[str, int | float], step: int | None = None, epoch: int | None = None, batch_size: int = 100, recorded_at: str | None = None) -> None:
        if not isinstance(metrics, Mapping):
            raise TypeError("metrics must be a mapping")
        if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
            raise ValueError("batch_size must be a positive integer")
        numeric = {}
        for name, value in metrics.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"Metric {name!r} must be a finite number")
            if step is not None and (isinstance(step, bool) or not isinstance(step, int) or step < 0):
                raise ValueError("step must be a non-negative integer")
            numeric[str(name)] = value
        if epoch is not None and (isinstance(epoch, bool) or not isinstance(epoch, int) or epoch < 0):
            raise ValueError("epoch must be a non-negative integer")
        if not numeric:
            raise ValueError("metrics must contain at least one metric")
        point = {"step": step if step is not None else self._step, "metrics": numeric}
        if epoch is not None:
            point["epoch"] = epoch
            self._epoch_count = max(self._epoch_count, epoch)
        if recorded_at is not None:
            point["recorded_at"] = recorded_at
        point["client_event_id"] = str(uuid.uuid4())
        self._metric_batch.append(point)
        self._latest_metrics.update(numeric)
        if step is None:
            self._step += 1
        if len(self._metric_batch) >= batch_size:
            self.flush()

    def flush(self) -> None:
        if not self._metric_batch:
            return
        batch = list(self._metric_batch)
        self.client._request("POST", f"/runs/{self.id}/metrics", {"points": batch})
        self._metric_batch = self._metric_batch[len(batch):]

    def update_status(self, status: str, error_message: str | None = None) -> None:
        if status not in {"queued", "running", "completed", "failed", "cancelled"}:
            raise ValueError("Invalid run status")
        payload: dict[str, Any] = {"status": status}
        if error_message:
            payload["error_message"] = error_message
        self.client._request("PATCH", f"/runs/{self.id}/status", payload)

    def set_metadata(self, model: Any = None, dataset: str | None = None, framework: str | None = None) -> None:
        payload = self.client._metadata_payload(model=model, dataset=dataset, framework=framework)
        if payload:
            self.client._request("PATCH", f"/runs/{self.id}", payload)

    def keras_callback(self) -> Any:
        return integrations.keras_callback(self)

    def transformers_callback(self) -> Any:
        return integrations.transformers_callback(self)

    def lightning_callback(self) -> Any:
        return integrations.lightning_callback(self)

    def fit_sklearn(self, estimator: Any, X: Any, y: Any, *, X_eval: Any, y_eval: Any, dataset: str | None = None, scoring: Any = None) -> Any:
        return integrations.fit_sklearn(self, estimator, X, y, X_eval=X_eval, y_eval=y_eval, dataset=dataset, scoring=scoring)

    def finish(self, status: str = "completed", final_metrics: Mapping[str, int | float] | None = None, error_message: str | None = None, epochs: int | None = None, learning_rate: int | float | None = None, batch_size: int | None = None) -> None:
        self.flush()
        if status not in {"completed", "failed", "cancelled"}:
            raise ValueError("Finish status must be completed, failed, or cancelled")
        payload: dict[str, Any] = {"status": status}
        resolved_metrics = final_metrics if final_metrics is not None else self._latest_metrics
        if resolved_metrics:
            payload["final_metrics"] = dict(resolved_metrics)
        resolved_epochs = epochs if epochs is not None else self._epoch_count or None
        if resolved_epochs is not None:
            if isinstance(resolved_epochs, bool) or not isinstance(resolved_epochs, int) or resolved_epochs < 0:
                raise ValueError("epochs must be a non-negative integer")
            payload["epochs"] = resolved_epochs
        if learning_rate is not None:
            if isinstance(learning_rate, bool) or not isinstance(learning_rate, (int, float)) or not math.isfinite(learning_rate) or learning_rate < 0:
                raise ValueError("learning_rate must be a non-negative finite number")
            payload["learning_rate"] = learning_rate
        if batch_size is not None:
            if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
                raise ValueError("batch_size must be a positive integer")
            payload["batch_size"] = batch_size
        payload["training_time_seconds"] = max(0, time.monotonic() - self._started_at)
        if error_message:
            payload["error_message"] = error_message
        self.client._request("POST", f"/runs/{self.id}/finish", payload)


class ExperimentTracker:
    def __init__(self, api_key: str | None = None, base_url: str | None = None, timeout: float = 15, max_retries: int = 3):
        self.api_key = api_key or os.getenv("EXPERIMENT_TRACKER_API_KEY")
        if not self.api_key:
            raise ExperimentTrackerError("Set api_key or EXPERIMENT_TRACKER_API_KEY")
        if not isinstance(self.api_key, str) or len(self.api_key) != 68 or not self.api_key.startswith("exp_") or any(c not in "0123456789abcdef" for c in self.api_key[4:]):
            raise ExperimentTrackerError("Invalid API key format: expected exp_ followed by 64 lowercase hexadecimal characters")
        self.base_url = (base_url or os.getenv("EXPERIMENT_TRACKER_URL") or "http://localhost:3000/api/experiment-ingest").rstrip("/")
        self._legacy_supabase_endpoint = urlsplit(self.base_url).path.endswith("/functions/v1/experiment-ingest")
        self.timeout = timeout
        self.max_retries = max_retries

    def init(self, project: str, name: str, client_event_id: str | None = None, *, model: Any = None, dataset: str | None = None, framework: str | None = None) -> Run:
        del project  # The API key is bound to exactly one project; project is retained for SDK compatibility.
        metadata = self._metadata_payload(model=model, dataset=dataset, framework=framework)
        return Run(self, self._create_run(name, client_event_id, metadata))

    @staticmethod
    def _metadata_payload(model: Any = None, dataset: str | None = None, framework: str | None = None) -> dict[str, Any]:
        metadata: dict[str, Any] = {}
        if model is not None:
            model_name = model if isinstance(model, str) else type(model).__name__
            if not model_name.strip():
                raise ValueError("model name must not be empty")
            metadata["model_name"] = model_name
            module = type(model).__module__ if not isinstance(model, str) else ""
            if framework is None:
                for prefix, detected in (
                    ("torch", "pytorch"),
                    ("lightning", "pytorch-lightning"),
                    ("pytorch_lightning", "pytorch-lightning"),
                    ("tensorflow", "tensorflow"),
                    ("keras", "keras"),
                    ("transformers", "transformers"),
                    ("sklearn", "scikit-learn"),
                ):
                    if module.startswith(prefix):
                        framework = detected
                        break
        if dataset is not None:
            if not isinstance(dataset, str) or not dataset.strip():
                raise TypeError("dataset must be a non-empty dataset name")
            metadata["dataset_name"] = dataset.strip()
        if framework is not None:
            if not isinstance(framework, str) or not framework.strip():
                raise TypeError("framework must be a non-empty string")
            metadata["framework"] = framework.strip()
        return metadata

    def _create_run(self, experiment_name: str, client_event_id: str | None = None, metadata: Mapping[str, Any] | None = None) -> str:
        payload: dict[str, Any] = {
            "experiment_name": experiment_name,
            "status": "running",
            "client_event_id": client_event_id or str(uuid.uuid4()),
            "hyperparameters": {},
        }
        payload.update(metadata or {})
        result = self._request("POST", "/runs", payload)
        return str(result["run"]["id"])

    def _request(self, method: str, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        if self._legacy_supabase_endpoint:
            url = self.base_url + path
        else:
            separator = "&" if "?" in self.base_url else "?"
            url = f"{self.base_url}{separator}{urlencode({'path': path})}"
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json", "X-API-Key": self.api_key}
        last_error: Exception | None = None
        last_http_error: ExperimentTrackerHTTPError | None = None
        for attempt in range(self.max_retries + 1):
            req = request.Request(url, data=body, headers=headers, method=method)
            try:
                with request.urlopen(req, timeout=self.timeout) as response:
                    data = response.read()
                    return json.loads(data.decode("utf-8")) if data else {}
            except error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")
                response_data = None
                try:
                    response_data = json.loads(detail)
                except json.JSONDecodeError:
                    pass
                if exc.code < 500 and exc.code != 429:
                    raise ExperimentTrackerHTTPError(f"Request failed ({exc.code}): {detail}", exc.code, response_data) from exc
                last_http_error = ExperimentTrackerHTTPError(
                    f"Request failed ({exc.code}): {detail}",
                    exc.code,
                    response_data,
                )
                last_error = exc
                if exc.code == 429:
                    retry_after = exc.headers.get("Retry-After")
                    if retry_after:
                        try:
                            time.sleep(max(0, int(retry_after)))
                            continue
                        except ValueError:
                            pass
            except (error.URLError, TimeoutError) as exc:
                last_http_error = None
                last_error = exc
            if attempt < self.max_retries:
                time.sleep(min(0.5 * (2 ** attempt), 4))
        if last_http_error is not None:
            raise ExperimentTrackerHTTPError(
                f"Request failed after {self.max_retries + 1} attempts: {last_http_error}",
                last_http_error.status,
                last_http_error.response,
            ) from last_error
        raise ExperimentTrackerError(f"Request failed after {self.max_retries + 1} attempts: {last_error}")
