import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { readable } from "svelte/store";

vi.hoisted(() => {
    window.matchMedia = (query: string) =>
        ({
            matches: false,
            media: query,
            onchange: null,
            addEventListener: () => {},
            removeEventListener: () => {},
            addListener: () => {},
            removeListener: () => {},
            dispatchEvent: () => false,
        }) as unknown as MediaQueryList;
});

vi.mock("../../Stores/AlertStore", () => ({ sendMessage: vi.fn() }));
vi.mock("../../Common/ApiUtils", () => ({ fetchJson: vi.fn() }));
vi.mock("../../Stores/UserlistSubscriber", () => ({ userList: readable({}) }));

import { fetchJson } from "../../Common/ApiUtils";
import MonitoredJobsManager from "./MonitoredJobsManager.svelte";

const item = (id: string, groupId: string, extra: Record<string, unknown> = {}) => ({
    test_id: id,
    build_id: `rel/${groupId}/${id}`,
    name: id,
    pretty_name: `Test ${id}`,
    plugin_name: "scylla-cluster-tests",
    enabled: true,
    test_metadata: {},
    group: { id: groupId, name: groupId, pretty_name: `Group ${groupId}` },
    release: { id: "r1", name: "rel" },
    argus_url: `http://argus/test/${id}/runs`,
    jenkins_url: null,
    monitored: true,
    through_group: false,
    excluded: false,
    added_by: null,
    added_at: null,
    ...extra,
});

const serve = (items = [item("t1", "g1"), item("t2", "g1")]) => {
    const calls: { url: string; init?: RequestInit }[] = [];
    vi.mocked(fetchJson).mockImplementation(async (url: string, init?: RequestInit) => {
        calls.push({ url, init });
        if (url === "/api/v1/releases") return [];
        if (url.endsWith("/remove")) return { tests: 0, groups: 1 };
        if (url.endsWith("/add")) return { tests: 1, groups: 0, already: 0, skipped_disabled: 0 };
        return { items, total: 120 };
    });
    return calls;
};

describe("MonitoredJobsManager", () => {
    afterEach(() => {
        cleanup();
        vi.mocked(fetchJson).mockReset();
    });

    it("shows the first page grouped by group and pages forward", async () => {
        const calls = serve();
        render(MonitoredJobsManager);

        expect(await screen.findByText("Test t1")).toBeTruthy();
        expect(screen.getByText("Group g1")).toBeTruthy();
        expect(calls[0].url).toContain("offset=0");

        await fireEvent.click(screen.getByRole("button", { name: "Next" }));

        await vi.waitFor(() => expect(calls.some((call) => call.url.includes("offset=50"))).toBe(true));
    });

    it("removes a selected group with the group id", async () => {
        const calls = serve();
        render(MonitoredJobsManager);

        await fireEvent.click(await screen.findByLabelText("Select group Group g1"));
        expect((screen.getByLabelText("Select Test t1") as HTMLInputElement).disabled).toBe(true);
        await fireEvent.click(screen.getByRole("button", { name: /Remove selected/ }));
        await fireEvent.click(await screen.findByRole("button", { name: "Remove" }));

        await vi.waitFor(() => {
            const remove = calls.find((call) => call.url.endsWith("/remove"));
            expect(JSON.parse(String(remove?.init?.body))).toEqual({ test_ids: [], group_ids: ["g1"] });
        });
    });

    it("marks a whole group and includes an excluded test again", async () => {
        const calls = serve([
            item("t1", "g1", { through_group: true }),
            item("t2", "g1", { through_group: true, monitored: false, excluded: true }),
        ]);
        render(MonitoredJobsManager);

        expect(await screen.findByText("Whole group")).toBeTruthy();
        expect(screen.getByText("Excluded")).toBeTruthy();
        expect(screen.queryByLabelText("Select Test t2")).toBeNull();

        await fireEvent.click(screen.getByRole("button", { name: "Include Test t2" }));

        await vi.waitFor(() => {
            const add = calls.find((call) => call.url.endsWith("/add"));
            expect(JSON.parse(String(add?.init?.body))).toEqual({ test_ids: ["t2"], source: "include" });
        });
    });

    it("steps back to the last page when a remove empties the current one", async () => {
        const calls: string[] = [];
        let total = 51;
        vi.mocked(fetchJson).mockImplementation(async (url: string, init?: RequestInit) => {
            calls.push(url);
            if (url === "/api/v1/releases") return [];
            if (url.endsWith("/remove")) {
                total = 50;
                return { tests: 1, groups: 0 };
            }
            if (url.includes("offset=50")) {
                return { items: total > 50 ? [item("t51", "g2")] : [], total };
            }
            return { items: [item("t1", "g1")], total };
        });
        render(MonitoredJobsManager);

        await fireEvent.click(await screen.findByRole("button", { name: "Next" }));
        await fireEvent.click(await screen.findByLabelText("Select Test t51"));
        await fireEvent.click(screen.getByRole("button", { name: /Remove selected/ }));
        await fireEvent.click(await screen.findByRole("button", { name: "Remove" }));

        expect(await screen.findByText("Test t1")).toBeTruthy();
        expect(calls.at(-1)).toContain("offset=0");
    });
});
