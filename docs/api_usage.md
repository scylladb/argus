# Argus API

To use argus API the user first should generate an API token. To do so, proceed to the Profile Page inside the application and locate the button to generate the token. WARNING: The token will be shown only once, so be sure to save it after copying. For each API call, the token should be provided as part of Authorization header, example:

```sh
curl --request GET \
 --url https://argus.scylladb.com/api/v1/client/driver_matrix/test_report?buildId=example/driver-matrix/test \
 --header "Authorization: token YourTokenHere"
```

## Current endpoints

```http
GET /api/v1/client/driver_matrix/test_report
```

Accepts following parameters:

| Parameter | Type | Description |
| --------- | ---- | ------------|
| buildId          | string     | build id of the test to query            |

```json
{
  "response": {
    "build_id": "example/driver-matrix/test",
    "release": "xxxxxxxx",
    "test": "testing-driver-matrix",
    "versions": {
      "datastax": [
        "pytest.datastax.v3.3.24.0",
        "pytest.datastax.v3.3.25.0",
        "pytest.datastax.v4.3.24.0",
        "pytest.datastax.v4.3.25.0"
      ],
      "scylla": [
        "pytest.scylla.v3.3.24.8",
        "pytest.scylla.v3.3.25.5",
        "pytest.scylla.v4.3.24.8",
        "pytest.scylla.v4.3.25.5"
      ]
    }
  },
  "status": "ok"
}
```

```http
POST /api/v1/planning/plan/trigger
```

Accepts following payload:

Type: application/json

| Parameter | Type | Description |
| --------- | ---- | ------------|
| release          | string     | Release name to trigger plans in (can be mixed vith version to narrow filter)            |
| plan_id          | string     | Specific plan id to trigger            |
| version          | string     | Target scylla version of plans to trigger             |
| common_params          | object{ param_name: value }     | Common parameters, such as backend            |
| params          | object{ param_name: value }[]     | specific job parameters            |

Example payload:

```json
{
  {
  "version": "2024.3.1~rc0",
  "release": "scylla-master",
  "plan_id": "some-plan-uuid",
  "common_params": {
      "instance_provision": "spot",
  },
  "params": [
      {
          "test": "longevity",
          "backend": "aws",
          "region": "eu-west-1",
          "scylla_ami_id": "ami-abcd"
      },
      {
          "test": "longevity",
          "backend": "azure",
          "region": "us-east1",
          "azure_image_id": "/subscriptions…",
      }
  ]
  }

}
```

```json
{
  "response": {
    "jobs": [
      "http://jenkins/path/job/one/1",
      "http://jenkins/path/job/two/3",
      "http://jenkins/path/job/three/5",
      "http://jenkins/path/job/four/9"
    ],
    "failed_to_execute": [
      "path/job/one",
      "path/job/two",
      "path/job/three",
      "path/job/four"
    ]
  },
  "status": "ok"
}
```

Additionally, this endpoint is available inside `argus-client-generic` executable, as follows:

```bash
argus-client-generic trigger-jobs --api-key $key --version $version --plan_id $id --release $release --job-info-file $file_path
```

`--job-info-file` is a .json file containing `common_params` and `params` parts of the payload, everything else is specified on the command line.


```http
GET /api/v1/run_configs/param_names
```

Searches the catalogue of flattened run configuration parameter names. SCT's
keys arrive prefixed with the config name, as in `sct_config.unified_package`.

| Parameter | Type | Description |
| --------- | ---- | ------------|
| query     | string  | case-insensitive substring; omit it to list from the start |
| limit     | integer | 1 to 100, default 100 |

```json
{
  "status": "ok",
  "response": [
    "sct_config.unified_package",
    "sct_config.backend"
  ]
}
```

```http
GET /api/v1/run_configs/param_values
```

Lists the distinct values a single parameter has taken.

| Parameter | Type | Description |
| --------- | ---- | ------------|
| name      | string  | required, the parameter name |
| query     | string  | case-sensitive **prefix** of the value |
| limit     | integer | 1 to 100, default 100 |

```json
{
  "status": "ok",
  "response": [
    "aws",
    "gce"
  ]
}
```

Both endpoints back the config parameter filter of the Test Dashboard view
widget (ARGUS-157).



```http
POST /api/v1/client/testrun/{run_id}/cost/estimated
```

Sets the estimated cost of a run. The producer computes the amount; Argus
stores it. Repeating the call replaces the stored estimate and its unpriced
roles. An estimate that names unpriced roles is partial: the amount covers
the priced roles only.

Accepts following payload:

Type: application/json

| Parameter | Type | Description |
| --------- | ---- | ------------|
| value          | number     | Estimated cost of the run in USD. Zero or more, and finite            |
| unpriced          | string[], optional     | Roles the producer could not price, such as `db`. Each not blank; surrounding spaces are trimmed. A repeated role is stored once            |

Example payload:

```json
{"value": 80.0, "unpriced": ["db"]}
```

```json
{
  "response": {
    "run_id": "b0a0e5ba-bd37-4f4e-bd1c-b4e0d4f80a1e",
    "estimated_cost": 80.0,
    "unpriced": ["db"]
  },
  "status": "ok"
}
```

```http
POST /api/v1/client/testrun/{run_id}/cost/items
```

