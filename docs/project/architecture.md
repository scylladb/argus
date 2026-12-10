# System Architecture

## Overview

Argus records what automated test pipelines do. A pipeline reports a run,
Argus stores it in ScyllaDB, and a web interface shows the run, its events,
its resources and its results. Argus also compares runs of the same test.

The system holds five deployable parts and one shared library. Each part
builds and tests on its own.

## Architecture Pattern

**Pattern**: layered web application with a plugin layer for test sources.

Requests enter a FastAPI router, a service holds the business logic, and a
document model reads and writes ScyllaDB. Each test source adds its own run
model, and optionally its own router, through the plugin layer.

## System Structure

### Web backend

- **Location**: `argus/backend/`
- **Purpose**: serves the REST API, renders the server-side pages and holds
  all business logic.
- **Entry point**: `argus_backend.py`. `create_app()` returns the FastAPI
  application.
- **Layers**:
  - `controller/` — 19 modules. One router per feature: `testrun_api.py`,
    `client_api.py`, `view_api.py`, `planner_api.py`, `admin_api.py`,
    `notification_api.py`, `replay_api.py`, `ssh_api.py`, `cost_api.py`,
    `health_api.py`, `auth.py`.
  - `service/` — 31 modules and the `chat/` package. The business logic each router calls.
  - `models/` — 15 modules. `web.py` holds the core entities. `jira.py`,
    `github_issue.py`, `pytest.py`, `result.py`, `plan.py`, `view_widgets.py`,
    `ssh_key.py`, `run_config.py`, `run_cost.py`, `run_cost_rollup.py`,
    `release_summary.py`, `chat.py`,
    `runtime_store.py` and `argus_ai.py` hold the rest.
  - `util/` — 9 modules of shared helpers.
  - `rendering.py` — the template helpers the `.j2` files expect.
  - `db.py` — session setup.
  - `cli.py` — maintenance commands: `sync-models`, `refresh-issues`,
    `scan-jenkins`.
  - `service/health/` — the health process. The gunicorn master starts it
    as a detached process. It runs the `qatools-health` runner over
    ScyllaDB, nginx, the SSH key lookup, each S3 bucket, Jenkins, GitHub and
    Jira.
- **Execution model**: every route handler, auth dependency and service
  method that touches ScyllaDB is a coroutine on the uvicorn event loop. The
  models are `coodie.aio` documents; independent reads inside one request run
  together under `asyncio.gather`, bounded by `gather_limited` where the width
  follows the data. Jira, GitHub, Jenkins, SMTP, S3, JWKS and subprocess
  calls run in a worker thread through `asyncio.to_thread`. `db.py` pages
  every driver result through the asyncio bridge, so a result larger than one
  driver page comes back whole. Raw CQL survives only where the mapper cannot
  build the statement: a `WRITETIME` projection, two request-driven limits,
  and the map-index DDL at schema sync.

Two modules under `service/` are named `test_lookup.py` and
`test_hierarchy.py`. They hold production lookup logic. `pyproject.toml` lists
`argus/backend/service` in `norecursedirs` so pytest does not collect them. A
real test placed in that directory is not collected either.

`test_lookup.py` answers the release, group and test search from an index each
worker keeps in memory. A request rebuilds it from three table scans once it is
60 seconds old, so workers can disagree for up to a minute after a change.

### Plugin layer

- **Location**: `argus/backend/plugins/`
- **Purpose**: adds a test source without a change to the core.
- **Sources**: `sct`, `sirenada`, `generic`, `driver_matrix_tests`.
- **Contract**: a plugin directory holds a `plugin.py` that exports
  `PluginInfo`, a subclass of `PluginInfoBase` with five fields.

  | Field | Meaning |
  |---|---|
  | `name` | The key the loader registers the plugin under. |
  | `model` | The run model, a `PluginModelBase` subclass. |
  | `controller` | An `APIRouter` for routes the source needs, or `None`. |
  | `all_models` | Every document the source owns, for `sync-models`. |
  | `all_types` | Every user-defined type the source owns. |

  `loader.py` imports each `plugin.py` it finds and keys the result by `name`.
  A plugin owns no service. `ClientService` reads `AVAILABLE_PLUGINS` and calls
  the classmethods on the run model, such as `submit_run` and `load_test_run`,
  so a new source needs no change in the shared service. The `sct` and
  `driver_matrix_tests` sources add a service of their own for logic beyond
  those methods. The `generic` and `sirenada` sources add none, and `generic`
  sets `controller = None`.

### Frontend

