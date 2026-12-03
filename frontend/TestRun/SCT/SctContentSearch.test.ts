import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, cleanup, fireEvent, waitFor, within } from "@testing-library/svelte";

vi.mock("../../Stores/AlertStore", () => ({ sendMessage: vi.fn() }));

import SctContentSearch from "./SctContentSearch.svelte";
import { sendMessage } from "../../Stores/AlertStore";
import type { SCTEvent } from "./SctEvents.svelte";

function makeEvent(runId: string, eventId: string, ts: string, message: string, words = 5): SCTEvent & { match: { words: number; of: number } } {
    return {
        match: { words, of: 5 },
        run_id: runId,
        severity: "ERROR",
        ts,
        event_id: eventId,
        duplicate_id: "",
        event_type: "DatabaseLogEvent",
        message,
    };
}

const EVENT = makeEvent("run-1", "event-1", "2026-11-30T09:39:01.816Z",
    "2026-11-30 09:39:01.816: (DatabaseLogEvent Severity.ERROR) event_id=8719469b-b258-4601-bc72-a259c0d29ef9 reader concurrency semaphore timed out");

const RESULT = {
    runs: [
        {
            run: {
                run_id: "run-2", test_id: "test-2", test_name: "longevity-50gb", status: "failed",
                build_id: "scylla-master/longevity/longevity-50gb", build_number: 41,
                start_time: "2026-11-29T08:00:00Z", scylla_version: "2026.4.0~dev",
            },
            events: [
                makeEvent("run-2", "event-a", "2026-11-29T09:00:00Z", "reader concurrency semaphore timed out on node-1"),
                makeEvent("run-2", "event-b", "2026-11-29T09:01:00Z", "reader concurrency semaphore timed out on node-2"),
                makeEvent("run-2", "event-c", "2026-11-29T09:02:00Z", "reader concurrency semaphore timed out on node-3", 3),
            ],
        },
        {
            run: {
                run_id: "run-1", test_id: "test-1", test_name: "longevity-10gb", status: "passed",
                build_id: "scylla-master/longevity/longevity-10gb", build_number: 7,
                start_time: "2026-11-30T08:00:00Z", scylla_version: null,
            },
            events: [EVENT],
        },
    ],
};

function mockSearch() {
    return vi.spyOn(globalThis, "fetch").mockImplementation(
        async () => ({ json: async () => ({ status: "ok", response: RESULT }) }) as Response,
    );
}

function postedBodies(fetchMock: ReturnType<typeof mockSearch>) {
    return fetchMock.mock.calls.map(([url, init]) => ({ url, body: JSON.parse(String(init?.body)) }));
}

afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
});

