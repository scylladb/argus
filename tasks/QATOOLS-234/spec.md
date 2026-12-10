# QATOOLS-234 — Monitored jobs for Zeus autoinvestigation

## Overview

Two tables hold what is monitored. One has a row per monitored group, the
other a row per test that is monitored on its own or left out of its
monitored group. Admins fill them from a new Admin Panel section with four
pickers: the release grid, search, a release plan, and a view. Any user
switches one test on or off from the header of its runs. Zeus reads the
list from `GET /api/v1/jobs/monitored` with its API token. Each read works
out the monitored tests: each group is expanded to its current tests, so a
test added to a group later is picked up. Two more read routes under
`/api/v1/jobs` look up one job by build id or summarize several. Every route
returns the same job item, built on read from the current test, group and
release.

When a run of a monitored, enabled test is finalized with a failed status,
Argus writes it to a queue table. Zeus reads the queue after its cursor
every few seconds with `GET /api/v1/jobs/queue`, so it learns of the failure
from Argus and not from the end of the Jenkins build. Queue rows expire
after seven days.

## Constraints

- Release ids are never accepted. A release can reach the list only through
  the tests and groups of a plan or a view that an admin picked.
- A row carries only the test or group id. Tests move between groups and
  releases, so a copied group or release would go stale.
- The lists stay small, in the hundreds. Each read loads both tables in
  full, plus the tests of the monitored groups.
- A queue read costs one partition per day it spans, at most eight. Zeus
  reads it every few seconds, so no read touches the run tables.
- Queueing a run never fails its finalize call. SCT finalizes once and does
  not retry.

## Design

```mermaid
sequenceDiagram
    participant UI as Admin Panel
    participant A as Admin API
    participant S as MonitoredJobsService
    participant DB as ScyllaDB
    UI->>A: POST /monitored/add {test_ids, group_ids, plan_ids, view_ids}
    A->>S: add
    S->>DB: plans → tests + groups, views → groups + remaining tests
    S->>DB: write or clear test rows, then write group rows
    S-->>UI: {tests, groups, already, skipped_disabled}
```

```mermaid
sequenceDiagram
    participant R as Runs header
    participant J as Jobs API
    participant S as MonitoredJobsService
    participant Z as Zeus
    R->>J: GET / POST /api/v1/jobs/monitor/{test_id}
    J->>S: state / set_state
    S-->>R: {monitored, through_group, excluded, group}
    Z->>J: GET /api/v1/jobs/monitored (token)
    J->>S: monitored_items: group rows → current tests, plus test rows, minus exclusions
    S-->>Z: {items: [job item]}
    Z->>J: POST /api/v1/jobs/summary {build_ids}
    S-->>Z: {jobs, missing}
```

A test is monitored when it has a test row that is not an exclusion, or
when its group has a group row and the test has no exclusion row. Zeus gets
only the monitored tests that are enabled.

```mermaid
flowchart TD
    T[Test] --> D{Own test row?}
    D -->|yes, excluded| G1{Group monitored?}
    G1 -->|yes| X[Excluded]
    G1 -->|no| N[Not monitored]
    D -->|yes, not excluded| M[Monitored]
    D -->|no| G2{Group monitored?}
    G2 -->|yes| M
    G2 -->|no| N
```

Switching a test, from the runs header or by an admin:

| Action | Group monitored | Group not monitored |
|---|---|---|
| On | delete the exclusion row | write a test row |
| Off | write an exclusion row | delete the test row |

Adding from the Admin Panel:

| Input | Becomes |
|---|---|
| test id | switched on, as above |
| group id | a group row |
| plan id | its tests switched on, its groups as group rows |
| view id | its groups as group rows, its other tests switched on |
| a disabled test or group | skipped, counted in `skipped_disabled` |
| a test or group already monitored | left alone, counted in `already` |

The tests are switched on before the group rows are written, so a test
named next to its own group keeps its own row. Removing a group deletes its
group row and every test row of its tests, exclusions included. Removing a
test switches it off. Deleting a test, a group or a release in the release
manager deletes its rows. Moving the tests of a deleted group into another
group clears their exclusions, since they were left out of the old group.

Queueing a failed run:

```mermaid
sequenceDiagram
    participant SCT
    participant C as Client API
    participant S as MonitoredJobsService
    participant DB as ScyllaDB
    participant Z as Zeus
    SCT->>C: set status failed, then finalize
    C->>DB: save the run
    C->>S: queue_run(run)
    S->>DB: test, test row, group row
    alt failed, test_error, error or aborted, and monitored and enabled
        S->>DB: queue row in today's partition, 7 day TTL
    end
    Z->>C: GET /api/v1/jobs/queue?after=<cursor>
    C->>S: queue_items
    S->>DB: day partitions from the cursor's day to today, queued_at > cursor
    S-->>Z: {items, cursor}
```

The queue holds the runs whose final status is `failed`, `test_error`,
`error` or `aborted`, written once, at finalize. These are the runs the
Jenkins path of Zeus investigated: every status but `passed`. SCT sets the status and then finalizes,
after it uploaded the cluster logs. A run finalized twice is queued twice;
Zeus keys a run by its id and investigates it once.