Submits the final cost of one or more named resources. Argus sums every item
of the run into the run's actual cost. Send an item as soon as its price is
known, and send nothing for a resource whose price is unknown, because a zero
is stored as a real figure. An item is keyed by its name, so repeating a name
replaces that item. One call is applied as a single batch, so either every item
of it lands or none does.

Accepts following payload:

Type: application/json

| Parameter | Type | Description |
| --------- | ---- | ------------|
| items          | object[]     | The cost items. Names must be unique within one payload            |
| items[].name          | string     | Resource name, not empty            |
| items[].category          | string     | Free-form category, such as `db_node` or `loader`            |
| items[].cost          | number     | Final cost of the resource in USD. Zero or more, and finite            |
| items[].pricing_tier          | string, optional     | Pricing tier, such as `spot`            |
| items[].leaked          | boolean, optional     | Marks a resource found after the run ended. Defaults to false            |

Example payload:

```json
{
  "items": [
    {"name": "longevity-db-node-1", "category": "db_node", "cost": 12.30, "pricing_tier": "spot"},
    {"name": "longevity-loader-1", "category": "loader", "cost": 3.70}
  ]
}
```

```json
{
  "response": {
    "run_id": "b0a0e5ba-bd37-4f4e-bd1c-b4e0d4f80a1e",
    "submitted": 2,
    "actual_cost": 16.0
  },
  "status": "ok"
}
```

```http
GET /api/v1/cost/run/{run_id}
```

Reads the cost of one run. A figure that was never reported is `null`, never
zero. Items are sorted by category, then by name. `estimate_unpriced` lists
the roles a partial estimate left unpriced; it is empty for a complete
estimate and when no estimate was reported. `actual_cost` is the sum of the
items. It stays `null` until an item arrives, also after the run ends, and
never takes the estimate.

```json
{
  "response": {
    "estimated_cost": 118.4,
    "estimate_unpriced": [],
    "actual_cost": 16.0,
    "items": [
      {"name": "longevity-db-node-1", "category": "db_node", "cost": 12.3,
       "pricing_tier": "spot", "leaked": false},
      {"name": "longevity-loader-1", "category": "loader", "cost": 3.7,
       "pricing_tier": null, "leaked": false}
    ],
    "by_category": {
      "db_node": 12.3,
      "loader": 3.7
    }
  },
  "status": "ok"
}
```

```http
GET /api/v1/cost/explorer
```

Aggregates the cost of every run in a time window from the rollup
`run_cost_by_month_v1`, for the Cost Explorer page and the view widget.

| Query parameter | Type | Description |
|---|---|---|
| from | ISO datetime, optional | Start of the window, inclusive. Default: 90 days before `to`, at 00:00 UTC |
| to | ISO datetime, optional | End of the window, exclusive. Default: now. At most 366 days after `from` |
| releaseName | string, repeatable | Release names as the releases page shows them; an unknown name is an error |
| groupId, testId | UUID, repeatable | A run must match one value of every parameter given |
| viewId | UUID, optional | A run must match any release, group or test of the view |
| backend | string, repeatable | The run's backend, such as `aws` |
| plugin | string, repeatable | The run's plugin, such as `scylla-cluster-tests` |
| status | string, repeatable | The run's status, such as `failed` or `test_error` |
| tier | `spot`, `on-demand`, repeatable | Which spend the figures sum. Default: every tier |
| breakdown | `group`, `test` | The rows under each release. Default `group` |
| granularity | `day`, `week`, `month` | The buckets of the series, in UTC; a week starts on Monday. Default `week` |

```json
{
  "response": {
    "window": {"from": "2026-10-01T00:00:00+00:00", "to": "2026-10-31T00:00:00+00:00",
               "granularity": "week", "breakdown": "group", "tiers": []},
    "span": {"from": "2026-02-03T09:12:00+00:00", "to": "2026-10-28T22:40:00+00:00"},
    "tiles": {"spend": 118406.2, "previous_spend": 105340.0, "weekly_run_rate": 27628.1,
              "errored_spend": 21733.0, "leaked_spend": 4918.0, "leaked_count": 31,
              "runs": 1284, "priced_runs": 1182},
    "series": {"buckets": ["2026-09-28", "2026-10-05"], "backends": {"aws": [1.0, 2.0], "gce": [0.5, 0.0]}},
    "releases": [{"id": "...", "name": "2026.1", "runs": 300, "priced_runs": 280, "spend": 40000.0,
                  "rows": [{"id": "...", "name": "longevity", "runs": 120, "priced_runs": 118,
                            "spend": 20000.0, "cost_per_run": 169.5}]}],
    "top_runs": [{"run_id": "...", "build_id": "...", "build_number": 12,
                  "plugin_name": "scylla-cluster-tests", "release": "2026.1", "group": "longevity",
                  "test": "longevity-100gb-4h", "status": "failed", "start_time": "...", "end_time": "...",
                  "backend": "aws", "region": "eu-west-1", "spend": 812.4, "coverage": "partial",
                  "spot_terminated": false, "started_by": "jenkins-user"}],
    "coverage": {"complete": 1002, "partial": 180, "none": 102, "estimate_only": {"count": 40, "spend": 9100.0}},
    "tiers": {"spot": {"spend": 24286.0, "items": 5100}, "on_demand": {"spend": 94120.0, "items": 6200},
              "untiered": {"spend": 0.0, "items": 0}},
    "spot_terminations": {"count": 14, "spot_runs": 420, "rate": 0.033, "spend": 1900.0,
                          "by_location": [{"backend": "aws", "region": "eu-west-1", "count": 9, "spend": 1200.0}]}
  },
  "status": "ok"
}
```

