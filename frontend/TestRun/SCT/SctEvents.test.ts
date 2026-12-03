import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, cleanup, fireEvent, waitFor } from "@testing-library/svelte";

vi.mock("../../Stores/AlertStore", () => ({ sendMessage: vi.fn() }));

import SctEvents from "./SctEvents.svelte";
import type { SCTEvent } from "./SctEvents.svelte";
import type { SCTTestRun } from "../TestRun.svelte";

const RUN_ID = "run-1";

function makeEvent(eventId: string, severity: string, ts: string, message: string, summary: string | null): SCTEvent {
    return {
        run_id: RUN_ID,
        severity,
        ts,
        event_id: eventId,
        duplicate_id: "",
        event_type: "DatabaseLogEvent",
        message,
        summary,
    };
}

const SUMMARIZED_ERROR = makeEvent("error-1", "ERROR", "2026-11-19T12:00:00Z", "error original text", "error summary text");
const EARLIER_WARNING = makeEvent("warning-1", "WARNING", "2026-11-19T11:00:00Z", "warning original text", null);

const EVENTS_BY_SEVERITY: Record<string, SCTEvent[]> = {
    ERROR: [SUMMARIZED_ERROR],
    WARNING: [EARLIER_WARNING],
};

function mockFetch(eventSummaries: boolean | null = true, eventsBySeverity: Record<string, SCTEvent[]> = EVENTS_BY_SEVERITY) {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
        const url = String(input);
        let response: unknown = [];
        if (url.startsWith("/api/v1/user/preferences")) {
            if (eventSummaries === null) return { json: async () => ({ status: "error", response: {} }) } as Response;
            response = { event_summaries: eventSummaries };
        } else if (url.includes("/count")) {
            response = 1;
        } else {
            const match = url.match(/\/events\/(\w+)\/get/);
            if (match) response = eventsBySeverity[match[1]] ?? [];
        }
        return { json: async () => ({ status: "ok", response }) } as Response;
    });
}

function card(eventId: string): HTMLElement | null {
    return document.querySelector(`.sct-event-${eventId}`);
}

function cardOrder(): string[] {
    return Array.from(document.querySelectorAll<HTMLElement>("[class*='sct-event-']"))
        .map((element) => Array.from(element.classList).find((name) => name.startsWith("sct-event-"))!.slice("sct-event-".length));
}

function cardBody(eventId: string): string {
    return card(eventId)?.querySelector("pre")?.textContent ?? "";
}

afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
});

function renderEvents() {
    render(SctEvents, {
        props: {
            testRun: { id: RUN_ID, test_id: "test-1", status: "passed", end_time: "" } as unknown as SCTTestRun,
            nemeses: [],
            issueAttach: vi.fn(),
        },
    });
}

describe("SctEvents", () => {
    it("shows the original event when the user turned summaries off", async () => {
        mockFetch(false);
        renderEvents();

        await waitFor(() => expect(cardBody("error-1")).toContain("error original text"));
        expect(card("error-1")!.querySelector(".ai-summary-badge")).toBeNull();
    });

    it("falls back to showing summaries when the preferences request fails", async () => {
        mockFetch(null);
        renderEvents();

        await waitFor(() => expect(cardBody("error-1")).toContain("error summary text"));
    });

    it("keeps a card's view on its event when an earlier event is inserted", async () => {
        mockFetch();
        renderEvents();

        await waitFor(() => expect(cardBody("error-1")).toContain("error summary text"));
        const showOriginal = Array.from(card("error-1")!.querySelectorAll("button"))
            .find((button) => button.textContent?.trim() === "Show original")!;
        await fireEvent.click(showOriginal);
        expect(cardBody("error-1")).toContain("error original text");

        await fireEvent.click(screen.getByRole("button", { name: /WARNING/ }));
        await waitFor(() => expect(card("warning-1")).not.toBeNull());

        expect(cardBody("error-1")).toContain("error original text");
        expect(cardBody("warning-1")).toContain("warning original text");
    });

    describe("filter", () => {
        const STALL = makeEvent("stall", "ERROR", "2026-11-19T12:00:00Z", "Reactor stalled for 512 ms on shard 3", null);
        const SEMAPHORE = makeEvent("semaphore", "ERROR", "2026-11-19T12:01:00Z", "reader concurrency semaphore timed out", null);
        const MENTION = makeEvent("mention", "CRITICAL", "2026-11-19T12:02:00Z", "slow compaction near a reactor that never stalled", null);

        async function renderFiltered() {
            mockFetch(false, { ERROR: [STALL, SEMAPHORE], CRITICAL: [MENTION] });
            renderEvents();
            await waitFor(() => expect(cardOrder()).toEqual(["stall", "semaphore", "mention"]));
            return screen.getByPlaceholderText("Filter events...");
        }

        it("lists the matching events best first", async () => {
            const input = await renderFiltered();

            await fireEvent.input(input, { target: { value: "reactor stalled" } });

            await waitFor(() => expect(cardOrder()).toEqual(["stall", "mention"]));
            expect(screen.getByText(/2 matches · sorted by relevance/)).toBeTruthy();
        });

        it("tolerates a typo", async () => {
            const input = await renderFiltered();

            await fireEvent.input(input, { target: { value: "semaphroe" } });

            await waitFor(() => expect(cardOrder()).toEqual(["semaphore"]));
        });

        it("keeps the timeline for a query without a word", async () => {
            const input = await renderFiltered();

            await fireEvent.input(input, { target: { value: ":: --" } });

            await waitFor(() => expect(input).toHaveProperty("value", ":: --"));
            expect(cardOrder()).toEqual(["stall", "semaphore", "mention"]);
            expect(screen.queryByText(/sorted by relevance/)).toBeNull();
        });

        it("restores the time order when the filter is cleared", async () => {
            const input = await renderFiltered();
            await fireEvent.input(input, { target: { value: "reactor stalled" } });
            await waitFor(() => expect(cardOrder()).toEqual(["stall", "mention"]));

            await fireEvent.input(input, { target: { value: "" } });

            await waitFor(() => expect(cardOrder()).toEqual(["stall", "semaphore", "mention"]));
            expect(screen.queryByText(/sorted by relevance/)).toBeNull();
        });
    });
});
