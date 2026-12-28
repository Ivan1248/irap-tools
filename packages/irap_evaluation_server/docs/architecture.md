# Evaluation server architecture

This document describes the internal structure of the evaluation server: modules, startup, persistent state, the thread model, the main request flows and the security boundaries. The [README](../README.md) covers the configuration and links the guides for usage and deployment. Score definitions are in [`irap_evaluation`](../../irap_evaluation/docs/evaluation.md).

## System overview

```mermaid
flowchart LR
    browser["Browser"]
    cli["CLI download tools<br/>aria2c, wget"]
    subgraph host["Server host"]
        caddy["Caddy<br/>TLS, reverse proxy, file server"]
        subgraph proc["irap-eval-server process"]
            loop["asyncio event loop<br/>Uvicorn, FastAPI, NiceGUI"]
            pool["Thread pool<br/>run.io_bound"]
            procs["Process pool, spawn<br/>run.cpu_bound"]
            worker["Scoring thread<br/>ScoringWorker"]
            mem["In-memory state<br/>DatasetContext, LRU caches"]
        end
        data[("data_dir<br/>SQLite, Parquet")]
        dataset[("dataset_dir<br/>metadata, frames<br/>read-only")]
        downloads[("downloads_dir<br/>tar builds")]
        build["irap-eval-server-build-download<br/>offline CLI"]
    end
    browser -->|"HTTPS, WebSocket"| caddy
    cli -->|"HTTPS, bearer token"| caddy
    caddy -->|"HTTP to 127.0.0.1:8600"| loop
    caddy -->|"/downloads/ after forward_auth"| downloads
    loop --> pool
    loop --> procs
    pool -->|"enqueue submission ids"| worker
    pool --> data
    worker --> data
    pool --> mem
    worker --> mem
    dataset -.->|"loaded at startup"| mem
    dataset -.->|"read"| build
    build --> downloads
```

- The server is a single Python process. All persistent state is in `data_dir`. Dataset directories are read-only inputs.
- Caddy terminates TLS, limits request body sizes, and serves the dataset downloads from disk after the app authorizes each request.
- A separate CLI command builds the downloads, not the server.

## Layers

| Layer | Location | Responsibility |
|---|---|---|
| Libraries | `irap_data`, `irap_evaluation` | Metadata, evaluation sets, prediction file format, metrics, bootstrap resampling, ensembling, coding tables. All score definitions live here. |
| Logic | Package root, except `server.py` | Persistence, scoring, view computations, permissions, downloads. No NiceGUI imports, so pytest tests them directly. |
| Components | `components/` | UI building blocks of the pages, and helpers that build HTML (`score_tables`, `analysis_html`), parse view queries (`view_queries`, `analysis_view`) or define URL paths (`routes`). |
| Pages | `pages/` | One module per page. Its `register_*` function registers the page route and its HTTP endpoints. |
| Composition root | `server.py` | Constructs the stores and services, installs the middleware, and passes the dependencies to the `register_*` functions. |

Each layer depends only on the layers below it. There are no module-level singletons: pages receive their dependencies as arguments. The boundary between logic and presentation is not strict. Some view computations that tests use are in `pages/`, e.g. in `pages.scores`, and `AttributeSubset` is in the NiceGUI module `components.attribute_filter`.

The logic modules:

| Area | Modules |
|---|---|
| Configuration and datasets | `config`, `datasets` (metadata, private splits, evaluation sets), `dataset_statistics`, `label_counts`, `image_previews` |
| Archive | `archive` (models, files, action log), `uploads`, `header_fields` (edits of file headers), `ensembles`, `baseline_models`, `model_listing`, `coding_table_export` |
| Scores | `scoring` (settings and score cache), `scoring_worker`, `method_scores` (means over models), `method_ranking` (order, highlights, used splits), `method_comparison`, `methodology` (text of the Methodology page) |
| Analysis | `prediction_analysis`, `class_analysis`, `label_errors`, `label_reviews` |
| Administration | `accounts`, `display_settings`, `view_defaults` |
| Dataset downloads | `download_access` (grants, tokens, logs), `download_builds`, `download_catalog` (served builds and request checks), `build_download` (command) |
| Server updates | `server_updates` (requests of owners), `update_files` (exchanged with the host), `host_update` (runs on the host), `server_check` (command) |
| Infrastructure | `database` (connections, migrations), `vendor_libraries` |

## Startup

`server.main` runs these steps in order:

