# Monitored jobs

Zeus investigates the failed runs of the tests that Argus marks as
monitored. Admins keep the list in the Admin Panel, under
**Autoinvestigation** (`/admin/autoinvestigation`). Any user switches one
test from the header of its runs. Zeus reads the list through the API.

## Tests and groups

A test is monitored on its own, or through its group. A monitored group
covers every test it holds at the moment Zeus reads the list, so a test
added to the group later is monitored too. A single test of a monitored
group can be excluded. It stays out until someone includes it again or the
group stops being monitored.

## The list

The list shows the monitored and the excluded tests grouped by release and
group, 50 to a page. A monitored group carries a **Whole group** badge. Each
test shows its build id, its plugin, who added it and when, and links to its
Argus runs and its Jenkins job. A disabled test carries a **Disabled**
badge. Zeus does not receive it until it is enabled again. An excluded test
carries an **Excluded** badge and an **Include** button.

The filter matches the test name, the build id and the group name. The
release select narrows the list to one release.

## Adding tests

Four controls add tests:

- **Search** picks one test or one group. Picking a run adds its test.
- **Add from grid** opens the release grid of the release planner. The
  selected tests and groups are added. The grid shows only the groups that
  have run statistics. Search covers the rest.
- **Add from plan** adds every test of the chosen release plans, and the
  tests of their groups.
- **Add from view** adds the tests of the chosen views.

A picked group is monitored as a group. A plan adds its tests and its
groups. A view adds its groups, and its other tests one by one. A whole
release cannot be added: it would also bring in the releng jobs. Disabled
tests and groups are skipped. Each add reports how many tests and groups it
added, how many were already monitored and how many were skipped as
disabled.

## Removing tests

Select tests, or a group by the checkbox on its header, and press **Remove
selected**. A selected group stops being monitored, and its tests lose
their own entries and exclusions, on every page. A selected test of a group
that stays monitored is excluded. Deleting a test, a group or a release in
the release manager also removes it from the list. When a deleted group's
tests move to another group, their exclusions are cleared.

## From the runs of a test

The bell left of the settings button on the header of a test's runs shows
whether Zeus investigates the test, and its tooltip says whether that comes
from the group. Any user presses it to switch the test. For a test of a
monitored group, switching it off excludes it, and switching it on includes
it again.

## The API for Zeus

[`api_usage.md`](api_usage.md#monitored-jobs-api) lists the routes Zeus
calls: the list, the investigation queue, a lookup by build id, and a
summary of several jobs.

## The investigation queue

When a run is finalized with the status `failed`, `test_error`, `error` or `aborted`,
and its test is monitored and enabled, Argus adds the run to the
investigation queue. Zeus reads the queue every few seconds and starts the
investigation without waiting for the Jenkins build to end. A run stays in
the queue for seven days.
