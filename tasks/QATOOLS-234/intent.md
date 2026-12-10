# QATOOLS-234 — Monitored jobs for Zeus autoinvestigation

## Problem

Zeus auto-investigates the Jenkins jobs listed in `config/monitored_jobs.json`
of the Zeus repository. To enable or disable autoinvestigation for a job,
someone edits that file and redeploys Zeus. Argus already knows every test
and group with its Jenkins job, but holds no list of the jobs Zeus monitors,
and Zeus has no way to read one from Argus.

Adding many jobs at once is manual work. A release plan or a view already
names the tests a team cares about, but its tests are copied into the file
one Jenkins URL at a time.

Zeus finds a failed run by polling Jenkins, and it sees the failure only
when the Jenkins build ends. Argus learns the result earlier: SCT uploads
the cluster logs and sets the final status before it destroys the
resources, and the Jenkins post stages run after that. Polling Jenkins in
detail has also overloaded the Jenkins controller before.

## Who it affects

Zeus users and the QA engineers who decide which jobs Zeus investigates.
Argus admins, who will manage the list. The Zeus Jenkins monitor, which reads
the list.

## Evidence

Jira: [QATOOLS-234](https://scylladb.atlassian.net/browse/QATOOLS-234).
From the issue body:

> As a Zeus user, when I need to enable or disable autoinvestigation, I want
> to do it from Argus so that I do not have to change
> config/monitored_jobs.json directly.
> As a Zeus user, when I enable autoinvestigation for a group, I want it to
> act as a shortcut to enabling it at the test level so that the
> configuration stays consistent.

> Release level must be skipped for now.
> Release level must not be used because it would also trigger monitoring of
> releng jobs, which should not happen.

From the review of scylladb/argus#1237:

> Argus collects run id's for investigation and Zeus pulls them.
> Messing with jenkins list in that detail once killed jenkins. Also we could
> poll Argus each second and not wait for jenkins to finish all the steps
> (e.g. after we have logs, we can start investigation) - this is a time gap
> we wanted to fix also with this effort.

The Zeus loader, `src/config.py`:

```python
JENKINS_MONITORED_JOBS_FILE: Path = _get_env_path(
    "JENKINS_MONITORED_JOBS_FILE", "./config/monitored_jobs.json"
)
```

The head of the Zeus file:

```json
[
  "https://jenkins.scylladb.com/job/scylla-master/job/tier1/",
  "https://jenkins.scylladb.com/job/scylla-master/job/rolling-upgrade/",
```

Argus resolves a build to a run only with a build number,
`argus/backend/controller/api.py`:

```python
@router.get("/test/{build_id:path}/{build_number:int}", name="api.get_run_by_build")
```

## What good looks like

- An admin enables or disables autoinvestigation for a test or a group from
  the Admin Panel. Enabling a group enables each of its tests, including a
  test added to the group later. A single test of a monitored group can be
  left out.
- Any user turns autoinvestigation on or off for one test from the header
  of its runs.
- An admin adds every test of a release plan or of a view in one step, picks
  tests and groups from the release grid, or picks them from search.
- The list is paginated and shows each test with its group, release, Argus
  link and Jenkins link. An admin can select tests or whole groups and
  remove them.
- Zeus fetches the list from Argus with an API token. Each item carries the
  Argus URL, the Jenkins URL and the job metadata.
- Zeus can look up a job by its build id without a build number, and can get
  a summary of several jobs in one request.
- Zeus learns of a failed run of a monitored test from Argus, as soon as
  Argus has its final status, without waiting for the Jenkins build to end
  and without polling Jenkins for it.
- No control enables a whole release.

## Out of scope

- The Zeus change that reads the queue and the list instead of the file.
- A release-level switch.