1. Load and validate `server.toml` (`config.load_server_config`). Set `NICEGUI_STORAGE_PATH` before importing NiceGUI, which reads it at import time.
2. Download missing vendored JavaScript libraries into `data_dir/vendor/`. If a download fails, the server starts without the map or MathJax.
3. Load the metadata of each dataset into a `DatasetContext` (`datasets.load_dataset_contexts`).
4. Open `ModelArchive`, which migrates its schema, and delete leftover files in `uploads/`.
5. Create `ScoreStore` and `ScoringWorker`, enqueue the submissions without a current scoring (`ScoringWorker.update_all_submissions`), and start the scoring thread.
6. Open the other stores and the `DownloadCatalog`, install `SameOriginMiddleware`, register the pages and endpoints, and start Uvicorn (`ui.run`).

A failed migration or a missing dataset directory aborts startup.

## Persistent state

| Owner | Storage | Content | Kind |
|---|---|---|---|
| `archive.ModelArchive` | `archive.sqlite3`, `submissions/<id>/predictions.parquet`, `uploads/` | Models, method display names, submissions, action log, prediction files. `uploads/` holds pending uploads and generated download files. | Source of truth |
| `scoring.ScoreStore` | `scores.sqlite3` | Metrics, reports and bootstrap resamples per submission and evaluation set | Derived cache |
| `accounts.AccountStore`, `download_access.DownloadAccessStore`, `server_updates.ServerUpdates` | `accounts.sqlite3` | Accounts, download grants, tokens, grant and download logs, log of requested updates | Source of truth |
| `display_settings.DisplaySettingsStore` | `display_settings.sqlite3` | Default view, main metric and shown metrics | Source of truth |
| `label_reviews.LabelReviewStore` | `label_reviews.sqlite3` | Label corrections | Source of truth |
| NiceGUI | `nicegui_storage/`, `storage_secret.txt` | Per-browser session storage, session cookie key | Sessions |
| `vendor_libraries` | `vendor/` | Map libraries and MathJax, served as static files | Downloaded at startup |
| `database`, `archive` | `*.v<N>.<time>.backup.sqlite3`, `submissions.<change>.<time>.backup/` | Copies of databases and prediction files made before a migration | Backups, not deleted automatically |
| `datasets.DatasetContext` | Memory, from `dataset_dir` | Metadata, lazily computed evaluation sets | Read-only input |
| `download_catalog.DownloadCatalog` | Memory, from `downloads_dir` | Manifests of the served builds | Loaded at startup |

### Database access

- **One connection per operation.** `database.connect` opens a new autocommit connection for each operation, so stores are safe to call from any thread. The busy timeout is the 5 s default of `sqlite3.connect`. Writes use `database.begin_write`, which takes the write lock at the start (`BEGIN IMMEDIATE`), so a check and the write that depends on it are atomic.
- **Schema versions.** `PRAGMA user_version` holds the version. `database.initialize_schema` creates a new database, or backs up an older one and migrates it in one transaction, then checks that the tables match the declared schema. It refuses a newer version and tables that changed without a new version. For a schema change, increase `SCHEMA_VERSION` of the module and add the migration from the previous version to its `_MIGRATIONS`. A migration that also changes files returns an undo function, which runs if the transaction rolls back.
- **Score cache.** `scores.sqlite3` has no migrations. A change of its tables needs only a new `scoring.SCORE_CACHE_VERSION`. A version mismatch deletes it, and all submissions are scored again. As a separate file, it can be dropped and left out of backups.
- **Across databases.** Foreign keys cannot span SQLite databases, so the scorings of deleted submissions stay in `scores.sqlite3` until the next startup. Then `ScoreStore.delete_scorings_of_deleted_submissions` deletes them in one statement that attaches `archive.sqlite3`. Until then nothing reads them, since score reads select by submission id and ids are not reused.
- **Files and rows.** `ModelArchive` moves a new prediction file into `submissions/<id>/` inside the transaction that inserts its row, and moves it back on rollback. It removes the files of deleted submissions after commit. A failed removal, e.g. of a file locked on Windows, is logged and retried at the next deletion. Model and submission ids use `AUTOINCREMENT` and are not reused, so links and action log entries stay unambiguous.
- **Training data in file headers.** Prediction files carry the model's training data in their header, so downloads have it. `ModelArchive.set_method_training_data` therefore rewrites the method's files (`archive._replace_stored_files`). Inside the write transaction, it moves the originals to `submissions.training_data.<time>.backup/` and puts the rewritten copies in their place. After commit it removes the backup, and on rollback it moves the originals back. If the process dies between the swap and the commit, the files have the new headers but the database keeps the old training data and hashes. Nothing repairs this at startup, but the backup and its manifest remain. The edit keeps the scores, so the score download takes the training data from the archive (`scoring.set_report_training_data`), not from the stored report.

