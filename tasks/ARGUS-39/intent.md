# ARGUS-39 — Archive views

## Problem

The `/views` page lists every view ever created. Many of them are legacy
views for releases that a release view has since replaced, so the list is
long and the views people use daily are hard to find. The only way to take a
view off the list is to delete it. Deleting it is not acceptable, because the
view must stay available for later reference.

## Who it affects

QA engineers and release owners who open `/views` and pick views for a
release plan.

## Evidence

Jira: [ARGUS-39](https://scylladb.atlassian.net/browse/ARGUS-39), migrated
from GitHub issue <https://github.com/scylladb/argus/issues/635>:

> Currently, we keep way too many legacy views (we have 4 views for 2024.2),
> which are now replaced by release view. I would be great if we could
> archive them because we do not need to see them everyday, but at the same
> time, we cannot delete them.

## What good looks like

A user can mark a view as archived. An archived view leaves the everyday view
lists. It is still listed in a separate place on `/views`, and its dashboard
still opens. The user can restore it to the everyday lists.

## Out of scope

- Deleting views, or deleting a view's data.
- Archiving views automatically, for example when a release goes dormant.
- Archiving releases, tests or groups.