`top_runs` holds at most twenty runs by spend. `started_by` is the name the
run was submitted with, `null` for a source that records none and for a row
the rollup backfill has not rewritten yet. `series.buckets` and every
backend list have the same length. `span` is the first and the last run
start of the selected releases over their whole history, `null` when no
release is selected or none has a run yet; the page uses it to move the
window onto a release whose runs lie outside it. A run that reported no cost
item counts in `runs` and in `coverage.none` and adds nothing to a sum, even
when it carries an estimate; `coverage.estimate_only` counts those runs and
sums their estimates. A release or a group the run does not have is named
`Unassigned`.

```http
GET /api/v1/health/summary
```

Reads the health of the Argus dependencies from the health process. `status`
is `healthy`, `degraded`, `unhealthy` or `unknown`. It reads `unknown` when the
health process does not answer. `failing` lists the name, the severity and the
status of each check that is not healthy. A check that has not finished its
first run is left out of `failing` and out of `status`. `enabled` is `false`
when `HEALTH_ENABLED` is off.

```json
{
  "response": {
    "enabled": true,
    "status": "degraded",
    "failing": [
      {"name": "jira_api", "severity": "important", "status": "unhealthy"}
    ]
  },
  "status": "ok"
}
```

```http
GET /api/v1/issues/{key}/links
```

Lists the test runs linked to an issue, together with the issue itself. Argus
finds the tracker from the key, and `issue.subtype` names it; only Jira is
supported today. Links are sorted by run start time, newest first. The issue fields come from the
copy Argus keeps, which a periodic job syncs with Jira, so the state can lag
Jira by one sync. Ignore fields you do not use: new ones may appear.

| Parameter | Type | Description |
| --------- | ---- | ------------|
| key          | string     | Jira issue key, such as `SCT-1234`. Case does not matter. A value that is not an issue key returns `"status": "error"`            |

```sh
curl --request GET \
 --url https://argus.scylladb.com/api/v1/issues/SCT-1234/links \
 --header "Authorization: token YourTokenHere"
```

```json
{
  "response": {
    "issue": {
      "id": "6f0c2a8e-1d3b-4c7a-9e51-0b6f2d4c8a19",
      "user_id": "1d2e3f40-5a6b-4c7d-8e9f-0a1b2c3d4e5f",
      "key": "SCT-1234",
      "summary": "Nemesis fails to restart node",
      "state": "in progress",
      "project": "SCT",
      "priority": "P2",
      "permalink": "https://scylladb.atlassian.net/browse/SCT-1234",
      "labels": [{"id": 2915093381, "name": "triage", "color": "000", "description": ""}],
      "assignees": ["someone@scylladb.com"],
      "added_on": "2026-09-14T08:21:05.112Z",
      "subtype": "jira"
    },
    "links": [
      {
        "run_id": "a7b1c2d3-e4f5-4a6b-8c7d-9e0f1a2b3c4d",
        "test_id": "93c4d5e6-f7a8-4b9c-8d0e-1f2a3b4c5d6e",
        "test_name": "longevity-100gb-4h",
        "plugin_name": "scylla-cluster-tests",
        "status": "failed",
        "start_time": "2026-09-30T22:10:44.000Z",
        "build_id": "scylla-master/longevity/longevity-100gb-4h",
        "build_number": 412,
        "scylla_version": "2026.2.0~dev",
        "product_version": "2026.2.0~dev",
        "linked_on": "2026-10-01T07:02:13.540Z",
        "url": "https://argus.scylladb.com/test/scylla-master/longevity/longevity-100gb-4h/412"
      }
    ]
  },
  "status": "ok"
}
```

A key that Argus does not know is not an error:

```json
{
  "response": {
    "issue": null,
    "links": []
  },
  "status": "ok"
}
```

`linked_on` is `null` for links made before Argus recorded the time.

```http
POST /api/v1/client/replay/ingest
Content-Type: application/x-tar-zstd
```

Applies the requests that an Argus client recorded in replay logs
(`argus_replay_log_*.jsonl`). The body is an archive of those logs: `tar.zst`,
`tar.gz`, plain `tar` or `zip`. The server sorts the records, applies them
through the client API with the token of the caller, and returns a summary.
It skips the calls that send mail or start CI jobs.

| Parameter | Type | Default | Description |
| --------- | ---- | ------- | ----------- |
| dry_run | bool | `false` | Check the archive and the test entities. Apply nothing. |
| as_me | bool | `true` with a build path, else `false` | With a build path, make the caller the starter and the assignee of a new run. For any other run, make the caller the assignee, and write the change to the run events. That run keeps its recorded starter. |
| create_missing_tests | bool | `true` when a new run gets a build path, else `false` | Create the release, the group and the test that the build path names when they do not exist. When `false`, a `submit_run` for a missing test fails with a message that names the missing parts. In a replay into a build path, a run that Argus already holds gets neither step. |
| backfill_logs | bool | `true` | List the S3 prefix of each run and attach the log archives that the logs do not record. |
| local_runs | bool | `false` | Send an archive of one local run to `local-runs/<caller username>/<test>`. The CLI sends `true` unless the user gives `--keep-run`. |
| test_name | string | none | The `<test>` of `local-runs/<caller username>/<test>`. Each character that a build path does not accept becomes `-`. Needs `local_runs` and an archive of one local run, else the request fails. |

