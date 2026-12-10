import type { View } from "./Views.svelte";

export interface ViewItem {
    id: string;
    type: "test" | "group" | "release";
    name: string;
    pretty_name?: string | null;
    display_name?: string | null;
    group?: string | null;
    release?: string | null;
}

export type ResolvedView = View & { items: ViewItem[] };

export const canEditView = function (view: Pick<View, "user_id">, user: { id?: string; roles?: string[] }): boolean {
    if (user.id && view.user_id === user.id) return true;
    return (user.roles ?? []).includes("ROLE_ADMIN");
};

export const fetchViewForEdit = async function (viewId: string): Promise<ResolvedView> {
    const response = await fetch(`/api/v1/views/${viewId}/resolve`);
    const json = await response.json();
    if (json.status != "ok") {
        throw json;
    }
    return json.response;
};
