# QATOOLS-493 — Investigate Argus production failures from downloaded logs

**Parent**: QATOOLS-486 · no parent design. QATOOLS-486 is a story that
collects process improvements of the team.

## Overview

A new developer skill, `argus-incident`, takes a symptom and a UTC time, or a
trace ID from an API error response. It downloads a narrow window of the
Argus journals with `/qatools-ops:download-logs`. It finds the failing request
by its trace ID, its path, or its time, or the failing timer run by its unit.
It reads the traceback, ties each timeline row to the code of the deployed
version, and hands off to `/qatools-sdlc:issue` and `/qatools-sdlc:rca`. The
repository enables the `qatools-ops` plugin and its permission rules.

## Constraints

- Only `/qatools-ops:download-logs` gets the logs. The download catalog has
  no `argus` entry, and the play runs on `zeus:maia` by default. The skill
  sets the host group of the play with `ARGS` and asks for the units by
  pattern. It keeps no copy of the download parameters, the window rules or
  the errors.
- The skill is a developer tool in `.claude/skills/`. Argus does not load it,
  and the change touches no runtime code.
- One hour of `argus-scan-jenkins.service` is about 160 MB and 600,000
  lines. The skill downloads only the units that the symptom needs.
- The source code at the deployed version is the source of truth for every
  log line. The reference file of the skill is a map, not a contract.

## Design

```mermaid
flowchart TD
    R[Request: symptom + time, or trace ID] --> T[Pin the UTC time]
    T --> U{Which unit?}
    U -->|web request, page, API client| W[download SERVICE=argus.service]
    U -->|Jenkins scan, issue refresh, event queue| M[download SERVICE=argus-unit.service]
    W --> F[Find the request: trace ID, path, or time]
    M --> G[Find the run: systemd Starting to Finished or Failed]
    F --> V[Deployed version: traceback path or CGroup line]
    G --> V
    V --> C[Tie each row to file:line at that tag]
    C --> H[Hand off: /qatools-sdlc:issue, then /qatools-sdlc:rca]
```

The web service writes one journal stream for four gunicorn workers. Each
line names its worker by `argus-web[<pid>]`. A failed request writes an
`api_exception_handler` line with a trace ID, and the API response gives the
same trace ID to the client. The trace ID is the first search key. The path
and the time are the second.

A multi-line message, such as a traceback, continues on the next lines with
the same worker prefix and the same timestamp, and without a level.

The deployed version comes from the first source that gives it:

1. The release path `/opt/argus/releases/argus-<v>/` in the traceback.
2. The `CGroup` line of `units/argus.service.status`, when the incident is
   after its `Active: ... since` time.
3. `argus_version` in `inventories/production/group_vars/all/vars.yml` of
   the qatools checkout, at the last commit before the incident. The skill
   marks it as not confirmed.

| Condition | Behavior |
|---|---|
| The `qatools-ops` plugin is not installed | Stop and print the two install commands |
| The download skill reports an error | Follow its error table. Do not run `make` directly |
| No evidence gives a time | Ask the user for the time or a wider window. Do not guess |
| A host reports `units=0` | Stop and name the host and the unit pattern |
| The window holds no matching line | Widen the window once, then report what the logs show |
| The failure is in the gunicorn master, not in a worker | Report it. `/var/log/argus/argus.log` is not in the archive |

## Contracts

### Inputs

```text
/qatools-ops:download-logs INVENTORY=production SERVICE=<unit> \
    ARGS='-e download_logs_hosts=argus' SINCE=<UTC> UNTIL=<UTC> UNPACK_DIR=<dir>
    # report line per host: <size> units=N journals=N files=N <path>
    # <path>/window.txt: host, resolved window, journal files
    # <path>/journal/<unit>.log
    # <path>/units/argus.service.status: Active since, CGroup release path
```

The journal line shape, from `LOG_FORMAT_REQUEST` in
`argus/backend/util/logsetup.py`:

```text
<ISO time> argus-prod argus-web[<pid>]: [<LEVEL>] <<remote> - <url> - <endpoint>> - <module>::<function> - <message>
<ISO time> argus-prod argus-cli[<pid>]: [<LEVEL>] < -  - > - <module>::<function> - <message>
<ISO time> argus-prod systemd[1]: Starting|Finished|Failed <unit> ...
```

The lines of a failed request, from `argus/backend/error_handlers.py`:

```text
# APIException, RequestValidationError
[INFO]  ... error_handlers::api_exception_handler - [TraceId: <id>] Endpoint <METHOD> <path> responded with error <class>: <message>
[INFO]  ... error_handlers::api_exception_handler - [TraceId: <id>] Headers
[INFO]  ... error_handlers::api_exception_handler - [TraceId: <id>] Request Data Start
# any other exception
[ERROR] ... error_handlers::api_exception_handler - [TraceId: <id>] Exception in <METHOD> <path>
    <traceback lines>
[ERROR] ... error_handlers::api_exception_handler - [TraceId: <id>] Headers
[ERROR] ... error_handlers::api_exception_handler - [TraceId: <id>] Request Data Start
```

### Outputs

The result of `argus-incident`:

```markdown
| Time (UTC) | Event | Code (v0.17.1) |
|---|---|---|
| 06:35:35 | `[TraceId: Og3J…] Exception in POST /api/v1/client/ssh/tunnel` | `argus/backend/error_handlers.py:96` |
| 06:35:35 | `TunnelServiceException: public_key is required` | `argus/backend/service/tunnel_service.py:206` |
```

The rows of `.claude/settings.json`:

```json
{
  "permissions": {
    "allow": ["Bash(make -C * download-logs *)", "Bash(cat)", "Bash(grep *)"]
  },
  "enabledPlugins": { "qatools-sdlc@qatools": true, "qatools-ops@qatools": true }
}
```

## Risks

| Risk | Response |
|---|---|
| The `Headers` and `Request Data` lines hold tokens, cookies and request bodies. A quoted line can leak one to Jira or GitHub. | The skill never quotes these lines. It checks each quote for token patterns before the quote leaves the machine. It never attaches a raw log. |
| A wide window of all `argus*` units is hundreds of MB and fills `/run` on the host. | The skill asks for one unit and a window of 30 minutes or less. |
| The reference file drifts from the code. | It names modules and format strings, not line numbers. The code at the deployed tag is the source of truth. |
| The unpacked logs stay on the workstation. | The skill prints the path and tells the user to delete it when the issue is closed. |

## Deferred work

An `argus` entry in the download catalog of `scylladb/qatools` with the
gunicorn log directory `/var/log/argus`. The skill then drops `ARGS` and
reads the master log too.

## Decisions

- The skill is named `argus-incident`, the same shape as `maia-incident` and
  `zeus-incident`. (spec)
- The skill lives in `.claude/skills/`. The skills in `skills/` are for the
  users of Argus. This one is for the developers of this repository. (spec)
- The skill selects the hosts with `ARGS='-e download_logs_hosts=argus'`. The
  task does not change the download catalog. (spec)
- The work continues without a parent design. The change is a developer tool
  that touches no runtime code. (spec)
