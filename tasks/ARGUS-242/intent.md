# ARGUS-242 — Edit views from the Views page

## Problem

The Views page (`/views`) lists every view. Any user can create a view there,
but nobody can change one from that page. The only place that edits a view is
the Admin Panel, under Views. So a user who built a view cannot fix its tests,
widgets or description afterwards without help.

The editor form is also tied to the Admin Panel. The Views page shows it in
its "New View" modal with the admin view list switched off, and only for
creating a view. The form cannot open an existing view anywhere else.

## Who it affects

Users who create their own views on `/views` and want to change them later.
Admins who want to edit any view from the page where views are listed.

## Evidence

Jira: [ARGUS-242](https://scylladb.atlassian.net/browse/ARGUS-242).

> Add a button to the views page for views created by user (or to all of them
> if user is admin) that opens and allows editing said view.

The backend already lets only the owner or an admin change a view
(`argus/backend/service/views.py`, `UserViewService.update_view`):

```python
if view.user_id != user.id and not user.is_admin():
    raise UserViewException("Unable to modify other users' views")
```

`frontend/Views/Views.svelte` reuses the Admin Panel component only to create:

```svelte
<ViewsManager enableManager={false} createCallback={onViewCreate} />
```

## What good looks like

On `/views`, a user sees an Edit button on each view they created, and an
admin sees it on every view. The button opens the view in the editor with its
current name, description, items and widgets. Saving changes the view, and the
list shows the change. Users see no Edit button on other users' views.

The editor stands alone. The Admin Panel and the Views page both use it, for
creating and for editing.

## Out of scope

- A change to who may edit a view. The rule stays owner or admin.
- Editing from the view dashboard (`/view/<name>`).
- Deleting a view from the Views page.
- Archiving, sorting and searching views (ARGUS-39, ARGUS-71).
