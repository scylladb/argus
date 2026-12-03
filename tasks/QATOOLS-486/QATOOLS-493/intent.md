# QATOOLS-493 — Investigate Argus production failures from downloaded logs

## Problem

A developer who asks "why did Argus fail on <date>" must do each step by
hand. The developer finds the UTC time of the failure, gets the logs from the
production host, finds the failing request or timer run in the logs, and reads
the code at the deployed version. No skill in this repository does these
steps, so each investigation starts from zero.

Argus logs to the journal only. The web service, `argus.service`, writes one
stream for four gunicorn workers. Each maintenance timer writes its own unit
journal. One hour of `argus-scan-jenkins.service` holds about 600,000 lines,
so a plain read of the window does not work.

The exception handler logs the request headers and the request body of each
failed request. These lines can hold tokens and session cookies.

## Who it affects

The developers of Argus who investigate a production failure of the web
application or of a maintenance timer.

## Evidence

QATOOLS-493:

```text
After we have user to access Argus logs it, we should have a skill that will help us investigating incidents
```

The `qatools-ops` plugin gives the skill `/qatools-ops:download-logs`. Its
catalog in `playbooks/download-logs.yml` of `scylladb/qatools` has entries
for `zeus` and `maia` only, and the play runs on `zeus:maia` by default:

```yaml
  hosts: "{{ download_logs_hosts | default('zeus:maia') }}"
```

`docs/argus.md` in `scylladb/qatools`:

```text
| Application (stderr of `argus.service`) | journald, `Compress=yes`, from `roles/logging` | `MaxRetentionSec=90day`, `SystemMaxUse=4G` |
```

`argus/backend/error_handlers.py`:

```python
        LOGGER.error("[TraceId: %s] Headers\n%s", trace_id, dict(asgi_request.headers))
        LOGGER.error("[TraceId: %s] Request Data Start\n%s\nRequest Data End", trace_id, body)
```

The Maia repository has the same skill for Maia, `maia-incident`
(QATOOLS-495). The Zeus repository has `zeus-incident` (QATOOLS-494).

## What good looks like

- From a request such as "why did the run submit fail on 2026-12-03 at
  06:35", or from a trace ID in an API error response, a developer skill gives
  a timeline with UTC times, quoted log lines, and code references at the
  deployed version.
- The skill gets the logs with `/qatools-ops:download-logs` and needs no
  change to the download catalog.
- The skill is read-only on the hosts. It never quotes the header or the
  request body lines. It never attaches raw logs to Jira or GitHub. It tells
  the user to delete the unpacked directory when the issue is closed.

## Out of scope

The download of the logs, which the `qatools-ops` plugin owns. A change to
the download catalog, for example an `argus` entry or the gunicorn log
`/var/log/argus/argus.log`. A change to the Argus runtime code or to its
logging.