With `local_runs`, an archive of one local run, a `submit_run` with no build
URL, goes to `local-runs/<caller username>/<test>`. `<test>` is `test_name`
when the request sets it, else the first SCT config file of the run without
its directory and extension. Any other archive
keeps its recorded paths and run IDs. "A build path" in the table above means
this path.

The run keeps its recorded run ID. The server picks the build path and the
build number. Only a run that Argus does not hold yet gets them. It takes the
next number above the highest build number under the path. Its build URL is
its own Argus link, `<BASE_URL>/test/<path>/<n>/`. A replay into a build path
fails when `BASE_URL` is not configured, because report emails and GitHub
issues link to the build URL. A run that Argus already holds replays as
recorded, because `submit_run` keeps an existing run.

`runs` lists each run in the archive once, under its recorded run ID.
`build_id` and `build_number` name the build of a new run, and are `null`
for any other run. `failed` is `true` when the `submit_run` of the run failed,
so Argus may not hold the run. A dry run returns the build each run would get. An error
with the endpoint `stamp_run` is a run that the server could not give to its
new owner.

```json
{
  "response": {
    "total": 83,
    "processed": 83,
    "succeeded": 83,
    "failed": 0,
    "skipped_no_replay": 0,
    "backfilled_logs": 2,
    "errors": [],
    "runs": [
      {"type": "scylla-cluster-tests",
       "id": "91c226dc-a057-4ad4-a0b8-bf8bc73031b9",
       "build_id": "local-runs/jdoe/longevity-100gb-4h",
       "build_number": 1,
       "failed": false}
    ]
  },
  "status": "ok"
}
```

```http
GET /api/v1/planning/search
```

Searches releases, groups and tests by name. Each server worker answers from
an index it keeps in memory and rebuilds once it is 60 seconds old, so a new
release, group or test can take up to a minute to appear, and two requests may
see indexes of different ages.

| Parameter | Type | Description |
| --------- | ---- | ------------|
| query          | string     | The search query. The syntax follows this table. An empty query returns no hits            |
| releaseId          | uuid     | Optional. Returns only the groups and tests of this release            |
| limit          | integer     | Optional, at least 1. Returns one page of at most `limit` hits and leaves out the "Add all..." row            |
| offset          | integer     | Optional, default 0. The number of hits to skip before the page starts            |

The query is a list of words separated by spaces. Every word must match.

| Token | Matches |
| ----- | ------- |
| `longevity` | Names, pretty names and build ids that contain the text, in any case |
| `"cluster - tier1"` | The quoted text, spaces included |
| `release:2026.1`, `group:longevity` | Entities whose release or group name contains the value. Quote a value that holds spaces. Repeating a key matches any of its values |
| `type:test` | `release`, `group` or `test` |
| `status:fail`, `istatus:not` | Tests whose latest status, or latest investigation status, starts with the value, as the release stats show them: `status:fail` finds `failed`, `istatus:not` finds `not_investigated` |
| `assignee:alice` | Tests whose latest run is assigned to a user whose username or full name contains the value |
| `-azure`, `-release:2025.1` | Leaves out what the word or the facet matches |
| `https://jenkins.example.com/job/a/job/b/` | The test whose build id is `a/b` |
| A UUID | That release, group, test or run |
| `issue:SCT-1234` | The runs linked to that Jira issue, newest first, across releases: it ignores `releaseId` |
| `config:backend=aws` | Runs whose recorded config parameter has that value. `backend` stands for the one parameter whose name ends in `.backend`. Repeating a name matches any of its values; different names must all match. `config:backend` alone asks for the parameter to be set, and needs `issue:` beside it |

`status:`, `istatus:` and `assignee:` read the stats of one release: the one in
`releaseId`, or the one a `release:` value names exactly. Without one release
such a query matches nothing. With one, only tests match.

Hits come ranked: an exact name match first, then a name that starts with the
first word, then a word inside the name. Within each rank, releases come before
groups and groups before tests, and a release with a higher priority comes
first. `total` counts every match, so a client asks for the next page while
`offset + hits` is below it.

```sh
curl --request GET \
 --url 'https://argus.scylladb.com/api/v1/planning/search?query=longevity-50gb&limit=30' \
 --header "Authorization: token YourTokenHere"
```

```json
{
  "response": {
    "total": 14,
    "hits": [
      {
        "id": "3f1c9a52-7d4e-4b8a-9c21-5e6f7a8b9c0d",
        "type": "test",
        "name": "longevity-50gb-3days-test",
        "pretty_name": null,
        "build_system_id": "scylla-master/longevity/longevity-50gb-3days-test",
        "enabled": true,
        "test_metadata": {},
        "release_id": "5316e591-6a68-4814-b736-e294710d11e4",
        "group_id": "b197bc8c-71ce-4832-910f-f6daf47857b0",
        "release": {
          "id": "5316e591-6a68-4814-b736-e294710d11e4",
          "name": "scylla-master",
          "pretty_name": null,
          "enabled": true,
          "priority": 10,
          "dormant": false
        },
        "group": {
          "id": "b197bc8c-71ce-4832-910f-f6daf47857b0",
          "name": "longevity",
          "pretty_name": "Cluster - Longevity Tests",
          "enabled": true
        }
      }
    ]
  },
  "status": "ok"
}
```

