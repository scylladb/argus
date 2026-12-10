import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, cleanup, fireEvent, within } from "@testing-library/svelte";
import SimilarEventsList from "./SimilarEventsList.svelte";
import { rankEvents } from "./similarEventsListing";
import { runUrl } from "../../Common/RunUtils";
import type { SimilarEventExtended } from "./SctSimilarEvents.svelte";
import type { Issue } from "../../Common/IssueTypes";

const issue = (number: string): Issue =>
    ({
        subtype: "github",
        number,
        state: "open",
        title: `Issue ${number}`,
        url: `https://github.com/scylladb/scylla/issues/${number}`,
        owner: "scylladb",
        repo: "scylla",
    }) as unknown as Issue;

const DAYS = [5, 12, 1, 9, 3, 11, 7, 2, 10, 4, 8, 6];

const events = () =>
    rankEvents(
        DAYS.map(
            (day, index): SimilarEventExtended => ({
                run_id: `run-${index + 1}`,
                severity: "ERROR",
                ts: "2026-11-02T09:21:25.933000+00:00",
                event_id: "",
                duplicate_id: "",
                event_type: "DatabaseEvent",
                message: "",
                build_id: `longevity-test#${index + 1}`,
                build_job: "longevity-test",
                build_number: index + 1,
                start_time: `2026-11-${String(day).padStart(2, "0")}T08:00:00+00:00`,
                version: "5.2.1-0.20230101.abc",
                issues: index === 0 ? [issue("123"), issue("456")] : [],
            })
        )
    );

const rows = () => screen.getAllByRole("row").filter((row) => row.classList.contains("similar-row"));

const rowRanks = () => rows().map((row) => within(row).getAllByRole("cell")[0].textContent?.trim());

const header = (name: RegExp) => screen.getByRole("columnheader", { name });

afterEach(() => cleanup());

describe("SimilarEventsList", () => {
    it("lists the runs in similarity rank order", () => {
        render(SimilarEventsList, { props: { events: events() } });
        expect(rowRanks()).toEqual(["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12"]);
        expect(header(/similarity rank/i).getAttribute("aria-sort")).toBe("ascending");
    });

    it("sorts by start time newest first, reverses on a second click, and returns to the rank", async () => {
        render(SimilarEventsList, { props: { events: events() } });
        const started = screen.getByRole("button", { name: /started/i });

        await fireEvent.click(started);
        expect(rowRanks().slice(0, 3)).toEqual(["2", "6", "9"]);
        expect(header(/started/i).getAttribute("aria-sort")).toBe("descending");
        expect(header(/similarity rank/i).getAttribute("aria-sort")).toBe("none");
        expect(header(/build/i).getAttribute("aria-sort")).toBe("none");

        await fireEvent.click(started);
        expect(rowRanks().slice(0, 3)).toEqual(["3", "8", "5"]);
        expect(header(/started/i).getAttribute("aria-sort")).toBe("ascending");

        await fireEvent.click(screen.getByRole("button", { name: /similarity rank/i }));
        expect(rowRanks()).toEqual(["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12"]);
    });

    it("links each build to its run page", () => {
        render(SimilarEventsList, { props: { events: events() } });
        const link = within(rows()[1]).getByRole("link", { name: "longevity-test#2" });
        expect(link.getAttribute("href")).toBe(runUrl("longevity-test", 2));
        expect(link.getAttribute("title")).toContain("run-2");
    });

    it("attaches an issue of a similar run to the current run", async () => {
        const issueAttach = vi.fn();
        render(SimilarEventsList, { props: { events: events(), issueAttach } });
        const [first, second] = within(rows()[0]).getAllByRole("button", { name: /add this issue to the current run/i });
        await fireEvent.click(second);
        expect(issueAttach).toHaveBeenCalledWith("https://github.com/scylladb/scylla/issues/456");
        await fireEvent.click(first);
        expect(issueAttach).toHaveBeenLastCalledWith("https://github.com/scylladb/scylla/issues/123");
    });

    it("lists every issue of a run", () => {
        render(SimilarEventsList, { props: { events: events() } });
        expect(within(rows()[0]).getAllByRole("link", { name: /^Issue \d+$/ }).map((link) => link.textContent?.trim())).toEqual([
            "Issue 123",
            "Issue 456",
        ]);
    });

    it("says so when a run has no issues", () => {
        render(SimilarEventsList, { props: { events: events() } });
        expect(within(rows()[1]).getByText("No issues")).toBeTruthy();
    });
});
