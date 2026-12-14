from __future__ import annotations

import importlib
import math
from typing import TYPE_CHECKING, Any, Mapping

if TYPE_CHECKING:
    from .client import Run


def _dependency_error(message: str) -> RuntimeError:
    from .client import ExperimentTrackerError
    return ExperimentTrackerError(message)


def _numeric_metrics(values: Mapping[str, Any] | None) -> dict[str, int | float]:
    numeric: dict[str, int | float] = {}
    for name, value in (values or {}).items():
        if isinstance(value, bool):
            continue
        if hasattr(value, "numel") and value.numel() != 1:
            continue
        size = getattr(value, "size", None)
        if not callable(size) and isinstance(size, int) and size != 1:
            continue
        if hasattr(value, "detach"):
            value = value.detach()
        if hasattr(value, "cpu"):
            value = value.cpu()
        if hasattr(value, "item"):
            value = value.item()
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if math.isfinite(value):
            numeric[str(name)] = value
    return numeric


def _number(value: Any) -> int | float | None:
    return _numeric_metrics({"value": value}).get("value")


def _positive_integer(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def keras_callback(run: Run):
    try:
        callback_base = importlib.import_module("tensorflow").keras.callbacks.Callback
    except ImportError:
        try:
            callback_base = importlib.import_module("keras").callbacks.Callback
        except ImportError as exc:
            raise _dependency_error("Install TensorFlow or Keras to use run.keras_callback()") from exc

    class ExperimentTrackerKerasCallback(callback_base):
        def __init__(self):
            super().__init__()
            self.learning_rate: int | float | None = None
            self.batch_size: int | None = None

        def on_train_begin(self, logs=None):
            run.set_metadata(model=self.model, framework="keras")
            optimizer = getattr(self.model, "optimizer", None)
            if optimizer is not None:
                configuration = optimizer.get_config() if hasattr(optimizer, "get_config") else {}
                self.learning_rate = _number(configuration.get("learning_rate", getattr(optimizer, "learning_rate", None)))
            self.batch_size = _positive_integer(self.params.get("batch_size"))

        def on_epoch_end(self, epoch, logs=None):
            metrics = _numeric_metrics(logs)
            if metrics:
                run.log_metrics(metrics, step=int(epoch), epoch=int(epoch) + 1)

        def on_train_end(self, logs=None):
            configured_epochs = self.params.get("epochs")
            epochs = run._epoch_count or (configured_epochs if isinstance(configured_epochs, int) and not isinstance(configured_epochs, bool) else None)
            run.finish(epochs=epochs, learning_rate=self.learning_rate, batch_size=self.batch_size)

    return ExperimentTrackerKerasCallback()


def transformers_callback(run: Run):
    try:
        TrainerCallback = importlib.import_module("transformers").TrainerCallback
    except ImportError as exc:
        raise _dependency_error("Install transformers to use run.transformers_callback()") from exc

    class ExperimentTrackerTransformersCallback(TrainerCallback):
        def __init__(self):
            self.learning_rate: int | float | None = None
            self.batch_size: int | None = None
            self.completed_epochs = 0

        def on_train_begin(self, args, state, control, **kwargs):
            model = kwargs.get("model")
            if model is not None:
                run.set_metadata(model=model, framework="transformers")
            self.learning_rate = _number(getattr(args, "learning_rate", None))
            self.batch_size = _positive_integer(getattr(args, "train_batch_size", None)) or _positive_integer(getattr(args, "per_device_train_batch_size", None))

        def on_log(self, args, state, control, logs=None, **kwargs):
            metrics = _numeric_metrics(logs)
            if not metrics:
                return control
            global_step = int(getattr(state, "global_step", run._step))
            epoch_value = getattr(state, "epoch", None)
            epoch = int(epoch_value) if isinstance(epoch_value, (int, float)) and math.isfinite(epoch_value) else None
            run.log_metrics(metrics, step=max(0, global_step), epoch=epoch)
            return control

        def on_epoch_end(self, args, state, control, **kwargs):
            epoch_value = getattr(state, "epoch", None)
            if isinstance(epoch_value, (int, float)) and math.isfinite(epoch_value):
                self.completed_epochs = max(self.completed_epochs, math.ceil(epoch_value))
            return control

        def on_train_end(self, args, state, control, **kwargs):
            configured_epochs = getattr(args, "num_train_epochs", None)
            configured_count = math.ceil(configured_epochs) if isinstance(configured_epochs, (int, float)) and math.isfinite(configured_epochs) and configured_epochs >= 0 else None
            epochs = self.completed_epochs or run._epoch_count or configured_count
            run.finish(epochs=epochs, learning_rate=self.learning_rate, batch_size=self.batch_size)
            return control

    return ExperimentTrackerTransformersCallback()


def lightning_callback(run: Run):
    try:
        Callback = importlib.import_module("lightning.pytorch.callbacks").Callback
    except ImportError:
        try:
            Callback = importlib.import_module("pytorch_lightning.callbacks").Callback
        except ImportError as exc:
            raise _dependency_error("Install pytorch-lightning to use run.lightning_callback()") from exc

    class ExperimentTrackerLightningCallback(Callback):
        def __init__(self):
            self.learning_rate: int | float | None = None
            self.batch_size: int | None = None

        def on_fit_start(self, trainer, pl_module):
            run.set_metadata(model=pl_module, framework="pytorch-lightning")
            optimizers = getattr(trainer, "optimizers", ())
            if optimizers:
                parameter_groups = getattr(optimizers[0], "param_groups", ())
                if parameter_groups:
                    self.learning_rate = _number(parameter_groups[0].get("lr"))
            train_loader = getattr(trainer, "train_dataloader", None)
            self.batch_size = _positive_integer(getattr(train_loader, "batch_size", None))

        def on_train_epoch_end(self, trainer, pl_module):
            self._log_epoch_metrics(trainer)

        def on_validation_epoch_end(self, trainer, pl_module):
            self._log_epoch_metrics(trainer)

        def _log_epoch_metrics(self, trainer):
            metrics = _numeric_metrics(getattr(trainer, "callback_metrics", None))
            if not metrics:
                return
            epoch = max(0, int(getattr(trainer, "current_epoch", 0))) + 1
            step = max(0, int(getattr(trainer, "global_step", run._step)))
            run.log_metrics(metrics, step=step, epoch=epoch)

        def on_fit_end(self, trainer, pl_module):
            configured_epochs = getattr(trainer, "max_epochs", None)
            configured_count = configured_epochs if isinstance(configured_epochs, int) and configured_epochs >= 0 else None
            epochs = run._epoch_count or configured_count
            run.finish(epochs=epochs, learning_rate=self.learning_rate, batch_size=self.batch_size)

    return ExperimentTrackerLightningCallback()


def fit_sklearn(run: Run, estimator: Any, X: Any, y: Any, *, X_eval: Any, y_eval: Any, dataset: str | None = None, scoring: Any = None) -> Any:
    run.set_metadata(model=estimator, dataset=dataset, framework="scikit-learn")
    parameters = estimator.get_params(deep=False) if hasattr(estimator, "get_params") else {}
    learning_rate = _number(parameters.get("learning_rate", parameters.get("eta0")))
    batch_size = _positive_integer(parameters.get("batch_size"))
    try:
        estimator.fit(X, y)
        if scoring is not None:
            score = scoring(estimator, X_eval, y_eval)
            metric_name = getattr(scoring, "__name__", "score")
        else:
            score = estimator.score(X_eval, y_eval)
            estimator_type = getattr(estimator, "_estimator_type", None)
            metric_name = "accuracy" if estimator_type == "classifier" else "r2_score" if estimator_type == "regressor" else "score"
    except Exception as exc:
        run.finish(status="failed", error_message=f"{type(exc).__name__}: {exc}")
        raise
    metrics = _numeric_metrics({metric_name: score})
    if metrics:
        run.log_metrics(metrics, step=1)
        run.finish(final_metrics=metrics, epochs=None, learning_rate=learning_rate, batch_size=batch_size)
    else:
        run.finish(epochs=None, learning_rate=learning_rate, batch_size=batch_size)
    return estimator
