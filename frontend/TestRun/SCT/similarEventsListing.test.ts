import { describe, it, expect } from "vitest";
import { DEFAULT_SORT, nextSort, rankEvents, sortSimilarEvents, type RankedSimilarEvent, type SortState } from "./similarEventsListing";
import type { SimilarEventExtended } from "./SctSimilarEvents.svelte";
import type { Issue } from "../../Common/IssueTypes";

const similar = (overrides: Partial<SimilarEventExtended> = {}): SimilarEventExtended => ({
    run_id: "00000000-0000-0000-0000-000000000000",
    severity: "ERROR",
    ts: "2026-11-02T09:21:25.933000+00:00",
    event_id: "",
    duplicate_id: "",
    event_type: "DatabaseEvent",
    message: "",
    build_id: "job#1",
    build_job: "job",
    build_number: 1,
    start_time: "2026-11-02T08:21:00+00:00",
    version: "5.2.1-0.20230101.abc",
    issues: [],
    ...overrides,
});

const ranked = (rank: number, overrides: Partial<SimilarEventExtended> = {}): RankedSimilarEvent => ({
    ...similar({ run_id: `run-${rank}`, ...overrides }),
    rank,
});

const ranks = (events: RankedSimilarEvent[], sort: SortState) => sortSimilarEvents(events, sort).map((event) => event.rank);

const issues = (count: number) => Array.from({ length: count }, (_, id) => ({ id: `issue-${id}` }) as unknown as Issue);

describe("rankEvents", () => {
    it("numbers the events from one in the order they came", () => {
        const events = rankEvents([similar({ run_id: "a" }), similar({ run_id: "b" }), similar({ run_id: "c" })]);
        expect(events.map((event) => [event.run_id, event.rank])).toEqual([["a", 1], ["b", 2], ["c", 3]]);
    });
});

describe("nextSort", () => {
    it("starts on the similarity rank", () => {
        expect(DEFAULT_SORT).toEqual({ key: "rank", direction: "asc" });
    });

    it("reverses the direction of the active column", () => {
        expect(nextSort({ key: "rank", direction: "asc" }, "rank")).toEqual({ key: "rank", direction: "desc" });
        expect(nextSort({ key: "start_time", direction: "desc" }, "start_time")).toEqual({ key: "start_time", direction: "asc" });
    });

    it("applies the first-click direction of a new column", () => {
        const current: SortState = { key: "rank", direction: "desc" };
        expect(nextSort(current, "build")).toEqual({ key: "build", direction: "asc" });
        expect(nextSort(current, "version")).toEqual({ key: "version", direction: "asc" });
        expect(nextSort(current, "start_time")).toEqual({ key: "start_time", direction: "desc" });
        expect(nextSort(current, "issues")).toEqual({ key: "issues", direction: "desc" });
    });
});

describe("sortSimilarEvents", () => {
    it("keeps the rank order by default and does not touch its input", () => {
        const events = [ranked(3), ranked(1), ranked(2)];
        expect(ranks(events, DEFAULT_SORT)).toEqual([1, 2, 3]);
        expect(events.map((event) => event.rank)).toEqual([3, 1, 2]);
    });

    it("orders builds by job with numeric collation, then by build number", () => {
        const events = [
            ranked(1, { build_job: "job-10", build_number: 1 }),
            ranked(2, { build_job: "job-2", build_number: 7 }),
            ranked(3, { build_job: "job-2", build_number: 3 }),
        ];
        expect(ranks(events, { key: "build", direction: "asc" })).toEqual([3, 2, 1]);
        expect(ranks(events, { key: "build", direction: "desc" })).toEqual([1, 2, 3]);
    });

    it("orders by start time", () => {
        const events = [
            ranked(1, { start_time: "2026-11-02T08:21:00+00:00" }),
            ranked(2, { start_time: "2026-11-12T16:00:00+00:00" }),
            ranked(3, { start_time: "2026-11-02T08:36:00+00:00" }),
        ];
        expect(ranks(events, { key: "start_time", direction: "desc" })).toEqual([2, 3, 1]);
        expect(ranks(events, { key: "start_time", direction: "asc" })).toEqual([1, 3, 2]);
    });

    it("orders versions numerically and keeps unknown and missing versions last both ways", () => {
        const events = [
            ranked(1, { version: "unknown" }),
            ranked(2, { version: "2024.1.0-0.20240101.abc" }),
            ranked(3, { version: undefined }),
            ranked(4, { version: "5.2.10-0.20230101.abc" }),
            ranked(5, { version: "5.2.9-0.20230101.abc" }),
        ];
        expect(ranks(events, { key: "version", direction: "asc" })).toEqual([5, 4, 2, 1, 3]);
        expect(ranks(events, { key: "version", direction: "desc" })).toEqual([2, 4, 5, 1, 3]);
    });

    it("orders builds of one release by their build date", () => {
        const events = [
            ranked(1, { version: "2026.1.0~dev-0.20261201.0a1b2c3" }),
            ranked(2, { version: "2026.1.0~dev-0.20261115.4d5e6f7" }),
            ranked(3, { version: "2026.1.0~dev-0.20261130.8a9b0c1" }),
        ];
        expect(ranks(events, { key: "version", direction: "asc" })).toEqual([2, 3, 1]);
        expect(ranks(events, { key: "version", direction: "desc" })).toEqual([1, 3, 2]);
    });

    it("orders by the number of linked issues", () => {
        const events = [ranked(1, { issues: issues(1) }), ranked(2, { issues: issues(3) }), ranked(3, { issues: undefined })];
        expect(ranks(events, { key: "issues", direction: "desc" })).toEqual([2, 1, 3]);
        expect(ranks(events, { key: "issues", direction: "asc" })).toEqual([3, 1, 2]);
    });

    it("breaks ties by rank in both directions", () => {
        const events = [ranked(4), ranked(2), ranked(3), ranked(1)];
        expect(ranks(events, { key: "build", direction: "asc" })).toEqual([1, 2, 3, 4]);
        expect(ranks(events, { key: "build", direction: "desc" })).toEqual([1, 2, 3, 4]);
    });
});