The Admin Panel section `/admin/autoinvestigation` lists the monitored and
the excluded tests. They are grouped by release, then group, paginated on
the server, and built from flexbox components, not a table. A monitored
group shows a "Whole group" badge. An excluded test shows an "Excluded"
badge and an Include button. A group header carries a checkbox that selects
the group for removal.

The runs header carries a toggle left of the settings button for every
user. Its icon shows the two states. Its tooltip names the state and
whether it comes from the group.

| Condition | Behavior |
|---|---|
| A row's test or group no longer exists | The read skips the row |
| A test has no `build_system_url` | `jenkins_url` is built from `JENKINS_URL` and `build_system_id` |
| Neither is available | `jenkins_url` is `null` |
| A build id in a lookup matches no test | It is listed in `missing`. The by-build route raises `APIException` |
| More than 100 build ids | `DataValidationError` |
| Finalize of a run that passed, or of a test that is not monitored or not enabled | Nothing is queued |
| The queue write fails | Logged; the finalize answers as before |
| A queue read gives no `after` and no `since` | The last hour |
| A row queued in the last 30 seconds | Left for the next read, so a row that a slower worker writes with an earlier time UUID is not skipped |
| `after` or `since` older than seven days | Read from seven days ago |
| `after` is not a time UUID, `since` is not a finite number, or `limit` is outside 1..500 | `DataValidationError` |
| A finalized run has no build URL | Nothing is queued; Zeus could not use it |
| A non-admin calls an admin route | 403, as every admin route does |

## Contracts

### Outputs

The tables:

```sql
CREATE TABLE argus_monitored_test_v1 (
    test_id uuid PRIMARY KEY,
    added_by uuid,
    added_at timestamp,
    source text,     -- grid | search | runs | include | plan:<id> | view:<id>
    excluded boolean -- true: left out of its monitored group
);

CREATE TABLE argus_monitored_group_v1 (
    group_id uuid PRIMARY KEY,
    added_by uuid,
    added_at timestamp,
    source text
);

CREATE TABLE argus_investigation_queue_v1 (
    day text,             -- UTC date of queued_at, YYYY-MM-DD
    queued_at timeuuid,
    run_id uuid,
    run_type text,        -- the plugin name
    test_id uuid,
    build_id text,
    build_url text,       -- the run's build_job_url
    build_number int,
    status text,
    end_time timestamp,
    PRIMARY KEY (day, queued_at)
) WITH CLUSTERING ORDER BY (queued_at ASC);   -- rows written with a 7 day TTL
```

The job item. Every route below returns it:

```json
{
  "test_id": "8f2c…",
  "build_id": "scylla-master/longevity/longevity-100gb-4h-test",
  "name": "longevity-100gb-4h-test",
  "pretty_name": "Longevity 100GB 4h",
  "plugin_name": "scylla-cluster-tests",
  "enabled": true,
  "test_metadata": {},
  "group": {"id": "…", "name": "longevity", "pretty_name": "Longevity"},
  "release": {"id": "…", "name": "scylla-master"},
  "argus_url": "https://argus.scylladb.com/test/8f2c…/runs",
  "jenkins_url": "https://jenkins.scylladb.com/job/scylla-master/job/longevity/job/longevity-100gb-4h-test/",
  "monitored": true,
  "through_group": true,
  "excluded": false,
  "added_by": "…",
  "added_at": "2026-12-03T10:00:00Z"
}
```

`through_group` is `true` when the test's group is monitored. `added_by` and
`added_at` come from the test row, else from the group row, else are `null`.

Zeus routes, under `/api/v1/jobs`. Each takes `Depends(api_current_user)`,
so the `Authorization: token <t>` header works. Responses use the
`APIResponse` envelope.

```
GET  /api/v1/jobs/monitored
  → {"items": [job item]}                     # monitored and enabled, no paging

GET  /api/v1/jobs/by-build/{build_id:path}
  → job item

POST /api/v1/jobs/summary
  {"build_ids": ["scylla-master/tier1/…", …], "runs": 5}   # runs 1..20, ≤100 ids
  → {"jobs": [job item + {"last_runs": [
        {"run_id", "build_number", "status", "investigation_status",
         "start_time", "end_time", "url"}]}],
     "missing": ["unknown/build/id"]}

GET  /api/v1/jobs/monitor/{test_id}
POST /api/v1/jobs/monitor/{test_id}  {"monitored": true}
  → {"monitored": true, "through_group": false, "excluded": false,
     "group": {"id": "…", "name": "longevity", "pretty_name": "Longevity"}}
```

`url` in a run is the absolute `/test/{build_id}/{build_number}` page.