## Concurrency model

One asyncio event loop serves all pages and endpoints for all users. Slow work runs elsewhere:

| Where | Used for | How |
|---|---|---|
| Event loop | Page building and UI event handlers. These include short database reads and writes and computations: the signed-in account, the Model, Method and Action log pages at page build, the Analysis page's outcome panels (`_AnalysisPage._update_outcomes`) and its shared evaluation sets in view navigation, and label reviews. | `@ui.page` functions, handlers |
| Thread pool | Archive changes, password checks, reading prediction files, score tables, and the Analysis page's scorings, models and road sequences | `run.io_bound` |
| FastAPI thread pool | Sync (`def`) endpoints, e.g. file downloads, image previews and the download access check | FastAPI |
| Process pool | Writing coding tables | `run.cpu_bound`, start method "spawn" |
| Scoring thread | Scoring submissions | `ScoringWorker`, one daemon thread |

The hard constraint is the WebSocket connection. If the event loop does not answer the engine.io pings for a few seconds, the browser reconnects, NiceGUI deletes the client, and the page reloads without its state. A thread that holds the GIL for seconds, e.g. the `.xlsx` writer, has the same effect, so coding tables are written in a separate process. The "spawn" start method gives that process a fresh interpreter, which does not inherit locks held by the server's threads.

Rules for code that awaits off-loop work:

- **Resolve the session on the loop.** `app.storage.user`, and so `AccountSessions`, needs the page or request context, which functions passed to `run.io_bound` do not have. `components.changes.run_change_in_thread` therefore resolves the actor on the loop and passes the account name to the thread.
- **Check `client.is_deleted` after each `await`.** The user may have closed the page.
- **Discard superseded results.** `components.latest_updates.LatestUpdates` shows a result only if no later update of the view has started.
- **Error contract.** A refused operation raises `ValueError`, or `database.NotFoundError` for a missing record, e.g. a deleted model. `components.changes.run_in_thread_showing_errors` shows the message in a status label. It also logs a `ValueError` with its traceback, since a `ValueError` may come from a bug. It shows any other exception as an internal error and re-raises it. Callers catch `NotFoundError`, not `LookupError`, so that a `KeyError` of a bug is not taken for a missing record.

### Scoring worker

```mermaid
flowchart TD
    start["Startup: update_all_submissions:<br/>delete_scorings_of_deleted_submissions,<br/>ids without a current scoring"] --> enqueue
    stored["Upload or ensemble stored:<br/>store_model_update,<br/>ids of the new submissions"] --> enqueue
    enqueue["enqueue_submissions"] --> queue
    queue[("Queue: ordered set of submission ids<br/>guarded by threading.Condition")] --> pop["Scoring thread pops next id"]
    pop --> exists{"Submission exists and<br/>dataset configured?"}
    exists -->|no| skip["Skip"]
    exists -->|yes| current{"Stored scoring current?<br/>fingerprints match"}
    current -->|yes| skip
    current -->|no| score["score_submission:<br/>evaluate, bootstrap resamples"]
    score --> store["ScoreStore.set_scoring<br/>status scored, failed or error"]
```

