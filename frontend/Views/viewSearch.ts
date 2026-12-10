import { getUser } from "../Common/UserUtils";
import type { View } from "./Views.svelte";

export interface EntityName {
    name: string;
    pretty_name: string | null;
}

export interface GroupName extends EntityName {
    release_id: string;
}

export interface ViewEntityNames {
    releases: Record<string, EntityName>;
    groups: Record<string, GroupName>;
}

export interface ViewUser {
    username: string;
    full_name: string;
}

export type UserCollection = Record<string, ViewUser>;

export type ViewSortKey = "name" | "created" | "last_updated" | "owner";

export interface ViewSort {
    key: ViewSortKey;
    descending: boolean;
}

export const DEFAULT_VIEW_SORT: ViewSort = { key: "name", descending: false };

const entityText = (entity: EntityName | undefined) => (entity ? `${entity.name} ${entity.pretty_name ?? ""}` : "");

export const viewSearchText = function (view: View, users: UserCollection, names: ViewEntityNames): string {
    const owner = getUser(view.user_id, users);
    const groups = (view.group_ids ?? []).map((id) => names.groups[id]);
    return [
        view.display_name,
        view.name,
        view.description,
        owner.username,
        owner.full_name,
        ...(view.release_ids ?? []).map((id) => entityText(names.releases[id])),
        ...groups.map((group) => entityText(group)),
        ...groups.map((group) => entityText(group && names.releases[group.release_id])),
    ]
        .filter(Boolean)
        .join(" ");
};

const viewName = (view: View) => view.display_name || view.name;

const ownerName = (view: View, users: UserCollection) => {
    const owner = getUser(view.user_id, users);
    return owner.full_name || owner.username;
};

const timestamp = (value: string | null | undefined) => (value ? Date.parse(value) || 0 : 0);

const compareBy = function (key: ViewSortKey, users: UserCollection): (a: View, b: View) => number {
    switch (key) {
        case "name":
            return (a, b) => viewName(a).localeCompare(viewName(b));
        case "created":
        case "last_updated":
            return (a, b) => timestamp(a[key]) - timestamp(b[key]);
        case "owner":
            return (a, b) => ownerName(a, users).localeCompare(ownerName(b, users));
    }
};

export const sortViews = function (views: View[], sort: ViewSort, users: UserCollection): View[] {
    const compare = compareBy(sort.key, users);
    const direction = sort.descending ? -1 : 1;
    return [...views].sort((a, b) => direction * compare(a, b) || viewName(a).localeCompare(viewName(b)));
};