```
GET  /api/v1/jobs/queue?after=<timeuuid>&since=<epoch seconds>&limit=200
  → {"items": [{"cursor": "<timeuuid>", "queued_at": "…", "run_id": "…",
                "run_type": "scylla-cluster-tests", "test_id": "…",
                "build_id": "scylla-master/longevity/…",
                "build_url": "https://jenkins.scylladb.com/job/…/42/",
                "build_number": 42, "status": "failed", "end_time": "…"}],
     "cursor": "<timeuuid>"}   # the last item's on a full page, else the end of the settled window
```

`after` wins over `since`. Items come in `queued_at` order, oldest first.
Fewer items than `limit` means the reader caught up.

Admin routes, under `/admin/api/v1/monitored`, with the Admin role:

```
GET  /admin/api/v1/monitored?query=&releaseId=&offset=0&limit=50
  → {"items": [job item], "total": 123}       # monitored and excluded, sorted release, group, test

POST /admin/api/v1/monitored/add
  {"test_ids": [], "group_ids": [], "plan_ids": [], "view_ids": [], "source": "grid"}
  → {"tests": 12, "groups": 1, "already": 3, "skipped_disabled": 1}

POST /admin/api/v1/monitored/remove
  {"test_ids": [], "group_ids": []}
  → {"tests": 2, "groups": 1}
```

### Module API

```python
class MonitoredJobsService:
    async def add(self, user: User, test_ids: list[UUID], group_ids: list[UUID],
                  plan_ids: list[UUID], view_ids: list[UUID], source: str) -> dict[str, int]: ...
    async def remove(self, test_ids: list[UUID], group_ids: list[UUID]) -> dict[str, int]: ...
    async def state(self, test_id: UUID) -> dict: ...
    async def set_state(self, user: User, test_id: UUID, monitored: bool) -> dict: ...
    async def forget_tests(self, test_ids: list[UUID]) -> None: ...
    async def forget_exclusions(self, test_ids: list[UUID]) -> None: ...
    async def forget_groups(self, group_ids: list[UUID]) -> None: ...
    async def list_items(self, query: str, release_id: UUID | None,
                         offset: int, limit: int) -> dict: ...
    async def monitored_items(self) -> list[dict]: ...
    async def by_build(self, build_id: str) -> dict: ...
    async def summary(self, build_ids: list[str], runs: int) -> dict: ...
    async def queue_run(self, run: PluginModelBase) -> bool: ...   # True: queued
    async def queue_items(self, after: str | None, since: float | None,
                          limit: int) -> dict: ...   # after: a time UUID; since: epoch seconds
```

`ClientService.finish_run` calls `queue_run` after it saved the run.

`ReleaseManagerService` calls `forget_tests`, `forget_exclusions` and
`forget_groups` from its delete paths.

## Risks

| Risk | Response |
|---|---|
| A view built from a whole release adds its releng tests | The add reports the count and the list shows every test; an admin removes the unwanted ones. No release control exists |
| A monitored group picks up a test nobody meant to monitor | The test shows in the list and on its runs header; any user excludes it there |
| Any user can switch a test on, and Zeus spends work on it | The admin list shows who added each test and when |
| The release grid shows only groups with stats | The search and plan pickers cover the rest |
| A run that never finalizes, or a build that fails before its run exists, is not queued | Zeus polls Jenkins for these only while Argus is down; the gap is accepted |
| Zeus stays away longer than seven days | It reads from seven days ago and misses older runs |

## Deferred work

- Zeus reads the queue, and polls Jenkins for the monitored jobs only while
  Argus is down. That change lives in the Zeus repository. The item keeps
  `jenkins_url` for the fallback.

## Decisions

- A group is stored as a group and expands to its current tests on each
  read, so a test added later is monitored. (build)
- A test of a monitored group can be excluded on its own. The exclusion is
  a test row with `excluded` set, so one table holds every per-test
  choice. (build)
- Zeus gets a flat list of tests, and Zeus decides how to poll Jenkins. (spec)
- The by-build lookup lives under `/jobs/by-build/` and not under `/test/`,
  so the greedy path converter does not meet `/test/{test_id}/runs`. (spec)
- Any logged-in user switches a single test from its runs header. Groups,
  plans and views stay with admins, since they change many tests at
  once. (build)
- Rows are deleted and not flagged: the list has no history to keep. (spec)
- The dark theme gives `.shadow-sm` a small shadow of its own. It gave every
  shadow size the same large one, which made the group panels heavy, and
  the change reaches every `shadow-sm` element in the dark theme. (build)
- Argus queues the failed runs of monitored tests and Zeus pulls them,
  instead of Zeus polling Jenkins for them. Zeus starts as soon as the run
  is final, and Jenkins sees no extra load. (review)
- A run is queued at finalize, when its status is final and its cluster
  logs are uploaded. Queueing on the first log upload would also queue the
  runs that pass. (review)
- A read stops 30 seconds before now. Four workers write the queue, and
  a row can land after a row with a later time UUID, as late as a write the
  driver retries after a timeout; the delay keeps the cursor from passing
  it. Zeus waits up to 30 seconds more, still well before the Jenkins
  build ends. (review)
- The queue is partitioned by day and expires after seven days, so a read
  after a cursor costs a few partitions and the table needs no
  cleanup. (review)
