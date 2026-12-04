---
name: argus-incident
description: >
  Use when a developer asks why Argus failed in production at a given time —
  an API error with a trace ID, a 500 or an error page, a failed run or result
  submit, a test that the Jenkins scan did not import, a stale issue state, an
  SCT event that was not processed — and the answer needs the production
  journal and the code of the deployed version.
---

# Skill: Argus Incident

Explains one production failure of Argus with a timeline. Each row has a UTC
time, a quoted log line, and a `file:line` at the deployed version.

## When to use

A developer tool, run in Claude Code from this repository. Argus does not
load it. The input is a symptom and a time. A trace ID from an API error
response, a request path, or a run ID makes the search faster.

`references/log-map.md` gives the log layout of the host, the line shapes,
the lines of a failed request, and the units of the maintenance timers.

Do not use it for a failure on staging or on a developer machine. Read the
local journal there. Do not use it for an SCT or pytest failure that Argus
only shows. Read the logs of the test run.

## Steps

### Step 1 — Check the plugin

When `qatools-ops:download-logs` is not in your skill list, stop and print:

```text
/plugin marketplace add git@github.com:scylladb/qatools.git
/plugin install qatools-ops@qatools
```

### Step 2 — Get the UTC time

Get the time of the symptom from the user, the error response, a Jira
comment, or a GitHub comment. Convert it to UTC. When no evidence gives a
time, ask the user for the time or a wider window. Do not guess.

### Step 3 — Select the unit

| The symptom is in | Unit |
|---|---|
| A page, an API call, the `argus` CLI, a client library call, an SCT or pytest submit | `argus.service` |
| A Jenkins job that is not an Argus test | `argus-scan-jenkins.service` |
| The state of a GitHub or Jira issue in Argus | `argus-refresh-issues.service` |
| An SCT event without a summary or an embedding | `argus.service`, then `argus-process-event-queue.service` |

Download one unit at a time. One hour of `argus-scan-jenkins.service` is
about 160 MB of text.

### Step 4 — Download the window

Use `/qatools-ops:download-logs` with these parameters:

| Parameter | Value |
|---|---|
| `INVENTORY` | `production` |
| `SERVICE` | The unit of Step 3 |
| `ARGS` | `'-e download_logs_hosts=argus'` |
| `SINCE`, `UNTIL` | 10 minutes before and after the time. 30 minutes at most for `argus-scan-jenkins.service` |
| `UNPACK_DIR` | `~/investigations/<Jira key>`, or `~/investigations/argus-<UTC date>` |

The download catalog has no `argus` entry, and the play runs on the `zeus`
and `maia` hosts by default. `ARGS` selects the `argus` host group.

1. Show the user the size line of the host. `window.txt` gives the host name.
2. When the host reports `units=0`, stop and name the host and the unit.
3. When the download skill reports an error, follow its error table. Do not
   run `make` in another form.

### Step 5 — Find the failure

Set `LOG=<path>/journal/<unit>.log`.

For `argus.service`, search in this order. Stop at the first search that
finds the failure. The second `grep` of each command keeps only the lines
with a level, so it drops the content of the `Headers` and `Request Data`
blocks. The filter matches the level only right after the journal prefix, so
the text of a message cannot match it:

```bash
grep -n -F '[TraceId: <trace id>]' "$LOG" | grep -E '^[0-9]+:[^ ]+ [^ ]+ [^ ]+\[[0-9]+\]: \[[A-Z]+\] '
grep -n -E '\[(ERROR|WARNING)\]|responded with error' "$LOG" | grep -E '^[0-9]+:[^ ]+ [^ ]+ [^ ]+\[[0-9]+\]: \[[A-Z]+\] '
grep -n -F '<request path>' "$LOG" | grep -E '^[0-9]+:[^ ]+ [^ ]+ [^ ]+\[[0-9]+\]: \[[A-Z]+\] '
```

Keep only the lines within a few seconds of the time, or on the path of the
symptom. Another error in the same window is not the failure.

1. Read the traceback of an `Exception in <METHOD> <path>` line. It
   continues on the next lines with the same `argus-web[<pid>]` prefix and
   the same timestamp. It ends at the line with the exception class. This
   command prints it and stops before the `] Headers` line. The trace ID
   holds `/` and `+`, so `awk` compares it as a fixed string:

   ```bash
   grep -F 'argus-web[<pid>]' "$LOG" \
     | awk -v id='[TraceId: <trace id>] Exception in ' 'index($0, id) {p=1} /\] Headers$/ {p=0} p'
   ```

2. Do not read or print the lines from `] Headers` to `Request Data End`.
   They hold the request headers, the cookies, and the request body.
3. A failed request writes an access line with status 200, because the
   error response has status 200. The access line of an exception other
   than `APIException` has `< -  - >` in place of the request context. A
   `h11_impl::run_asgi - Exception in ASGI application` line follows it.
