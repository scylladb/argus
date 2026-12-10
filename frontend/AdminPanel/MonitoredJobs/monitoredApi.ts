import { fetchJson } from "../../Common/ApiUtils";
import { postJson } from "../../Chat/chatApi";
import type { SearchHit } from "../../WorkArea/Sidebar/sidebarState.svelte";

export const API = "/admin/api/v1/monitored";
export const PAGE_SIZE = 50;

export interface JobItem {
    test_id: string;
    build_id: string;
    name: string;
    pretty_name: string | null;
    plugin_name: string | null;
    enabled: boolean;
    test_metadata: Record<string, string>;
    group: { id: string; name: string; pretty_name: string | null };
    release: { id: string; name: string };
    argus_url: string;
    jenkins_url: string | null;
    monitored: boolean;
    through_group: boolean;
    excluded: boolean;
    added_by: string | null;
    added_at: string | null;
}

export interface JobGroup {
    id: string;
    name: string;
    release: string;
    whole: boolean;
    items: JobItem[];
}

export interface AddBody {
    test_ids?: string[];
    group_ids?: string[];
    plan_ids?: string[];
    view_ids?: string[];
    source: string;
}

export interface AddResult {
    tests: number;
    groups: number;
    already: number;
    skipped_disabled: number;
}

export interface RemoveBody {
    test_ids: string[];
    group_ids: string[];
}

export interface Release {
    id: string;
    name: string;
    pretty_name?: string | null;
}

interface ListParams {
    query: string;
    releaseId: string;
    offset: number;
    limit: number;
}

export const listMonitored = ({ query, releaseId, offset, limit }: ListParams) => {
    const params = new URLSearchParams({ query, offset: String(offset), limit: String(limit) });
    if (releaseId) params.set("releaseId", releaseId);
    return fetchJson<{ items: JobItem[]; total: number }>(`${API}?${params}`);
};

export const addMonitored = (body: AddBody) => postJson<AddResult>(`${API}/add`, body);

export const removeMonitored = (body: RemoveBody) => postJson<{ tests: number; groups: number }>(`${API}/remove`, body);

export const describeAdd = ({ tests, groups, already, skipped_disabled }: AddResult): string =>
    `Added ${tests} tests and ${groups} groups, already monitored ${already}, skipped disabled ${skipped_disabled}.`;

export const groupItems = (items: JobItem[]): JobGroup[] => {
    const groups = new Map<string, JobGroup>();
    for (const item of items) {
        const group = groups.get(item.group.id) ?? {
            id: item.group.id,
            name: item.group.pretty_name || item.group.name,
            release: item.release.name,
            whole: item.through_group,
            items: [],
        };
        group.items.push(item);
        groups.set(item.group.id, group);
    }
    return [...groups.values()];
};

export const hitToBody = (hit: SearchHit): AddBody | null => {
    if (hit.type === "test") return { test_ids: [hit.id], source: "search" };
    if (hit.type === "group") return { group_ids: [hit.id], source: "search" };
    if (hit.type === "run" && hit.test_id) return { test_ids: [hit.test_id], source: "search" };
    return null;
};

export const gridToBody = ({ tests, groups }: { tests: { id: string }[]; groups: { id: string }[] }): AddBody => ({
    test_ids: tests.map((test) => test.id),
    group_ids: groups.map((group) => group.id),
    source: "grid",
});