A query holds at most 1000 characters, 24 words and facets, and 8 `config:`
values; a longer one answers with a validation error. A query with nothing to
match, such as only exclusions, returns no hits. `-<uuid>` leaves out that
release, group, test or run, and repeating `issue:` lists the runs of every key.

`issue:` and `config:` return runs instead of releases, groups and tests, and
the rest of the query narrows those runs: words and `release:`, `group:` match
the run's test, `status:`, `istatus:` and `assignee:` match the run itself,
and `type:run` keeps them. With `issue:`, `config:` narrows the issue's runs.
Without `issue:`, `config:` inside one release (`releaseId`, or a `release:`
value that names exactly one) looks at the last five runs of each test, as
the release stats keep them; without a release it reads at most 500 runs of
the value, newest first among those.

An `issue:` or `config:` query returns run hits named `<test name>#<build number>` with
their `status`, `start_time`, `build_number`, `test_id` and the `test`, `group`
and `release` objects. An unknown key, or text that is not a Jira key, returns
no hits.

A release hit has `null` for `release_id`, `group_id`, `release` and `group`.
A group hit has `null` for `group_id` and `group`. A run hit, from a UUID query,
carries the run fields with `test`, `group` and `release` objects.

```http
GET /api/v1/release/stats/summary
```

Returns the status counts of a release, of each of its groups and of each
test, without the run details that `/api/v1/release/stats/v2` returns. It reads
the same stored snapshot as the release dashboard.

| Parameter | Type | Description |
| --------- | ---- | ------------|
| release          | string     | Release name            |
| force          | boolean     | Optional, default false. Recomputes the stats and stores a new snapshot            |

```json
{
  "response": {
    "total": 20,
    "created": 0,
    "running": 1,
    "failed": 3,
    "test_error": 0,
    "error": 0,
    "passed": 12,
    "aborted": 0,
    "not_planned": 0,
    "not_run": 4,
    "to_investigate": 2,
    "groups": {
      "b197bc8c-71ce-4832-910f-f6daf47857b0": {
        "total": 5,
        "failed": 1,
        "passed": 4,
        "to_investigate": 1,
        "tests": {
          "3f1c9a52-7d4e-4b8a-9c21-5e6f7a8b9c0d": {
            "status": "failed",
            "investigation_status": "not_investigated",
            "start_time": "2026-10-01T10:00:00.000Z"
          }
        }
      }
    }
  },
  "status": "ok"
}
```

A group carries every status count, as the release does; the example shortens
them. `to_investigate` counts the failed, test error and error tests nobody has
investigated. `start_time` is `null` for a test that never ran. A dormant
release answers `{"dormant": true}` unless it has a stored snapshot.

```http
GET /api/v1/release/{release_id}/version_summary
```

Returns the release summary: the test and issue counts of each tested or
planned version of the release, grouped by family, with a rolled-up row per
family. [`release_summary.md`](release_summary.md) defines each number.

```json
{
  "response": {
    "release_id": "1a2c714b-8d73-4891-a901-c3013dfd794a",
    "release_name": "scylla-2025.1",
    "generated_at": "2026-11-05T10:00:00+00:00",
    "stale": false,
    "families": [
      {
        "family": "2025.1.0",
        "rollup": {
          "version": null,
          "counts": {"executed": 40, "passed": 36, "failed": 3, "aborted": 1, "in_progress": 0, "pending": 2,
                     "issues_new": 2, "issues_existing": 1, "issues_fixed": 1},
          "tests": [
            {"test_id": "3f1c9a52-7d4e-4b8a-9c21-5e6f7a8b9c0d", "group_id": "b197bc8c-71ce-4832-910f-f6daf47857b0",
             "test_name": "longevity-100gb-4h", "group_name": "Longevity", "status": "passed",
             "run_id": "9d0c…", "build_id": "scylla-2025.1/longevity/longevity-100gb-4h", "build_number": 12,
             "version": "2025.1.0"}
          ],
          "issues": [
            {"id": "51b2…", "type": "jira", "key": "SCYLLADB-123", "title": "Crash during upgrade",
             "url": "https://scylladb.atlassian.net/browse/SCYLLADB-123", "state": "open",
             "novelty": "new", "status": "fixed", "test_ids": ["3f1c…"], "run_ids": ["77aa…"],
             "issue": {"id": "51b2…", "subtype": "jira", "key": "SCYLLADB-123", "summary": "Crash during upgrade",
                       "permalink": "https://scylladb.atlassian.net/browse/SCYLLADB-123", "state": "open",
                       "links": [{"run_id": "77aa…", "test_id": "3f1c…", "added_on": "2026-10-30T08:12:00Z"}]}}
          ]
        },
        "versions": [
          {"version": "2025.1.0~rc0", "counts": {}, "tests": [], "issues": []},
          {"version": "2025.1.0", "counts": {}, "tests": [], "issues": []}
        ]
      }
    ]
  },
  "status": "ok"
}
```

Families come newest first. The versions of a family run from `~dev` through
the release candidates to the final build. A pending test has `"status":
"pending"` and no run. On a version row, `issues_fixed` is `0` and every issue
is `open`. `stale` is `true` when a refresh failed and the response holds the
last stored figures. `issue` holds the issue as `GET /api/v1/issues/get` returns it
with `aggregateByIssue`, limited to the links on runs of that row.

```http
GET /api/v1/views/widgets/release_summary
```

| Parameter | Type | Description |
| --------- | ---- | ------------|
| view_id          | string     | View id            |

