# iRAP evaluation server

A web app that stores, scores, compares, analyses and ensembles model predictions. It is built with [NiceGUI](https://nicegui.io) on [`irap_evaluation`](../irap_evaluation/).

| Page | Content |
|---|---|
| Scores | The methods of a dataset split, ranked, with confidence intervals and differences from a reference method. |
| Analysis | The predictions of one or two models for an attribute: confusion matrix, class analysis, review curve, map, and candidate labeling errors with label reviews. |
| Models | The models and methods with their files, the upload, and the forms for ensembles and baselines. Each model and method has its own page. |
| Datasets | The label statistics of the datasets, and their download. |
| Methodology | How files are scored and how to read the score tables. |
| Action log | All changes, with the name of the user. Writers only. |
| Accounts, Display settings, Server update | Administration, in the Admin menu. |

Anyone who can open the app can view it and download prediction files, scores and coding tables. Changes need an [account](docs/usage.md#accounts) with write permission.

- [Rules and limits](docs/usage.md): accounts, private splits, files, ensembles and label reviews.
- [Deployment](docs/deployment.md): how to install, update and repair a public server, offer dataset downloads, and publish releases.
- [Architecture](docs/architecture.md): modules, persistent state, concurrency, request flows and security boundaries.

## Quick start

From the irap-tools checkout, write a [`server.toml`](#configuration) and run:

```bash
uv pip install -e packages/irap_data -e packages/irap_evaluation -e packages/irap_evaluation_server
irap-eval-server server.toml
```

Open `http://localhost:8600/register` and register the first account, which becomes the owner.

On its first start, the server downloads the map libraries and MathJax into `data_dir/vendor/`. If that fails, it starts without the map or shows formulas as TeX. Browsers load the map tiles from Carto.

## Configuration

Relative paths in `server.toml` are relative to its directory. Only `data_dir`, one dataset and its `dataset_dir` are required.

```toml
data_dir = "data"               # everything that the server stores
host = "127.0.0.1"              # the default, "0.0.0.0" to serve the local network
port = 8600                     # the default
is_served_over_https = false    # the default, true behind an HTTPS proxy
downloads_dir = "downloads"     # offers dataset downloads, see docs/deployment.md
updates_dir = "updates"         # lets owners update the server, see docs/deployment.md

[datasets.iRAP-Vietnam-2026-11-26]              # a key of irap_data.DATASET_PRESETS
dataset_dir = "/data/iRAP-Vietnam-2026-11-26"   # the metadata files and the images
private_splits = ["test", "unlabeled_test"]     # the default, see docs/usage.md
download_levels = ["standard", "full"]          # needs downloads_dir

[datasets.iRAP-BH]
dataset_dir = "/data/iRAP-BH"
```

- Each iRAP-Vietnam build is a dataset of its own, named by the date of its metadata, so that scores of different builds are not mixed. The server does not check that `dataset_dir` has the named build.
- [`irap_vietnam_data_preparation`](../irap_vietnam_data_preparation/README.md#directory-layout) describes the dataset directory. The images are optional.
- Models of a dataset that is removed from the configuration are kept, but neither scored nor shown.

Admins choose the [default dataset, split and evaluation set](docs/usage.md#display-settings) and the shown metrics in the app.

## Development

Run the tests from the irap-tools checkout:

```bash
uv run --project packages/irap_evaluation_server --extra test python -m pytest packages/irap_evaluation_server/tests
```

[`scripts/add_synthetic_predictions.py`](scripts/add_synthetic_predictions.py) fills an archive with synthetic predictions to try the pages:

```bash
python packages/irap_evaluation_server/scripts/add_synthetic_predictions.py server.toml iRAP-Vietnam-2026-11-26
```

A server has been in production since 2026-10-12, so a change of a database schema needs a migration (see [database access](docs/architecture.md#database-access)).
