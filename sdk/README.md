# Experiment Tracker SDK User Guide

This guide shows how to connect a Python training script or notebook to Experiment.

## 1. Create and install an API key

1. Sign in to Experiment.
2. Open **Settings → Developer**.
3. Create a project if needed.
4. Select the project and create an SDK API key.
5. Copy the key immediately. It is shown only once.
6. Install the SDK in the same Python environment used by your VS Code terminal or notebook kernel.

Install the published SDK from PyPI:

```powershell
python -m pip install --upgrade experiment-tracker-sdk
python -m pip install python-dotenv
```

For a notebook, install into the active kernel:

```python
%pip install --upgrade experiment-tracker-sdk
%pip install python-dotenv
```

For local development from the Experiment repository, install the checkout instead:

```powershell
python -m pip install --no-cache-dir --force-reinstall ./sdk
```

```python
%pip install --no-cache-dir --force-reinstall "C:/path/to/MLExperimentModelDashboard/sdk"
```

Restart the kernel after installation, then verify the import:

```python
import experiment_tracker
print(experiment_tracker.__file__)
print(experiment_tracker.ExperimentTracker)
```

The file path should be inside your active Python environment or reference this repository's `sdk/experiment_tracker` directory.

## 2. Configure authentication

Create `.env` in the root of the Python project:

```dotenv
EXPERIMENT_TRACKER_API_KEY=exp_<your-64-character-key>
EXPERIMENT_TRACKER_URL=https://<your-app-domain>/api/experiment-ingest
```

Do not commit `.env`, print the key, or share screenshots containing it. The key is scoped to one project and the API key determines where runs are stored.

Load the configuration before creating the tracker:

```python
from dotenv import load_dotenv
from experiment_tracker import ExperimentTracker

load_dotenv()
tracker = ExperimentTracker()
```

You may alternatively provide settings directly:

```python
tracker = ExperimentTracker(
    api_key="exp_<your-key>",
    base_url="https://<your-app-domain>/api/experiment-ingest",
)
```

Passing credentials directly is useful for controlled scripts, but environment variables are preferred for notebooks and development projects.

## 3. Create a run

```python
tracker = ExperimentTracker()
run = tracker.init(
    "My project",
    "Baseline training",
    dataset="PneumoniaMNIST",
)
print(run.id)
```

The `project` argument is descriptive compatibility input. The API key determines the actual project.
The same project and experiment name are reused, so repeated `init()` calls create additional runs under that experiment. The dataset name is supplied once and attached to the experiment. Framework callbacks can detect the model class and framework.
`dataset` is a dataset name, not a dataset object or file path; the server links the experiment to a dataset record with that name, creating the record if needed.

Supply a stable run identifier when repeated code may resume or retry the same job:

```python
run = tracker.init(
    "My project",
    "Baseline training",
    client_event_id="training-job-2026-10-28-01",
)
```

## 4. Automatically capture framework metrics

Callbacks collect the metrics your framework already produces, record epochs, identify the model, capture learning rate and batch size when the framework exposes them, update the experiment summary, and finish the run when training completes.

### TensorFlow / Keras

```python
run = tracker.init("My project", "Keras training", dataset="PneumoniaMNIST")
model.fit(
    train_data,
    validation_data=validation_data,
    epochs=10,
    callbacks=[run.keras_callback()],
)
```

### Hugging Face Transformers

```python
run = tracker.init("My project", "Transformer training", dataset="PneumoniaMNIST")
trainer.add_callback(run.transformers_callback())
trainer.train()
```

### PyTorch Lightning

```python
run = tracker.init("My project", "Lightning training", dataset="PneumoniaMNIST")
trainer = Trainer(callbacks=[run.lightning_callback()])
trainer.fit(model, train_dataloaders=train_loader, val_dataloaders=validation_loader)
```

### scikit-learn

```python
run = tracker.init("My project", "Random forest", dataset="PneumoniaMNIST")
run.fit_sklearn(
    model,
    train_features,
    train_labels,
    X_eval=test_features,
    y_eval=test_labels,
)
```

scikit-learn has no training callback API, so `fit_sklearn()` fits the estimator and records its `.score()` on the explicit evaluation data. For plain PyTorch custom loops, there is no universal callback or automatic way to know what counts as loss/accuracy; log the metrics your loop computes, or use PyTorch Lightning for automatic callbacks.

Install the matching framework in the training environment. Frameworks remain optional SDK dependencies and are imported only when their integration is used.

## 5. Record parameters and configuration

Record hyperparameters before or during training:

```python
run.log_params({
    "learning_rate": 0.001,
    "batch_size": 32,
    "epochs": 20,
})

run.log_config({
    "optimizer": "Adam",
    "architecture": "MLP",
    "seed": 42,
})
```

Both methods send configuration to the server immediately.

## 6. Record metrics manually

Log several metrics together:

```python
run.log_metrics(
    {"loss": 0.42, "accuracy": 0.91},
    step=1,
    epoch=1,
)
```

Or log one metric with a name and value:

```python
run.log_metric("loss", 0.42, step=1, epoch=1)
```

The mapping form is also supported:

```python
run.log_metric({"loss": 0.42, "accuracy": 0.91}, step=1, epoch=1)
```

Metric values must be finite numbers. Do not use `NaN`, infinity, or booleans. `step` and `epoch` must be non-negative integers when provided.

Metric points are buffered. They are sent automatically after the configured batch size, and can be sent manually:

```python
run.flush()
```

## 7. Complete a custom training loop