describe("SctContentSearch", () => {
    it("offers to search the event, or the selection when there is one", () => {
        const { rerender } = render(SctContentSearch, { props: { event: EVENT, selectedText: "" } });
        expect(screen.getByRole("button", { name: /Search by content/ })).toBeTruthy();

        rerender({ event: EVENT, selectedText: "semaphore timed out" });

        expect(screen.getByRole("button", { name: /Search selection/ })).toBeTruthy();
    });

    it("searches the selected text as a phrase", async () => {
        const fetchMock = mockSearch();
        render(SctContentSearch, { props: { event: EVENT, selectedText: "semaphore timed out" } });

        await fireEvent.click(screen.getByRole("button", { name: /Search selection/ }));

        await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
        expect(postedBodies(fetchMock)).toEqual([{
            url: "/api/v1/client/sct/events/search",
            body: { query: "semaphore timed out", phrase: true, limit: 200 },
        }]);
        expect((screen.getByRole("textbox", { name: "Query" }) as HTMLTextAreaElement).value).toBe("semaphore timed out");
        expect((screen.getByRole("checkbox", { name: "Exact phrase" }) as HTMLInputElement).checked).toBe(true);
    });

    it("searches the event text without its volatile parts", async () => {
        const fetchMock = mockSearch();
        render(SctContentSearch, { props: { event: EVENT, selectedText: "" } });

        await fireEvent.click(screen.getByRole("button", { name: /Search by content/ }));

        await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
        const [{ body }] = postedBodies(fetchMock);
        expect(body.phrase).toBe(false);
        expect(body.query).toContain("reader concurrency semaphore timed out");
        expect(body.query).not.toContain("8719469b");
    });

    it("groups the results by run under a status line", async () => {
        mockSearch();
        render(SctContentSearch, { props: { event: EVENT, selectedText: "" } });

        await fireEvent.click(screen.getByRole("button", { name: /Search by content/ }));

        const [other, own] = await screen.findAllByRole("region");
        expect(within(other).getByText("longevity-50gb")).toBeTruthy();
        expect(within(other).getByText("Failed")).toBeTruthy();
        expect(within(other).getByText("#41")).toBeTruthy();
        expect(within(other).getByText("5 of 5 words · 100%")).toBeTruthy();
        expect(within(other).getByRole("link", { name: /Open run/ }).getAttribute("href"))
            .toBe("/test/scylla-master/longevity/longevity-50gb/41");
        expect(within(other).getByText(/on node-1/)).toBeTruthy();
        expect(within(other).queryByText(/on node-2/)).toBeNull();
        expect(within(own).getByText("this run")).toBeTruthy();

        await fireEvent.click(within(other).getByRole("button", { name: "2 more in this run" }));

        expect(within(other).getByText(/on node-2/)).toBeTruthy();
        expect(within(other).getByText(/on node-3/)).toBeTruthy();
        expect(within(other).getByText("3 of 5 words · 60%")).toBeTruthy();
    });

    it("searches again on Enter but not on Shift+Enter", async () => {
        const fetchMock = mockSearch();
        render(SctContentSearch, { props: { event: EVENT, selectedText: "" } });
        await fireEvent.click(screen.getByRole("button", { name: /Search by content/ }));
        await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
        const textarea = screen.getByRole("textbox", { name: "Query" });

        await fireEvent.input(textarea, { target: { value: "bad_alloc" } });
        await fireEvent.keyDown(textarea, { key: "Enter", shiftKey: true });
        await fireEvent.keyDown(textarea, { key: "Enter" });

        await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
        expect(postedBodies(fetchMock)[1].body).toEqual({ query: "bad_alloc", phrase: false, limit: 200 });
    });

    it("cuts a long selection to the length the API accepts", async () => {
        const fetchMock = mockSearch();
        render(SctContentSearch, { props: { event: EVENT, selectedText: "semaphore ".repeat(3000) } });

        await fireEvent.click(screen.getByRole("button", { name: /Search selection/ }));

        await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
        expect(postedBodies(fetchMock)[0].body.query.length).toBe(20000);
    });

    it("drops the error of a search that a newer one replaced", async () => {
        let failFirst: (value: Response) => void = () => {};
        const fetchMock = vi.spyOn(globalThis, "fetch")
            .mockImplementationOnce(() => new Promise<Response>((resolve) => (failFirst = resolve)))
            .mockImplementation(async () => ({ json: async () => ({ status: "ok", response: RESULT }) }) as Response);
        render(SctContentSearch, { props: { event: EVENT, selectedText: "" } });
        await fireEvent.click(screen.getByRole("button", { name: /Search by content/ }));
        await fireEvent.keyDown(screen.getByRole("textbox", { name: "Query" }), { key: "Enter" });
        await screen.findAllByRole("region");

        failFirst({ json: async () => ({ status: "error", response: { message: "The event search index is still being built" } }) } as Response);
        await new Promise((resolve) => setTimeout(resolve, 20));

        expect(fetchMock).toHaveBeenCalledTimes(2);
        expect(sendMessage).not.toHaveBeenCalled();
        expect(screen.getAllByRole("region")).toHaveLength(2);
    });
});
