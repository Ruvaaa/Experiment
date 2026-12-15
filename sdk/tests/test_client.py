import unittest
import uuid
from io import BytesIO
from types import ModuleType, SimpleNamespace
from urllib.error import HTTPError
from unittest.mock import patch

from experiment_tracker.client import ExperimentTracker, ExperimentTrackerError, ExperimentTrackerHTTPError, Run


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        import json
        return json.dumps(self.payload).encode("utf-8")


class ClientTests(unittest.TestCase):
    def test_requires_api_key(self):
        with patch.dict("os.environ", {"EXPERIMENT_TRACKER_API_KEY": ""}, clear=False):
            with self.assertRaises(ExperimentTrackerError):
                ExperimentTracker(api_key=None)

    def test_run_accepts_singular_log_metric(self):
        with patch("experiment_tracker.client.request.urlopen") as urlopen:
            response = FakeResponse({"run": {"id": str(uuid.uuid4())}})
            urlopen.return_value = response
            run = Run(object(), "00000000-0000-0000-0000-000000000001")
            run.client = ExperimentTracker(api_key="exp_" + "a" * 64, base_url="https://example.test")
            run.log_metric({"loss": 0.42, "accuracy": 0.91}, step=1, epoch=1)
            self.assertEqual(len(run._metric_batch), 1)

    def test_run_batches_and_finishes(self):
        tracker = ExperimentTracker(api_key="exp_" + "a" * 64, base_url="https://example.test")
        responses = iter([
            {"run": {"id": "run-1"}},
            {},
            {},
            {},
        ])
        with patch("experiment_tracker.client.request.urlopen", side_effect=lambda *_args, **_kwargs: FakeResponse(next(responses))):
            run = tracker.init("project-name", "baseline")
            run.log_params({"learning_rate": 0.01})
            run.log_metrics({"accuracy": 0.95}, step=1)
            run.flush()
            run.finish(final_metrics={"accuracy": 0.95})
        self.assertEqual(run.id, "run-1")

    def test_validates_full_api_key_format(self):
        with self.assertRaises(ExperimentTrackerError):
            ExperimentTracker(api_key="exp_abc")
        ExperimentTracker(api_key="exp_" + "a" * 64)

    def test_init_accepts_stable_client_event_id(self):
        tracker = ExperimentTracker(api_key="exp_" + "a" * 64, base_url="https://example.test")
        with patch("experiment_tracker.client.request.urlopen", return_value=FakeResponse({"run": {"id": "run-1"}})) as urlopen:
            tracker.init("ignored", "baseline", client_event_id="run-attempt-1")
        request = urlopen.call_args.args[0]
        import json
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["client_event_id"], "run-attempt-1")

    def test_requests_encode_the_sdk_route_for_the_neon_api(self):
        tracker = ExperimentTracker(api_key="exp_" + "a" * 64, base_url="https://example.test/api/experiment-ingest")
        with patch("experiment_tracker.client.request.urlopen", return_value=FakeResponse({"run": {"id": "run-1"}})) as urlopen:
            tracker.init("ignored", "baseline")
        self.assertEqual(urlopen.call_args.args[0].full_url, "https://example.test/api/experiment-ingest?path=%2Fruns")

    def test_retryable_http_error_preserves_status_and_response_after_retries(self):
        tracker = ExperimentTracker(api_key="exp_" + "a" * 64, base_url="https://example.test", max_retries=1)
        error_body = b'{"error":"SDK ingestion is not configured"}'

        def server_error(*_args, **_kwargs):
            raise HTTPError(
                "https://example.test/api/experiment-ingest?path=%2Fruns",
                500,
                "Internal Server Error",
                {},
                BytesIO(error_body),
            )

        with patch("experiment_tracker.client.request.urlopen", side_effect=server_error) as urlopen:
            with patch("experiment_tracker.client.time.sleep"):
                with self.assertRaises(ExperimentTrackerHTTPError) as raised:
                    tracker.init("ignored", "baseline")

        self.assertEqual(urlopen.call_count, 2)
        self.assertEqual(raised.exception.status, 500)
        self.assertEqual(raised.exception.response, {"error": "SDK ingestion is not configured"})
        self.assertIn("Request failed after 2 attempts", str(raised.exception))

    def test_legacy_supabase_function_urls_keep_path_routing(self):
        tracker = ExperimentTracker(
            api_key="exp_" + "a" * 64,
            base_url="https://example.supabase.co/functions/v1/experiment-ingest",
        )
        with patch("experiment_tracker.client.request.urlopen", return_value=FakeResponse({"run": {"id": "run-1"}})) as urlopen:
            tracker.init("ignored", "baseline")
        self.assertEqual(
            urlopen.call_args.args[0].full_url,
            "https://example.supabase.co/functions/v1/experiment-ingest/runs",
        )

    def test_init_sends_model_and_dataset_metadata(self):
        tracker = ExperimentTracker(api_key="exp_" + "a" * 64, base_url="https://example.test")

        class ResNet:
            pass

        with patch("experiment_tracker.client.request.urlopen", return_value=FakeResponse({"run": {"id": "run-1"}})) as urlopen:
            tracker.init("ignored", "baseline", model=ResNet(), dataset="PneumoniaMNIST", framework="pytorch-lightning")

        request = urlopen.call_args.args[0]
        import json
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["model_name"], "ResNet")
        self.assertEqual(payload["dataset_name"], "PneumoniaMNIST")
        self.assertEqual(payload["framework"], "pytorch-lightning")

    def test_finish_sends_latest_metrics_epoch_and_duration(self):
        tracker = ExperimentTracker(api_key="exp_" + "a" * 64, base_url="https://example.test")
        run = Run(tracker, "run-1")

        with patch("experiment_tracker.client.request.urlopen", return_value=FakeResponse({})) as urlopen:
            run.log_metrics({"loss": 0.2, "accuracy": 0.9}, step=4, epoch=3)
            run.finish()

        finish_request = urlopen.call_args_list[-1].args[0]
        import json
        payload = json.loads(finish_request.data.decode("utf-8"))
        self.assertEqual(payload["final_metrics"], {"loss": 0.2, "accuracy": 0.9})
        self.assertEqual(payload["epochs"], 3)
        self.assertGreaterEqual(payload["training_time_seconds"], 0)

    def test_rejects_non_positive_metric_batch_size(self):
        run = Run(object(), "run-1")
        with self.assertRaises(ValueError):
            run.log_metrics({"loss": 0.2}, batch_size=0)

    def test_sklearn_helper_fits_and_records_evaluation_score(self):
        tracker = ExperimentTracker(api_key="exp_" + "a" * 64, base_url="https://example.test")

        class Classifier:
            _estimator_type = "classifier"

            def fit(self, _features, _labels):
                self.fitted = True
                return self

            def score(self, _features, _labels):
                return 0.94

        run = Run(tracker, "run-1")
        model = Classifier()
        with patch("experiment_tracker.client.request.urlopen", return_value=FakeResponse({})) as urlopen:
            result = run.fit_sklearn(model, [], [], X_eval=[], y_eval=[], dataset="PneumoniaMNIST")

        self.assertIs(result, model)
        self.assertTrue(model.fitted)
        finish_request = urlopen.call_args_list[-1].args[0]
        import json
        payload = json.loads(finish_request.data.decode("utf-8"))
        self.assertEqual(payload["final_metrics"], {"accuracy": 0.94})

    def test_keras_callback_collects_epoch_logs_and_finishes_run(self):
        tracker = ExperimentTracker(api_key="exp_" + "a" * 64, base_url="https://example.test")
        run = Run(tracker, "run-1")

        class FakeKerasCallback:
            def __init__(self):
                self.model = None
                self.params = {}

        fake_tensorflow = SimpleNamespace(keras=SimpleNamespace(callbacks=SimpleNamespace(Callback=FakeKerasCallback)))
        with patch.dict("sys.modules", {"tensorflow": fake_tensorflow}):
            callback = run.keras_callback()
            callback.model = SimpleNamespace(optimizer=SimpleNamespace(get_config=lambda: {"learning_rate": 0.001}))
            callback.params = {"epochs": 2, "batch_size": 32}
            with patch("experiment_tracker.client.request.urlopen", return_value=FakeResponse({})) as urlopen:
                callback.on_train_begin()
                callback.on_epoch_end(0, {"loss": 0.4, "accuracy": 0.8})
                callback.on_epoch_end(1, {"loss": 0.2, "accuracy": 0.9})
                callback.on_train_end()

        finish_request = urlopen.call_args_list[-1].args[0]
        import json
        payload = json.loads(finish_request.data.decode("utf-8"))
        self.assertEqual(payload["final_metrics"], {"loss": 0.2, "accuracy": 0.9})
        self.assertEqual(payload["epochs"], 2)
        self.assertEqual(payload["learning_rate"], 0.001)
        self.assertEqual(payload["batch_size"], 32)

    def test_transformers_callback_uses_emitted_metrics_and_actual_epochs(self):
        tracker = ExperimentTracker(api_key="exp_" + "a" * 64, base_url="https://example.test")
        run = Run(tracker, "run-1")

        class FakeTrainerCallback:
            pass

        fake_transformers = ModuleType("transformers")
        fake_transformers.TrainerCallback = FakeTrainerCallback
        args = SimpleNamespace(learning_rate=0.00003, train_batch_size=16, per_device_train_batch_size=8, num_train_epochs=10)
        state = SimpleNamespace(global_step=5, epoch=1.5)
        control = object()

        with patch.dict("sys.modules", {"transformers": fake_transformers}):
            callback = run.transformers_callback()
            with patch("experiment_tracker.client.request.urlopen", return_value=FakeResponse({})) as urlopen:
                callback.on_train_begin(args, state, control, model=object())
                callback.on_log(args, state, control, logs={"eval_accuracy": 0.91, "eval_loss": 0.2})
                state.epoch = 2
                callback.on_epoch_end(args, state, control)
                callback.on_train_end(args, state, control)

        finish_request = urlopen.call_args_list[-1].args[0]
        import json
        payload = json.loads(finish_request.data.decode("utf-8"))
        self.assertEqual(payload["epochs"], 2)
        self.assertEqual(payload["final_metrics"], {"eval_accuracy": 0.91, "eval_loss": 0.2})
        self.assertEqual(payload["learning_rate"], 0.00003)
        self.assertEqual(payload["batch_size"], 16)

    def test_lightning_callback_collects_validation_metrics_and_training_config(self):
        tracker = ExperimentTracker(api_key="exp_" + "a" * 64, base_url="https://example.test")
        run = Run(tracker, "run-1")

        class FakeLightningCallback:
            pass

        lightning = ModuleType("lightning")
        lightning.__path__ = []
        pytorch = ModuleType("lightning.pytorch")
        pytorch.__path__ = []
        callbacks = ModuleType("lightning.pytorch.callbacks")
        callbacks.Callback = FakeLightningCallback
        fake_modules = {
            "lightning": lightning,
            "lightning.pytorch": pytorch,
            "lightning.pytorch.callbacks": callbacks,
        }
        trainer = SimpleNamespace(
            callback_metrics={"val_accuracy": 0.93, "val_loss": 0.15},
            current_epoch=2,
            global_step=30,
            optimizers=[SimpleNamespace(param_groups=[{"lr": 0.001}])],
            train_dataloader=SimpleNamespace(batch_size=64),
            max_epochs=10,
        )

        with patch.dict("sys.modules", fake_modules):
            callback = run.lightning_callback()
            with patch("experiment_tracker.client.request.urlopen", return_value=FakeResponse({})) as urlopen:
                callback.on_fit_start(trainer, object())
                callback.on_train_epoch_end(trainer, object())
                callback.on_validation_epoch_end(trainer, object())
                callback.on_fit_end(trainer, object())

        finish_request = urlopen.call_args_list[-1].args[0]
        import json
        payload = json.loads(finish_request.data.decode("utf-8"))
        self.assertEqual(payload["epochs"], 3)
        self.assertEqual(payload["final_metrics"], {"val_accuracy": 0.93, "val_loss": 0.15})
        self.assertEqual(payload["learning_rate"], 0.001)
        self.assertEqual(payload["batch_size"], 64)


if __name__ == "__main__":
    unittest.main()