Returns `{"releases": [...], "findings": [...]}`, one release object as above
for each release that holds a test of the view. Each object keeps only the
view's tests, and the issues linked to them, and counts them again.

Both summary routes carry `findings`: the finding memories of the release,
and for a view also the view's own, as `GET /api/v1/chat/.../memories` returns
them.

## SCT event search

```http
POST /api/v1/client/sct/events/search
```

Searches the messages of the SCT events of every run through the full-text
index, and returns the matching events grouped by run, the run with the best
match first.

| Field | Type | Description |
| ----- | ---- | ----------- |
| query | string | 1 to 20000 characters. Only its words are searched; punctuation separates words |
| phrase | boolean | `true` matches the words as one phrase, in order. Default `false`: any of the words, ranked by BM25 |
| limit | integer | 1 to 1000 events, default 200 |

```json
{
  "status": "ok",
  "response": {
    "runs": [
      {
        "run": {
          "run_id": "70e3e314-beb9-4ba7-8e07-ab7598f0ba47",
          "test_id": "2f8b6a1e-5f3c-4f0e-9a8d-1d3c5b7e9f01",
          "test_name": "longevity-raft-double-cluster-size",
          "status": "failed",
          "build_id": "scylla-master/raft/longevity-raft-double-cluster-size",
          "build_number": 41,
          "start_time": "2026-11-30T08:12:45Z",
          "scylla_version": "2026.4.0~dev-0.20261129.1a2b3c4d5e6f"
        },
        "events": [
          {
            "run_id": "70e3e314-beb9-4ba7-8e07-ab7598f0ba47",
            "severity": "ERROR",
            "ts": "2026-11-30T09:39:01.816Z",
            "event_id": "8719469b-b258-4601-bc72-a259c0d29ef9",
            "event_type": "CassandraStressLogEvent",
            "message": "2026-11-30 09:39:01.816: (CassandraStressLogEvent Severity.ERROR) ...",
            "duplicate_id": null,
            "match": {"words": 5, "of": 6}
          }
        ]
      }
    ]
  }
}
```

`match` counts the distinct words of the query that the event's message holds,
out of how many. The order of the events is their BM25 rank.

A query without a word returns a `DataValidationError`. While the index is
being built, the call returns the error "The event search index is still
being built".

## Monitored jobs API

[`monitored_jobs.md`](monitored_jobs.md) describes the list. Every route
needs an API token.

```http
GET /api/v1/jobs/monitored
```

Returns `{"items": [job, ...]}`: every monitored test that is enabled,
sorted by release, group and test name. A monitored group gives its tests as
they are when the list is read, without the excluded ones.

```http
GET /api/v1/jobs/queue?after=<cursor>&since=<epoch seconds>&limit=200
```

Returns `{"items": [run, ...], "cursor": "..."}`: the runs queued for
investigation after `after`, or since `since` when there is no cursor, or in
the last hour when there is neither. A run is queued when it is finalized
with the status `failed`, `test_error`, `error` or `aborted` and its test is monitored
and enabled. Items come oldest first, and the newest 30 seconds are left
for the next read. The queue keeps seven days, so an older `after` or
`since` reads from seven days ago. `limit` goes from 1 to 500. Pass the
returned `cursor` as `after` on the next read; fewer items than `limit`
means the reader caught up, and `cursor` is then the end of the settled
window, so the next read starts there.

```json
{"cursor": "<timeuuid>", "queued_at": "...", "run_id": "...", "run_type": "scylla-cluster-tests",
 "test_id": "...", "build_id": "scylla-master/longevity/longevity-100gb-4h-test",
 "build_url": "https://jenkins.scylladb.com/job/scylla-master/job/longevity/job/longevity-100gb-4h-test/412/",
 "build_number": 412, "status": "failed", "end_time": "..."}
```

```http
GET /api/v1/jobs/by-build/{build_id}
```

Returns the job of the test with that build id, monitored or not. An unknown
build id answers an error.

```http
POST /api/v1/jobs/summary
```

```json
{"build_ids": ["scylla-master/longevity/longevity-100gb-4h-test"], "runs": 5}
```

Takes at most 100 build ids. `runs`, from 1 to 20, defaults to 5. Returns
`{"jobs": [...], "missing": [...]}`. Each job carries `last_runs`, the
newest runs first, and `missing` lists the build ids that match no test.

A job:

```json
{
  "test_id": "8f2c...",
  "build_id": "scylla-master/longevity/longevity-100gb-4h-test",
  "name": "longevity-100gb-4h-test",
  "pretty_name": "Longevity 100GB 4h",
  "plugin_name": "scylla-cluster-tests",
  "enabled": true,
  "test_metadata": {},
  "group": {"id": "...", "name": "longevity", "pretty_name": "Longevity"},
  "release": {"id": "...", "name": "scylla-master"},
  "argus_url": "https://argus.scylladb.com/test/8f2c.../runs",
  "jenkins_url": "https://jenkins.scylladb.com/job/scylla-master/job/longevity/job/longevity-100gb-4h-test/",
  "monitored": true,
  "through_group": false,
  "excluded": false,
  "added_by": "...",
  "added_at": "2026-12-03T10:00:00Z",
  "last_runs": [
    {"run_id": "...", "build_number": 412, "status": "failed", "investigation_status": "not_investigated",
     "start_time": "...", "end_time": "...",
     "url": "https://argus.scylladb.com/test/scylla-master/longevity/longevity-100gb-4h-test/412"}
  ]
}
```

