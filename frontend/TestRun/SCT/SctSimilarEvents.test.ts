import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, cleanup, fireEvent, waitFor } from "@testing-library/svelte";
import SctSimilarEvents from "./SctSimilarEvents.svelte";
import type { SCTEvent } from "./SctEvents.svelte";

const event = {
    run_id: "current-run",
    severity: "ERROR",
    ts: "2026-11-02T09:21:25.933000+00:00",
    event_id: "",
    duplicate_id: "",
    event_type: "DatabaseEvent",
    message: "Reactor stalled",
} as SCTEvent;

const runInfo = (runId: string) => ({
    build_id: `longevity-test#${runId}`,
    build_job: "longevity-test",
    build_number: Number(runId.split("-")[1]),
    start_time: "2026-11-02T08:00:00+00:00",
    version: "5.2.1-0.20230101.abc",
    issues: [],
});

const mockBackend = (similarCount: number, answered: (runIds: string[], limit: number) => string[]) => {
    const runsInfoRequests: { run_ids: string[]; limit?: number }[] = [];
    vi.stubGlobal(
        "fetch",
        vi.fn(async (url: string, init: RequestInit) => {
            if (url.endsWith("/event/similar")) {
                const similars = Array.from({ length: similarCount }, (_, index) => ({
                    run_id: `run-${index + 1}`,
                    severity: "ERROR",
                    ts: event.ts,
                }));
                return new Response(JSON.stringify({ status: "ok", response: similars }));
            }
            const request = JSON.parse(String(init.body));
            runsInfoRequests.push(request);
            const runIds: string[] = answered(request.run_ids, request.limit ?? 20);
            return new Response(
                JSON.stringify({ status: "ok", response: Object.fromEntries(runIds.map((runId) => [runId, runInfo(runId)])) })
            );
        })
    );
    return runsInfoRequests;
};

const rows = () => document.querySelectorAll(".similar-row");

const openModal = async () => {
    render(SctSimilarEvents, { props: { event, runId: "current-run" } });
    await fireEvent.click(screen.getByRole("button", { name: /find similar events/i }));
};

afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
});

describe("SctSimilarEvents", () => {
    it("loads the run info 20 runs at a time", async () => {
        const requests = mockBackend(25, (runIds, limit) => runIds.slice(0, limit));
        await openModal();

        await waitFor(() => expect(rows()).toHaveLength(20));
        expect(screen.getByText("Showing 20 of 25 similar runs")).toBeTruthy();

        await fireEvent.click(screen.getByRole("button", { name: /load more/i }));

        await waitFor(() => expect(rows()).toHaveLength(25));
        expect(requests[1].run_ids).toEqual(["run-21", "run-22", "run-23", "run-24", "run-25"]);
        expect(screen.queryByRole("button", { name: /load more/i })).toBeNull();
    });

    it("stops offering more runs when a page answers none", async () => {
        const requests = mockBackend(25, (runIds, limit) => (runIds.includes("run-1") ? runIds.slice(0, limit) : []));
        await openModal();

        await waitFor(() => expect(rows()).toHaveLength(20));
        await fireEvent.click(screen.getByRole("button", { name: /load more/i }));

        await waitFor(() => expect(requests).toHaveLength(2));
        await waitFor(() => expect(screen.queryByRole("button", { name: /load more/i })).toBeNull());
        expect(rows()).toHaveLength(20);
    });
});