```python
from dotenv import load_dotenv
from experiment_tracker import ExperimentTracker

load_dotenv()
tracker = ExperimentTracker()
run = tracker.init("My project", "Training run")

run.log_params({"learning_rate": 0.001, "epochs": 3})
run.log_config({"optimizer": "Adam"})

for epoch in range(1, 4):
    train_loss = 1.0 / epoch
    accuracy = min(0.99, 0.70 + epoch * 0.08)
    run.log_metrics(
        {"loss": train_loss, "accuracy": accuracy},
        step=epoch,
        epoch=epoch,
    )

run.finish(
    status="completed",
    final_metrics={"loss": 0.33, "accuracy": 0.94},
)
```

`finish()` flushes buffered metrics before completing the run. It is sufficient for normal completion without calling `flush()` first.

## 8. Update status or handle failures

Update an active run:

```python
run.update_status("running")
run.update_status("completed")
```

Allowed statuses are `queued`, `running`, `completed`, `failed`, and `cancelled`.

If training fails:

```python
try:
    train_model()
except Exception as exc:
    run.finish(
        status="failed",
        error_message=f"{type(exc).__name__}: {exc}",
    )
    raise
```

Only send error details that are safe to store. Do not include API keys, passwords, tokens, or private data.

## 9. TensorFlow/Keras example

```python
run = tracker.init("My project", "Keras training", dataset="PneumoniaMNIST")
model.fit(
    train_x,
    train_y,
    epochs=epochs,
    validation_data=(test_x, test_y),
    callbacks=[run.keras_callback()],
)
```

## 10. Plain PyTorch custom-loop example

```python
for epoch in range(epochs):
    model.train()
    total_loss = 0.0

    for batch_index, (inputs, targets) in enumerate(train_loader):
        optimizer.zero_grad()
        outputs = model(inputs)
        loss = criterion(outputs, targets)
        loss.backward()
        optimizer.step()
        total_loss += float(loss.detach())

    average_loss = total_loss / len(train_loader)
    run.log_metric("loss", average_loss, step=epoch + 1, epoch=epoch + 1)

run.finish(status="completed")
```

## 11. Catch SDK errors

```python
from experiment_tracker import ExperimentTrackerError, ExperimentTrackerHTTPError

try:
    run = tracker.init("My project", "Training")
except ExperimentTrackerHTTPError as exc:
    print(f"Server returned HTTP {exc.status}")
    print(exc.response)
except ExperimentTrackerError as exc:
    print(f"Tracking failed: {exc}")
```

`ExperimentTrackerError` covers missing configuration, invalid values, networking failures, and other SDK failures. `ExperimentTrackerHTTPError` additionally exposes `status` and a parsed `response`.

The SDK retries:

- network errors;
- HTTP 429 rate limits;
- HTTP 5xx server errors.

It does not retry most HTTP 4xx validation or authentication errors. Rate-limit responses may include `Retry-After`.

## 12. Troubleshooting

### ImportError or wrong package

Search the active environment for the module:

```python
import sys
import experiment_tracker
print(sys.executable)
print(experiment_tracker.__file__)
```

If `experiment_tracker.__file__` points to a package you did not install, uninstall both packages, install this SDK, and restart the kernel:

```python
%pip uninstall -y experiment-tracker experiment-tracker-sdk
%pip install --no-cache-dir --force-reinstall "C:/path/to/MLExperimentModelDashboard/sdk"
```

### Environment variables are not loading

Confirm the notebook's working directory contains `.env`:

```python
from dotenv import find_dotenv, load_dotenv

print(find_dotenv(usecwd=True))
load_dotenv()
```

### The API endpoint returns 404

Confirm `EXPERIMENT_TRACKER_URL` ends with `/api/experiment-ingest`. The SDK sends operation paths as a query parameter; do not append `/runs`.

### The API endpoint returns Invalid API key

Create a new key in **Settings → Developer** and replace `EXPERIMENT_TRACKER_API_KEY` in `.env`. Restart the kernel after changing `.env` if it was already loaded.

### No experiment appears in the project

`tracker.init()` creates the experiment and run immediately; a successful call returns a run ID. Check that the API key belongs to the project you are viewing—the `project` argument to `init()` does not select a project—and that `EXPERIMENT_TRACKER_URL` points to your deployed app's `/api/experiment-ingest` endpoint. Print `experiment_tracker.__file__` to confirm which SDK your Python process imported, then refresh or reopen the dashboard.

If `init()` raises an exception, inspect its HTTP status and response body. Do not share the API key. If the run appears but metrics do not, call `run.finish()` or `run.flush()` before the process exits; custom-loop metrics are buffered.

### HTTP 500 during SDK ingestion

The SDK retries HTTP 500 responses, then raises `ExperimentTrackerHTTPError` with the final `status` and parsed `response` when available. `{"error": "SDK ingestion is not configured"}` indicates the deployed API is missing its server-side `DATABASE_URL`. For a generic `Internal server error`, check the Vercel function logs for `SDK ingestion request failed` and its database error code. Do not share API keys or database connection strings.

## Complete notebook example

```python
from dotenv import load_dotenv
from experiment_tracker import (
    ExperimentTracker,
    ExperimentTrackerError,
    ExperimentTrackerHTTPError,
)

load_dotenv()

try:
    tracker = ExperimentTracker()
    run = tracker.init("My project", "Notebook training")

    run.log_params({"learning_rate": 0.001, "epochs": 3})
    run.log_config({"optimizer": "Adam"})

    for epoch in range(1, 4):
        run.log_metrics(
            {"loss": 1.0 / epoch, "accuracy": min(0.99, 0.70 + epoch * 0.08)},
            step=epoch,
            epoch=epoch,
        )

    run.finish(status="completed")
    print(f"Created run: {run.id}")
except ExperimentTrackerHTTPError as exc:
    print(f"Experiment server error {exc.status}: {exc.response}")
except ExperimentTrackerError as exc:
    print(f"Experiment SDK error: {exc}")
    raise