`last_runs` appears only in the summary. `jenkins_url` is the test's build
URL, or one built from `JENKINS_URL` and the build id when the test has
none. `through_group` is `true` when the test's group is monitored, and
`excluded` when the test is left out of it. `added_by` and `added_at` come
from the test's own entry, else from its group's, else are `null`.

```http
GET  /api/v1/jobs/monitor/{test_id}
POST /api/v1/jobs/monitor/{test_id}
```

Any logged-in user reads or switches one test. The POST body is
`{"monitored": true}` or `{"monitored": false}`. Both return
`{"monitored", "through_group", "excluded", "group": {"id", "name", "pretty_name"}}`.
Switching off a test of a monitored group excludes it.

Admins change the list under `/admin/api/v1/monitored`:
`GET ?query=&releaseId=&offset=&limit=` returns `{items, total}`,
`POST /add {test_ids, group_ids, plan_ids, view_ids, source}` returns
`{tests, groups, already, skipped_disabled}`, and
`POST /remove {test_ids, group_ids}` returns `{tests, groups}`. The list
holds the excluded tests too, with `excluded` set.

## Chat API

[`release_chat.md`](release_chat.md) describes the chat. Every route sits
under `/api/v1/chat/{entity_type}/{entity_id}`, where `entity_type` is
`release` or `view`, and needs a logged-in user.

| Method and path | Does |
|---|---|
| `GET ""` | The conversation: every message node, `head`, `busy`, the model, the active `assistant` identity, the context stats, the memory scopes |
| `DELETE ""` | Admins only: clears the conversation and keeps the memories; returns the empty conversation |
| `GET /meta` | `{configured, messages, last: {user_id, at}}` for the chat bar |
| `GET /events` | A `text/event-stream` of the chat, see below |
| `POST /messages {content, auto?}` | Asks a question; returns `{user_node, assistant_node}` at once. With `auto`, the answer's cards are confirmed as the asker |
| `POST /regenerate {auto?}` | Answers the last question again |
| `POST /compact` | Summarizes the conversation so far |
| `POST /undo` | Removes the last question and its answer; returns the conversation |
| `POST /head {node}` | Switches to another answer or branch, at its newest message; returns the conversation |
| `POST /fork {node}` | Moves to the end of an earlier answer, so the next question starts a new branch; returns the conversation |
| `POST /stop` | Stops the running answer |
| `POST /actions/{node}/confirm` | Confirms a proposal card; the card runs in the background |
| `POST /actions/{node}/dismiss` | Dismisses a proposal card |
| `POST /actions/{node}/refresh` | Reads the open Zeus tasks of a card from Zeus, at most every 15 s; returns the card |
| `POST /actions/{node}/params {tests: {test_id: overrides}, seed?, build_number?}` | Changes the overrides of a start card that waits for confirmation; returns the card |
| `GET /memories` | The memories in scope |
| `POST /memories {content, kind, scope?}` | Adds a memory; `kind` is `note` or `finding`; `scope` is a release id in a view chat |
| `PUT /memories/{id} {content?, kind?}` | Edits a memory |
| `DELETE /memories/{id}` | Deletes a memory |
| `GET /memories/history` | Every change, newest first |
| `POST /memories/history/{revision}/revert` | Restores a memory as it was before that change |

A question while another answer runs is an error that names the asker.

The event stream sends one JSON object per `data:` line. Its `type` is
`snapshot` (the whole conversation, first on every connect), `node` (a
message created or changed), `delta` (text appended to a message), `tool`,
`state` (`head`, `busy`, context stats), `memory` (the memories in scope),
`presence` (the users with the chat open), or `heartbeat`. A stream lasts at
most 25 seconds and asks the client to reconnect after 1 second.

The chat model is configured under `/admin/api/v1/chat`, for admins only:
`GET /connections`, `POST /connection {name, endpoint, token?}`,
`DELETE /connection/{name}`, `GET /connection/{name}/models`,
`POST /connection/{name}/test_tools {model}`,
`POST /default {connection, model, context_window, tools, vision}`,
`POST /connection/{name}/identity` (multipart: `assistant_name`, optional
`picture`, optional `remove_picture`), `DELETE /connection/{name}/identity`,
`POST /identity/active {connection}` (`null` uses none), `GET /mcp`,
`POST /mcp/server {name, url, transport, headers?, enabled}`,
`DELETE /mcp/server/{name}`, `POST /mcp/server/{name}/probe`,
`POST /mcp/server/{name}/tools {modes: {tool: off | direct | confirm}}`,
`GET /prompt`, `PUT /prompt {template}`, `DELETE /prompt` (back to the
default), `GET /skills`, `POST /skill {name, description, content, mode}`, and
`DELETE /skill/{name}`. No route returns a token or a header value. `GET /api/v1/chat/identity/{connection}/picture` serves an
identity's picture to any logged-in user.

## Release cleanup API

An admin marks a release as user editable from the admin panel. The switch
and the release editor both set the flag:

```http
POST /admin/api/v1/release/set_user_editable
```

```json
{"release_id": "8d25dcb2-1f9b-460a-bd80-0bf6ec59a2a5", "user_editable": true}
```

```json
{"status": "ok", "response": {"updated": true}}
```

Every read of a release carries the flag as `user_editable`. On a release
with the flag, any logged-in user removes a group, a test or a run. Without
it, each call answers the error envelope with the message
`Release <name> is not user editable` and removes nothing.

