# ARGUS-71 — Sorting and searching the views page

## Problem

The `/views` page lists every view in three tabs: Automatic, User-Generated
and Favorite. Each tab always comes sorted by display name. A user can't put
the newest or most recently refreshed views first, and can't group the views
by their owner. With a long list of automatic views, one per release plan, a
view created this week sits wherever its name happens to fall.

The "Filter views..." box keeps a view only when the display name, name and
description, joined into one string, contain the typed text exactly,
ignoring case. A typo, a word out of order, or a word from a different field
hides the view. The box doesn't search the owner. It also doesn't search the
releases or groups the view covers, so "views for 2025.1" or "my views" are
not something a user can type. The matches stay in name order, so the
closest match may not be at the top.

## Who it affects

- Engineers and release owners who open `/views` to find the dashboard of a
  release plan or of a set of tests.
- View owners who look for the views they made.

## Evidence

Jira issue ARGUS-71, migrated from GitHub issue scylladb/argus#854:

```text
Summary: Add sorting options to views
Description: as in the title
```

The fixed sort, `frontend/Views/Views.svelte`:

```svelte
                {#each sortViews(filterViews(views, (v) => (v.description || "").toLowerCase().includes("automatic view")), "display_name") as view}
```

The filter, `frontend/Views/ViewRow.svelte`, `shouldHide`:

```ts
    const shouldHide = function(): boolean {
        const term = `${view.display_name}${view.name}${view.description}`;
        return filterString ? !term.toLowerCase().includes(filterString.toLowerCase()) : false;
    }
```

## What good looks like

- On `/views` a user picks the order of each tab: by name, by creation date,
  by last update or by owner, ascending or descending. The page remembers
  that choice across visits.
- Typing in the filter finds a view by its name, its description, its
  owner's name, or the name of a release or group it covers. It tolerates a
  typo or a different word order and puts the closest match first.

## Out of scope

- Changes to the view dashboard page and to the views manager in the admin
  panel.
- Matching a view by the names of the individual tests it lists.
- Server-side sorting, filtering or paging of the views list.
- Archiving views (ARGUS-39).