- **Location**: `frontend/`, built into `public/dist/`
- **Purpose**: the browser interface.
- **Structure**: one directory per feature area, in PascalCase, with the main
  component named after the directory. `Stores/` holds shared state.
  `Common/` holds helpers and type definitions.
- **Entry points**: `vite.config.ts` declares 25. Each one loads from a Jinja
  template in `templates/`.

### Command line tool

- **Location**: `cli/`
- **Purpose**: reads test runs, release status and build data from a terminal
  or from CI.
- **Structure**: Go module with `cmd/`, `internal/`, `main.go` and a
  `Makefile`.
- **Command groups**: auth, config, logs, metrics, pytest results, test runs,
  search, ssh, users and views.
- **Credentials**: the system keyring. macOS Keychain, Windows Credential
  Manager or `pass` on Linux. The tool manages `cloudflared` for Cloudflare
  Access.

### SCT event processing

- **Location**: `argus/backend/plugins/sct/events/`
- **Purpose**: makes large event sets readable.
- **Trigger**: the SCT event submit route runs the processor as a FastAPI
  background task after it answers. The `sct_unprocessed_events` row of each
  `ERROR` and `CRITICAL` event stays until the processor handles it, and
  `cli.py process-event-queue`, on a maintenance timer, picks up the rows a
  background task did not finish.
- **Similarity**: `processor.py` embeds the events with BGE-Small-EN, 384
  dimensions, marks duplicates within a run and writes one table per severity.
- **Search**: `sct_event` lives in the `argus_tablets` keyspace, which uses
  tablets, with a ScyllaDB full-text index on `message`.
  `POST /api/v1/client/sct/events/search` ranks the events of every run by
  BM25 and groups them by run. The run page ranks the events it has loaded
  with a fuzzy match in the browser.
- **Summarization**: `summary_dispatcher.py` calls Claude through the
  `anthropic` client for each unique event. `ANTHROPIC_SUMMARY_MODEL` names the
  model and `ANTHROPIC_API_KEY` authenticates it. A token count gates each call
  through `EVENT_SUMMARIZATION_MIN_TOKENS`, default 150.
  `EVENT_SUMMARIZATION_ENABLED` and `EVENT_SUMMARIZATION_PROMPT_VERSION`
  control the rest. Four calls run at once per gunicorn worker by default.
- **Evaluation**: `eval/` holds the baseline, the metrics, the judge, the
  dedup step and the pricing model.

### Client library and reporter

- **Location**: `argus/client/`, `argus/common/`, `pytest-argus-reporter/`
- **Purpose**: lets a pipeline submit a run and its results.
- **Distribution**: `argus-alm` on PyPI, with the console commands
  `argus-client-generic` and `argus-driver-matrix-client`.
  `pytest-argus-reporter` ships as its own package.

The release summary (`service/release_summary.py`, table
`release_summary_v1`) holds one row per version of a release and one rolled-up
row per family. Two static timestamps on the partition decide freshness: every
release action writes `invalidated_at`, and a recompute writes `generated_at`
as the time it started. A read recomputes the whole release when
`invalidated_at` is not older than `generated_at`, from one read of its runs,
plans and issue links. [`docs/release_summary.md`](../release_summary.md)
defines the numbers.

The release and view chat (`service/chat/`, `controller/chat_api.py`, tables
`chat_*_v1`) answers with a language model through any OpenAI-compatible chat
completions endpoint. `llm.py` is the only module that knows the wire format;
the rest uses Argus's own message and stream types, so another API shape is
another adapter. Connections come from `CHAT_MODELS` in `argus_web.yaml` and
from `chat_configuration_v1`, whose tokens are Fernet-encrypted with a key
derived from `SECRET_KEY`. `chat_identity_v1` holds the assistant's name and
picture per connection, and which one is active.

- **Message tree**: `chat_history_v1` holds every message of an entity, with
  its parent. `chat_state_v1` holds the active branch (`head`) and a lock that
  lets one answer run at a time, both moved with lightweight transactions.
- **Background tasks**: a command such as a question returns at once, and the
  answer runs as an asyncio task in the worker (`service/chat/tasks.py`). The
  app's lifespan cancels running tasks at shutdown.
- **Events**: the first server-sent event stream in Argus. Each worker keeps a
  hub of its open streams (`service/chat/hub.py`), and one watcher per entity
  polls the entity's state row every 0.5 s to pick up what other workers
  wrote. A stream lasts 25 s and ends at once on the shutdown signal, so a
  restart never waits for it; the response turns nginx buffering off with
  `X-Accel-Buffering: no`.
- **Tools**: `tools.py` wraps existing services, limited to the entity's
  tests. Starting tests and linking issues only propose an action card;
  `actions.py` runs it once a user confirms.