```http
DELETE /api/v1/group/{group_id}
```

Removes the group, every test of the group and every run of those tests.

```http
DELETE /api/v1/test/{test_id}
```

Removes the test and every run of the test, in every plugin.

```http
DELETE /api/v1/test/{test_id}/run/{run_id}
```

Removes one run of the test. The call answers the error envelope when the
run belongs to another test.

A removed run takes its comments, events, issue links, configuration,
pytest results with their user fields, generic result rows, the best
results it holds and the plugin's own rows with it. Its cost rows stay. A
removed test also takes its generic result metadata, best results and graph
views.

```json
{"status": "ok", "response": {"deleted": "a7b1c2d3-0000-4000-8000-000000000412"}}
```

## Email reporting API

```http
POST /api/v1/client/testrun/report/email
```

### Payload

|Key|Type|Description|
|---|----|-----------|
|recepients|array of string| List of email report recepients |
|title|string| Title of the email. Use `#auto` for automatically generated title |
|run_id|string| UUID of the run to report |
|attachments| Attachment[] | list of attachments to send |
|sections | mixed(string, Section)[] | list of mixed strings of section names or Section object |

#### Attachment

|Field|Type|Description|
|-----|----|-----------|
|filename|string| Filename of the attachment |
|data|string| Base64 encoded payload |

#### Section

|Field|Type|Description|
|-----|----|-----------|
|type|string| Section type [Required]|
|options| Options | Options object with supported option keys |

Supported sections are:

| Name|Description|
|-----|-----------|
| header| Topmost header of the email. Contains the link to the Argus run and a status icon |
| main| Info block similar to the Info tab on the Argus run page. Contains info about the run such as runtime, used scylla version and sct branch and others. |
| packages| Table with package name and version information |
| logs| List of links to the log files stored on S3 for this run |
| cloud| Contains active remaining resources running at the end the test. Table |
| nemesis| Table of nemeses in the run with their status and durations |
| generic_results| Generic Result API results, formatted as tables |
| events| Event block of most recent events sorted by timestamp |
| screenshots| Grafana screenshot gallery |
| custom_table| Custom table element. Can be used to display arbitrary tables. HTML in cells is **not** supported |
| custom_html| Arbitrary HTML |

If a section is unrecognized, it will be rendered as a special "Unsupported" section which will print all the options sent to that section.

If a section is passed but data for it in Argus is empty, the section won't be rendered. Some sections are always attempted to be rendered.

The `section` block can be provided as empty array to use the default template.

##### Section options

###### Events

|Option|Type|Description|
|------|----|-----------|
|amount_per_severity| number | Amount of events per severity to display (default 10)|
|severity_filter| string[] | Names of severities to include in the email (default [CRITICAL, ERROR]). Available severities: CRITICAL, ERROR, WARNING, NORMAL, DEBUG  (case-sensitive)|

###### Generic Results

|Option|Type|Description|
|------|----|-----------|
|table_filter| string[] | Array of regexes to filter tables by. Default: [] - all tables will be shown|
|section_name| string | Heading value for the results tables|

###### Nemesis

|Option|Type|Description|
|------|----|-----------|
|sort_order| tuple of key of NemesisRunInfo, direction | Default (start_time, desc). Direction can be: asc, desc. `NemesisRunInfo` can be viewed [here](https://github.com/scylladb/argus/blob/master/argus/backend/plugins/sct/udt.py#L78) |
|status_filter| string[] | Names of nemesis status to include in the email (default [failed, succeeded]). Available statuses: started, running, failed, skipped, succeeded, terminated (case-sensitive)|

###### Custom Table

|Option|Type|Description|
|------|----|-----------|
|table_name| string | Table title|
|headers| any[] | Table header columns (Required) |
|rows| any[][] | Array of table cell arrays. |

###### Custom HTML

|Option|Type|Description|
|------|----|-----------|
|section_name| string | Section Title |
|html| string | Section HTML Content |

Example:

```json
{
  "section_name": "Additional Info",
  "html": "<h1 title='lorem' style='background-color: red'>loremLorem, ipsum dolor.</h1><p>Lorem ipsum dolor sit amet consectetur adipisicing elit. Nisi maiores, eius nemo veritatis dolorem blanditiis nam magni dicta laborum iste!</p>"
}
```


### Example payload

```json
{
    "recepients": [
        "john.smith@scylladb.com"
    ],
    "run_id": "17351a94-3aba-41de-aba5-cda123dff0bb",
    "title": "#auto",
    "attachments": [
    ],
    "sections": [
        "header",
        "main",
        "packages",
        "screenshots",
        "cloud",
        {
            "type": "events",
            "options": {
                "amount_per_severity": 10,
                "severity_filter": [
                    "CRITICAL",
                    "ERROR"
                ]
            }
        },
        {
            "type": "nemesis",
            "options": {
                "sort_order": [
                    "start_time",
                    "desc"
                ],
                "status_filter": [
                    "failed",
                    "succeeded"
                ]
            }
        },
        "logs",
        {
            "type": "custom_table",
            "options": {
                "table_name": "My Table",
                "headers": ["hello", "one", "two"],
                "rows": [
                    [1,2,3],
                    ["four", "five", "six"]
                ]
            }
        }
    ]
}

```

### Response

```json
{
  "response": true,
  "status": "ok"
}
```