- The worker scores one submission at a time, in FIFO order. Enqueuing an id that is already queued does nothing.
- While the server runs, only new submissions need scoring. Deletions and edits, including the training data edit, do not change the fingerprints that decide whether a scoring is current (see [Scoring](#scoring)).
- If storing a scoring fails, e.g. with `sqlite3.OperationalError` after the busy timeout, the worker logs the exception and does not re-enqueue the submission. The next startup scores it.
- Pages poll `ScoringWorker.is_scoring_pending` every second (`components.refresh_timer.RefreshTimer`) and re-render when a pending submission is scored.

### Shared caches

| Cache | Key | Thread safety |
|---|---|---|
| Evaluation sets of `DatasetContext`, and the statistics of shared sets | Split, split with context and in-split offsets, or splits with a set name | One reentrant lock per dataset, held while a value is computed. Each value is computed once, and the first use of another value of the dataset waits. Cached values are read without the lock. |
| Per-model resamples (`ScoringWorker`, LRU 200) | Submission id, evaluation set, evaluation set fingerprint | `functools.lru_cache`. Concurrent misses on one key both compute it. |
| Per-method resamples over an attribute subset (`ScoringWorker`, LRU 1000) | Method name, the per-model keys of its scored models, attributes, metrics | `functools.lru_cache`. Concurrent misses on one key both compute it. |
| Aligned predictions (`prediction_analysis.AlignedPredictionsCache`, LRU 8) | Submission id, file SHA-256, evaluation set fingerprint | A lock around the `OrderedDict`. Concurrent misses on one key both read the file. |

The caches need no invalidation, since a cached value cannot change while the server runs. Submission ids are not reused, the scoring settings and code are fixed for the lifetime of the process, the set fingerprint covers the metadata, and the file SHA-256 covers the file content. A per-method entry caches `None` if a model's resamples are not stored under its key. Such an entry stays valid, since the resamples of a current scoring are not replaced while the server runs, and those of a deleted submission stay until the next startup.

## Pages and endpoints

- **Pages.** NiceGUI builds a page (`@ui.page`) on the server for each visit and sends element updates over the WebSocket. URL query parameters hold the view state, e.g. dataset, split, evaluation set, attribute subset and sort order (`components.view_queries`, `components.routes`). A view change replaces the browser history entry (`ui.navigate.history.replace`), so the URL is a permalink to the current view.
- **Loading.** A page builds its frame and controls, loads its data in a thread, then refreshes a `ui.refreshable` section with the result. Pages avoid async refreshables, since NiceGUI clears their container when the refresh starts, which makes the page jump.
- **Large tables as HTML.** Score tables, confusion matrices and segment lists are HTML strings with escaped values (`components.score_tables`, `components.analysis_html`), with `data-*` attributes and one delegated click handler per table. Hundreds of NiceGUI elements would render too slowly. For the same reason, form controls are native HTML inputs (`components.native_controls`), not Quasar components.
- **HTTP endpoints** (`app.get`, `app.post`) serve what is not a page:
  - downloads of prediction files, scores, `.zip` archives of models, coding tables and label reviews,
  - the upload, which reads the raw request body (see [Upload](#upload)),
  - sign-in, registration and sign-out, as plain HTML form posts, so that browsers offer to save the password,
  - segment image previews, and the download access check for Caddy.

  Generated download files are written to `uploads/` and deleted after the response.
- **URL paths.** `components.routes` defines the paths of the pages and endpoints. The exceptions are the dataset download prefix `download_catalog.DOWNLOADS_URL_PREFIX`, which Caddy serves, and `/`, which redirects to the Scores page.

## Request flows

### Upload

```mermaid
sequenceDiagram
    participant B as Browser
    participant L as Event loop
    participant T as Thread pool
    participant A as ModelArchive
    participant W as ScoringWorker
    B->>L: POST /api/uploads, raw body
    L->>L: check write permission and Content-Length
    L->>L: stream body to uploads/{uuid}, max 1 GiB
    B->>L: click Add
    L->>T: uploads.plan_upload
    T->>A: plan_model_update, dry-run transaction rolled back
    A-->>T: ModelUpdate
    T-->>L: PlannedModelUpdate
    L->>B: confirmation dialog, ModelUpdate.confirmations
    B->>L: confirm
    L->>T: PlannedModelUpdate.apply, enqueue
    T->>A: apply_model_update in one BEGIN IMMEDIATE transaction
    A-->>T: new submissions
    T->>T: remove temporary files and uploads/{uuid}
    T->>W: enqueue_submissions
    L->>B: navigate to Model page
```

1. **Receive.** The endpoint checks write permission and the declared size before it reads the body, so that users without write permission cannot make the server store data. It writes the body chunks with blocking `file.write` calls on the event loop.
2. **Plan.** `components.changes.store_model_update` runs steps 2 to 5. `uploads.plan_upload` reads the file or `.zip` archive, applies the header edits from the upload form (`irap_evaluation.replace_header_fields`), adopts the method's training data if the file leaves it unknown, and validates the result against the `DatasetContext`. It returns an `archive.PlannedModelUpdate`, the `ModelUpdate` with the temporary files it made, e.g. the members of a `.zip` archive. `ModelArchive.plan_model_update` runs the whole transaction as a dry run and rolls it back, so that a refusal comes before the confirmation.
3. **Confirm.** The user confirms destructive changes, e.g. replaced files, and the changes of the header fields (`ModelUpdate.confirmations`).
4. **Apply.** In one write transaction, `apply_model_update` checks that the model, its files, the method display name and the source submissions have not changed since planning (optimistic concurrency control). It then inserts the rows, writes the action log, checks the model and method invariants, and moves the files into the archive. If another user changed the model meanwhile, the update is refused and the user can retry.
5. **Clean up and score.** `archive.apply_planned_model_updates` removes the temporary files, and, if the update is stored, the uploaded file (`PlannedModelUpdate.consumed_paths`). The same thread function enqueues the new submissions. After a refusal or a cancellation, the Models page keeps the uploaded file, so that the user can retry, e.g. with another seed.

An ensemble (`ensembles.prepare_ensemble`, `components.ensemble_form`) is stored the same way, with `store_model_update`. Its files are written to `uploads/`. Its members are the source submissions of the update, which must still exist when it is applied.

The baselines of a dataset (`baseline_models.prepare_baselines`) are one update per model. `components.changes.store_model_updates` asks for one confirmation of all of them, and `ModelArchive.apply_model_updates` applies them in one transaction, so that either all are stored or none.

### Scoring

`scoring.score_submission` reads the prediction file, evaluates it on each of its evaluation sets with `irap_evaluation`, and computes the metrics in each bootstrap resample. `ScoreStore.set_scoring` stores the metrics, reports and resampled values (float32) in one transaction, about 2.6 MB per file and evaluation set on Vietnam.

- **Status.** A refused file gets a `failed` scoring with the message. Refusals are a split that is not in the metadata, a `ValueError` of reading the file or selecting its evaluation sets, which includes `irap_evaluation.PredictionFormatError`, and a `PredictionFormatError` during the evaluation, e.g. of iRAP codes that differ from a newer metadata build. Any other exception gives an `error` scoring and is logged with its traceback. An `error` scoring is not current, so the next startup scores it again.
- **Fingerprints.** Each scoring stores a fingerprint of the scoring settings and code (`ScoringSettings.fingerprint`) and one of the evaluation sets. `scoring.is_scoring_current` compares them with the current ones. Pages do not show stale scorings, and startup re-enqueues them. So a change of the metadata or the settings invalidates the affected scores without a manual step.
- **Changes of the scoring code.** The settings fingerprint includes the scores and resampled values of random predictions on a small synthetic set (3 attributes, 3 classes, 24 segments), computed at startup. So a change of `irap_evaluation` or NumPy that changes these values makes all scores stale. A change that affects only other cases, e.g. attributes with more classes, is not detected. After such a change, increase `scoring.SCORE_CACHE_VERSION`.

### Score views

The Scores, Method and Model pages compute their tables from stored data, in a thread:

1. `ScoringWorker.load_scorings` loads the stored scorings of the submissions of a split and selects the current ones.
2. `method_scores.compute_method_scores` averages over the models of each method on the selected evaluation set and attribute subset.
3. `ScoringWorker.get_method_resamples` combines the stored resampled values of the method's models over the attribute subset. The confidence intervals, the bold values (`method_ranking`) and the comparisons with a reference method (`method_comparison`) come from these.
4. `components.score_tables` renders the HTML.

Since the resampled values are stored, the scores of any attribute subset need no rescoring.

### Analysis

The Analysis page reads predictions through `AlignedPredictionsCache`, which aligns them with the evaluation set as the scoring does, so that its counts match the stored scores. `prediction_analysis`, `class_analysis` and `label_errors` compute the panel contents. The page loads the scorings of the split, the map points, the models (`prediction_analysis.load_model`, which also computes their class scores) and the road sequences in threads, and keeps the loaded models while it is open. It recomputes the outcome panels on the loop when the attribute or a model changes, which takes milliseconds. Label reviews have their own database and do not change the labels that files are scored with.

### Dataset downloads

```mermaid
sequenceDiagram
    participant C as Browser or CLI
    participant P as Caddy
    participant A as App, /api/download-access
    C->>P: GET /downloads/{dataset}/{file}
    P->>A: forward_auth with X-Forwarded-Method, X-Forwarded-Uri, cookie or Authorization
    A->>A: DownloadCatalog.check_request, resolve account, check grant level
    alt allowed
        A-->>P: 200, request logged
        P-->>C: file from downloads_dir
    else refused
        A-->>P: 4xx with reason
        P-->>C: same status and reason
    end
```

`irap-eval-server-build-download` writes the builds to `downloads_dir` (`download_builds`). The server loads their manifests at startup and serves a build only if it matches the current configuration and metadata (`download_catalog`). The app does not send dataset files itself.

### Server updates

```mermaid
sequenceDiagram
    participant O as Owner
    participant A as App in the container
    participant F as updates_dir
    participant S as systemd on the host
    participant H as host_update
    participant R as Container registry
    O->>A: password, confirm
    A->>A: verify password, check owner, log request
    A->>F: create requests/update
    F-->>S: path unit
    S->>H: start
    H->>F: delete requests/update
    H->>R: pull the newest release
    H->>H: rehearsal: run it on a copy of the data, server_check
    alt rehearsal failed
        H->>F: last_update.json: rejected
    else
        H->>S: stop the server
        H->>H: back up the data, tag the image as current
        H->>S: start the server
        H->>H: server_check, restore the image and data if it fails
        H->>F: last_update.json: updated or rolled_back
    end
    A->>F: Server update page polls the status
```

`update_files` defines the files. `host_update` runs on the host from a checkout and uses only the standard library. `server_check` runs inside the container, so each release checks its own pages.

The rehearsal can write only to the copy of the data. The other mounts are read-only. The backup is `backups/data.<time>/`. After a failed installation, it becomes `data/` again, and the data of the new release are moved to `backups/failed.<time>/`. If this fails too, the state is `failed`, and the server needs a [manual repair](recovery.md#repair-the-server-after-a-failed-update).

## Security boundaries

- **Authorization at the entry point.** Pages and endpoints resolve the account through `AccountSessions`, which reads it from the database on every check. So permission changes take effect at once, and deleting an account ends its sessions (`Account.session_key`). `ModelArchive` does not check permissions. It records the actor that its caller passes.
- **Admin re-checks.** The stores of accounts, download grants and display settings check again, inside their write transaction, that the actor is an admin. `AccountStore` and `DownloadAccessStore` check in the database of the accounts. `DisplaySettingsStore` reads the account from `accounts.sqlite3` in a separate connection, so its check is not atomic with account changes. In the same way, `AccountStore` and `ServerUpdates` check that the actor is an owner for changes of owner accounts and for update requests.
- **Server updates.** The app has no access to the container engine. The host only checks whether the request file exists and does not read it, and the container cannot write the files that the host writes. So a compromised app can at most start an update to the newest release.
- **Releases.** The servers install the image that the workflow publishes for a tag `irap_evaluation_server-*`, so whoever can push such a tag decides what runs on them. The publishing job runs in the environment `release`, so required reviewers of the environment and a tag ruleset of the repository limit who can publish ([Publish a release](development.md#publish-a-release)).
- **CSRF.** `components.request_checks.SameOriginMiddleware` rejects requests other than GET, HEAD and OPTIONS whose `Origin` does not match the `Host`. Over HTTPS, the session cookie has the `__Host-` prefix, so other hosts of the domain cannot set it.
- **Private splits.** `accounts.can_see_split_details` restricts the per-class scores, class counts, Analysis page (`DatasetContext.list_analysis_splits`), segment images and label-review download of private splits to admins. The image and download endpoints check the account on every request. The Analysis page checks it when the page is loaded.
- **User input.** User-supplied regular expressions run with a timeout (`view_queries.select_matching_names`, with the `regex` module). Paths from requests are validated against patterns (`ModelArchive.get_upload_path`, `download_catalog.parse_download_uri`). The browser sanitizes Markdown descriptions.
- **Outside the app.** Caddy limits request body sizes and sets security headers ([Caddyfile](../deployment/Caddyfile)). The container can write only to the data directory and `updates/requests/` ([irap-eval-server.container](../deployment/quadlet/irap-eval-server.container)). Vendored libraries are checked by SHA-256.

## Tests

The pytest tests in [`tests/`](../tests/) cover the logic modules with the synthetic metadata and predictions of the `irap_evaluation` tests. They create real stores in a temporary data directory and score in the calling thread with `ScoringWorker.run_pending`. Some tests also call view helpers in `components/` and `pages/` that need no running app. The workflow [`evaluation-server.yml`](../../../.github/workflows/evaluation-server.yml) runs them on each push to `main`, each pull request and each release tag. It then runs [`deployment/check_image.py`](../deployment/check_image.py), which checks with the new container image that the pages are built without errors, that files are scored, and that the data of the previous release are migrated. The behaviour of the pages in a browser and the permission checks of the HTTP endpoints have no automated tests and are checked in a browser.
