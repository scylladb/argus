# Argus log map

This file is a map. The code at the deployed tag is the source of truth for
each log line. Before you quote a line, find its call at that tag:

```bash
git grep -n '<fixed part of the message>' v<version> -- argus/ argus_backend.py
```

## Layout of one host

The download puts the logs of the host under `<path>`:

| Path | Holds |
|---|---|
| `journal/argus.service.log` | The web service: four gunicorn workers in one stream |
| `journal/argus-scan-jenkins.service.log` | The Jenkins scan, every 5 minutes |
| `journal/argus-refresh-issues.service.log` | The GitHub and Jira issue refresh, every 15 minutes |
| `journal/argus-process-event-queue.service.log` | The sweep of unfinished SCT events, every 10 minutes |
| `units/<unit>.status` | The state of the unit. For `argus.service`: `Active: ... since <time>` and the `CGroup` lines with the release path |
| `system/` | The disk, the memory, the failed units and the timers |
| `window.txt` | The host, the resolved window and the journal files |

The archive holds no file from `/var/log/argus`. The gunicorn master writes
its own log there.

## Journal line shape

`LOG_FORMAT_REQUEST` in `argus/backend/util/logsetup.py`:

```text
<ISO time> argus-prod argus-web[<pid>]: [<LEVEL>] <<remote> - <url> - <endpoint>> - <module>::<function> - <message>
<ISO time> argus-prod argus-cli[<pid>]: [<LEVEL>] < -  - > - <module>::<function> - <message>
<ISO time> argus-prod systemd[1]: <unit message>
```

The host writes UTC. A line outside a request has `< -  - >`. The
`Exception in` lines and the access line of an exception other than
`APIException` also have `< -  - >`, so they do not name the client. A multi-line
message continues on the next lines with the same prefix and the same
timestamp, and without a level. A Python `UserWarning` has no level either.

An access line comes from uvicorn:

```text
[INFO] <<remote> - <path> - <endpoint>> - h11_impl::send - <remote>:0 - "<METHOD> <path> HTTP/1.0" <status>
```

The `endpoint` is the route name, `api.<module>.<function>`. Find the route
with `git grep -n 'name="<endpoint>"' v<version> -- argus/`.

## A failed request

`api_exception_handler` in `argus/backend/error_handlers.py` handles every
exception of a route. Each call makes a new trace ID and returns it to the
client in `response.trace_id`. The response has status 200, so the access
line of a failed request has status 200.

| Exception | Lines |
|---|---|
| `APIException`, `DataValidationError`, `RequestValidationError` | `[INFO] ... [TraceId: <id>] Endpoint <METHOD> <path> responded with error <class>: <message>`, then `Headers` and `Request Data Start` |
| Any other exception | `[ERROR] ... [TraceId: <id>] Exception in <METHOD> <path>` with the traceback, then `Headers` and `Request Data Start`, then `h11_impl::run_asgi - Exception in ASGI application` with a second traceback. The access line has `< -  - >` and status 200 |
| `NoHostAvailable`, `NoConnectionsAvailable` | `db_error_handler`. The database is not available |
| `AuthorizationError` | `authorization_error_handler`. No trace ID and no log line. The access line has status 403 |

The `Headers` block holds the `authorization` and `cookie` headers. The
`Request Data` block holds the request body up to `Request Data End`. Never
quote these blocks.

## Lifecycle lines

| Unit | Message | Marks |
|---|---|---|
| `argus.service` | `argus_backend::create_app - Starting Scylla Cluster connection...` | A worker starts |
| `argus.service` | `argus_backend::create_app - Ready.` | The worker connected to the database |
| `argus.service` | `on::startup - Application startup complete.` | The worker takes requests |
| `argus.service` | `summary_dispatcher::__init__ - Event summarization enabled (model=...)` | The event summarizer of the worker is on |
| `argus.service` | `server::on_tick - Maximum request limit of <n> exceeded. Terminating process.` | A normal recycle of one worker. A new worker starts about two seconds later |
| `argus.service` | `glogging::info - Worker exiting (pid: <pid>)` | A worker stopped |
| any | `_lifecycle::_notify_addition - New Cassandra host <Host: ...> discovered` | The database driver connected. Each process writes it at start |
| timers | `systemd[1]: Starting <unit> - <description>...` | A run starts |
| timers | `systemd[1]: Finished <unit>` and `Consumed <cpu> CPU time, <mem> memory peak` | The run ended with success |
| timers | `systemd[1]: <unit>: Failed with result '<reason>'` | The run failed |

The Jenkins scan writes `build_system_monitor::_walk_folder_stack` and
`build_system_monitor::collect` lines for each folder and each job, about
600,000 lines per hour. Search it with `grep`. Do not read it.

## Deployed version

| Source | Gives | Confirmed |
|---|---|---|
| The release path `/opt/argus/releases/argus-<v>/` in a traceback | The version of that worker | Yes |
| The `CGroup` lines of `units/argus.service.status` | The version that runs since the `Active: ... since` time | Yes, for an incident after that time |
| `argus_version` in `inventories/production/group_vars/all/vars.yml` of `scylladb/qatools`, at the last commit before the incident | The version that the inventory pins | No. The commit time is not the deploy time |

The tag of version `<v>` is `v<v>` in this repository.
