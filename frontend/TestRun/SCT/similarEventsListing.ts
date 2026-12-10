import { compareVersions } from "../../Common/versionSort";
import type { SimilarEventExtended } from "./SctSimilarEvents.svelte";

export type SortKey = "rank" | "build" | "start_time" | "version" | "issues";
export type SortDirection = "asc" | "desc";

export interface SortState {
    key: SortKey;
    direction: SortDirection;
}

export type RankedSimilarEvent = SimilarEventExtended & { rank: number };

const DEFAULT_DIRECTION: Record<SortKey, SortDirection> = {
    rank: "asc",
    build: "asc",
    start_time: "desc",
    version: "asc",
    issues: "desc",
};

export const DEFAULT_SORT: SortState = { key: "rank", direction: "asc" };

export const nextSort = (current: SortState, key: SortKey): SortState =>
    current.key === key
        ? { key, direction: current.direction === "asc" ? "desc" : "asc" }
        : { key, direction: DEFAULT_DIRECTION[key] };

export const rankEvents = (events: SimilarEventExtended[]): RankedSimilarEvent[] =>
    events.map((event, index) => ({ ...event, rank: index + 1 }));

const compareText = (left: string, right: string): number => left.localeCompare(right, undefined, { numeric: true });

const hasVersion = (event: RankedSimilarEvent): boolean => Boolean(event.version) && event.version !== "unknown";

const compareBy = (key: SortKey, left: RankedSimilarEvent, right: RankedSimilarEvent): number => {
    switch (key) {
    case "rank":
        return left.rank - right.rank;
    case "build":
        return (
            compareText(left.build_job ?? "", right.build_job ?? "") ||
            (left.build_number ?? -1) - (right.build_number ?? -1)
        );
    case "start_time":
        return compareText(left.start_time ?? "", right.start_time ?? "");
    case "version":
        return compareVersions(left.version, right.version) || compareText(left.version ?? "", right.version ?? "");
    case "issues":
        return (left.issues?.length ?? 0) - (right.issues?.length ?? 0);
    }
};

export const sortSimilarEvents = (events: RankedSimilarEvent[], sort: SortState): RankedSimilarEvent[] => {
    const sign = sort.direction === "asc" ? 1 : -1;
    return [...events].sort((left, right) => {
        if (sort.key === "version" && !(hasVersion(left) && hasVersion(right))) {
            return Number(hasVersion(right)) - Number(hasVersion(left)) || left.rank - right.rank;
        }
        return sign * compareBy(sort.key, left, right) || left.rank - right.rank;
    });
};