- **Extensions**: `chat_mcp_server_v1` holds the MCP servers an admin
  registered, with each tool's mode; `service/chat/mcp.py` calls them through
  the `mcp` SDK, one session per call. `chat_skill_v1` holds the skills and the
  edited system prompt. The tools of one answer come from a per-answer
  toolbox: the built-in tools plus the switched-on MCP tools.
- **Memories**: `chat_memory_v1` and the append-only `chat_memory_revision_v1`.
  Findings are memories that the summary routes add to their response.

[`docs/release_chat.md`](../release_chat.md) describes the feature.

## Data Flow

1. A test pipeline runs. The client library or the pytest reporter submits the
   run to `client_api.py`.
2. The matching plugin service validates the payload and writes the run.
3. A run row carries its release, group and test identifiers directly.
   ScyllaDB has no joins, so a read needs no second query.
4. `cli.py scan-jenkins` reads job and build data from Jenkins.
5. `cli.py refresh-issues` refreshes the linked Jira and GitHub issues.
6. After the SCT event route answers, a background task embeds the new
   `ERROR` and `CRITICAL` events, marks duplicates and writes summaries.
7. The browser loads a page template, the bundle for that page fetches from
   the REST API, and the Svelte components render the result.

## Data Model Rules

ScyllaDB gives no joins, no foreign keys and no unique constraints. Three
rules follow.

- **Copy, do not reference.** A row carries the identifiers a reader needs.
- **Enforce uniqueness in the application.** Read through a secondary index
  first, then write.
- **Design the partition key for the read.** The key decides which queries are
  possible.

## External Integrations

| System | Purpose |
|---|---|
| ScyllaDB | Primary store. |
| Jenkins | Job and build data. |
| Jira | Issues linked to test runs. Argus sets the Seen Again Counter of a bug when a run is first linked to it or loses its last link. |
| GitHub | Issues linked to test runs, and OAuth sign-in. |
| Amazon S3 | Run artifacts. |
| Anthropic | Event summaries. |
| Cloudflare Access | Protects the deployed instance. The CLI authenticates through it. |
| Zeus | Reads the failed runs of the monitored tests from `/api/v1/jobs/queue`, which Argus fills when a run is finalized, and investigates them. Reads the monitored tests from `/api/v1/jobs/monitored` to poll Jenkins while Argus is down. |
| Prometheus | Scrapes application metrics. No automatic trigger opens an issue from a metric. A person reads the dashboard and files the issue. |

## Configuration

- `argus.local.yaml` — database connection for local work.
- `argus_web.yaml` — application secrets and service endpoints. Copy
  `argus_web.example.yaml` to start.
- `gunicorn.conf.py` — worker count, socket path, Prometheus multiprocess
  settings, and the hooks that start and stop the health process.
- `HEALTH_ENABLED`, `HEALTH_HOST` and `HEALTH_PORT` in `argus_web.yaml` turn
  on the health process and set its listener. `HEALTH_NGINX_URL` sets the
  URL of the nginx probe. `HEALTH_TOKEN` is the key that `/health` and
  `/metrics` of the health process require.
- The `EVENT_SUMMARIZATION_*` and `ANTHROPIC_*` keys in `argus_web.yaml`
  control event summarization.

Never commit a secret. `dev-db/` provides a local database, so no test needs a
production endpoint.

## Deployment Architecture

nginx accepts the request. It passes the request over a unix socket to
gunicorn, which runs 4 uvicorn workers. systemd starts the service. Prometheus
scrapes the metrics endpoint. A systemd timer runs `argus-cli
process-event-queue` from the same release.

When `HEALTH_ENABLED` is true, the gunicorn master starts the health process
on `when_ready` and stops it on `on_exit` through a pipe that only the master
holds. The process serves `/health`, `/health/ready` and `/metrics` on
`HEALTH_HOST:HEALTH_PORT`. `/health` and `/metrics` require
`Authorization: token <HEALTH_TOKEN>` when the key is set. Every answer comes from the last cached probe results. The
workers read `/health` for `GET /api/v1/health/summary`, and the navigation
bar shows the failing dependencies from it. The runner runs in its own
process because the multiprocess exposition of the workers drops a custom
collector, and four workers would probe every dependency four times.

A host runs a release bundle, not a checkout: `scripts/release/build-bundle.sh`
assembles one per architecture on every `v*` tag, with the built frontend,
the worker, its own CPython and every locked dependency inside. The nginx
configuration, the systemd units, log rotation and the host itself belong to
the QA Tools deployment repository. `docs/deployment.md` points there.

---
*Source*: codebase analysis at commit `fd9099a0`, 2026-09-07.