4. The status of an access line does not show a failure. Count the
   `Exception in` and `responded with error` lines of the same path to show
   whether the failure repeats.
5. A `server::on_tick - Maximum request limit of <n> exceeded` line is a
   normal worker recycle, not a failure.

For a timer unit, find the run that covers the time. A run starts at
`systemd[1]: Starting <unit>` and ends at `Finished <unit>` or
`Failed with result`. Each run has one `argus-cli[<pid>]`.

```bash
grep -n -E 'systemd\[1\]: |\[(ERROR|WARNING|CRITICAL)\]' "$LOG"
```

When the window holds no matching line, widen it once with Step 4. Then
report what the logs show.

### Step 6 — Find the deployed version

1. Take the version from the release path
   `/opt/argus/releases/argus-<v>/` in the traceback.
2. When the failure has no traceback, read `<path>/units/<unit>.status`.
   When the incident is after its `Active: ... since` time, the release path
   in the `CGroup` lines gives the version. An idle timer unit has no
   `CGroup` lines.
3. When the incident is before that time, or the unit has no `CGroup`
   lines, find the remote of the qatools
   checkout that points at `scylladb/qatools` with
   `git -C <qatools checkout> remote -v`. Run
   `git -C <qatools checkout> fetch <remote>`. Find the last commit before
   the incident:

   ```bash
   git -C <qatools checkout> log -1 --before='<UTC time>' --format=%H \
     <remote>/main -- inventories/production/group_vars/all/vars.yml
   ```

   Read `argus_version` with
   `git -C <qatools checkout> show <sha>:inventories/production/group_vars/all/vars.yml`. Mark this
   version as not confirmed. The commit time is not the deploy time.

### Step 7 — Write the timeline

For each event, find the log call at the deployed tag. When the tag is missing,
find the remote that points at `scylladb/argus` with `git remote -v`, and
run `git fetch <remote> --tags`:

```bash
git grep -n '<fixed part of the message>' v<version> -- argus/ argus_backend.py
```

A traceback frame gives the file and the line. Remove the prefix
`/opt/argus/releases/argus-<v>/` to get the repository path. A frame under
`lib/` is a third-party package. A `systemd[1]` line comes from the unit in
`roles/argus/templates/` of `scylladb/qatools`.

Write the table:

```markdown
| Time (UTC) | Event | Code (v0.17.1) |
|---|---|---|
| 06:35:35 | `[TraceId: Og3J…] Exception in POST /api/v1/client/ssh/tunnel` | `argus/backend/error_handlers.py:96` |
| 06:35:35 | `register_tunnel` calls `TunnelService().register_tunnel` | `argus/backend/controller/ssh_api.py:38` |
| 06:35:35 | `TunnelServiceException: public_key is required` | `argus/backend/service/tunnel_service.py:206` |
```

After the table, state the failure in two to four sentences.

### Step 8 — Check the quotes

Before a quote leaves the machine, search it for `Authorization`, `Bearer`,
`Cookie`, `session=`, `token`, `ghp_`, `gho_`, `github_pat_`, `sk-ant-`,
`xox` and `AKIA`. Remove each match together with its value. The value
starts after the separator (`=`, `:` or a space) and ends at the next space,
comma, quote or line end. Remove the query string of each URL,
because a client can put a key in it. Shorten a trace ID to its first four
characters.

### Step 9 — Hand off

1. Offer `/qatools-sdlc:issue` with the timeline. An Argus defect goes to the
   `ARGUS` project.
2. After the issue has a key, offer `/qatools-sdlc:rca <KEY>`.
3. Print the `UNPACK_DIR` path. Tell the user to delete it when the issue is
   closed.

## Rules

- Do not change anything on the host. Read the logs only. The host serves
  production.
- Never quote a `Headers` or a `Request Data` block. They hold tokens,
  cookies, and request bodies.
- Quote only the lines that the timeline needs. Never attach a raw log or an
  archive to Jira or GitHub. The logs hold user names and client addresses.
- The code at the deployed tag is the source of truth for each log line.
  `references/log-map.md` is a map.

## Common mistakes

| Mistake | Fix |
|---|---|
| A `file:line` from the working tree | Take every line number from `git show v<version>:<path>`. Line numbers change between versions |
| A download of `argus*` for a web failure | The Jenkins scan fills the archive. Download `argus.service` only |
| A traceback line of another worker | Keep the `argus-web[<pid>]` of the `Exception in` line. Four workers write to one journal |
| A search for an access line with status 500 | A failed API request logs status 200. Search for the trace ID, `[ERROR]` or `responded with error` |
| A `grep` that prints the `Headers` dict | Pipe each search through `grep -E '^[0-9]+:[^ ]+ [^ ]+ [^ ]+\[[0-9]+\]: \[[A-Z]+\] '`. The dict line has no level |
| A local file time used as the event time | Use the time in the log line. The host writes UTC |
