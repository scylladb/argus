import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";

vi.mock("../../Stores/AlertStore", () => ({ sendMessage: vi.fn() }));
vi.mock("../../Common/ApiUtils", () => ({ fetchJson: vi.fn() }));

import { fetchJson } from "../../Common/ApiUtils";
import AddFromPlan from "./AddFromPlan.svelte";
import AddFromView from "./AddFromView.svelte";
import { gridToBody, hitToBody } from "./monitoredApi";
import type { SearchHit } from "../../WorkArea/Sidebar/sidebarState.svelte";

describe("add pickers", () => {
    afterEach(() => {
        cleanup();
        vi.mocked(fetchJson).mockReset();
    });

    it("adds the chosen plan of a release", async () => {
        vi.mocked(fetchJson).mockResolvedValue([
            { id: "p1", name: "Plan one", target_version: "2026.1", tests: ["t1"], groups: ["g1", "g2"] },
        ]);
        const onAdd = vi.fn();
        render(AddFromPlan, { releases: [{ id: "r1", name: "rel" }], onAdd, onClose: vi.fn() });

        await fireEvent.change(screen.getByLabelText("Release"), { target: { value: "r1" } });
        await fireEvent.click(await screen.findByRole("checkbox"));
        await fireEvent.click(screen.getByRole("button", { name: /Add 1 plan/ }));

        expect(fetchJson).toHaveBeenCalledWith("/api/v1/planning/release/r1/all");
        expect(screen.getByText("1 tests, 2 groups")).toBeTruthy();
        expect(onAdd).toHaveBeenCalledWith({ plan_ids: ["p1"], source: "plan:p1" });
    });

    it("adds the chosen views", async () => {
        vi.mocked(fetchJson).mockResolvedValue([
            { id: "v1", name: "view-one", display_name: "View one", description: "", tests: ["t1", "t2"] },
            { id: "v2", name: "view-two", display_name: "View two", description: "", tests: [] },
        ]);
        const onAdd = vi.fn();
        render(AddFromView, { onAdd, onClose: vi.fn() });

        await fireEvent.input(screen.getByLabelText("Filter views"), { target: { value: "one" } });
        expect(screen.queryByText("View two")).toBeNull();
        await fireEvent.click(await screen.findByRole("checkbox"));
        await fireEvent.click(screen.getByRole("button", { name: /Add 1 view/ }));

        expect(onAdd).toHaveBeenCalledWith({ view_ids: ["v1"], source: "view:v1" });
    });

    it("turns a search hit into a body, a run into its test, and refuses a release", () => {
        const hit = (type: SearchHit["type"]) => ({ id: "x", name: "x", type }) as SearchHit;

        expect(hitToBody(hit("test"))).toEqual({ test_ids: ["x"], source: "search" });
        expect(hitToBody(hit("group"))).toEqual({ group_ids: ["x"], source: "search" });
        expect(hitToBody(hit("release"))).toBeNull();
        expect(hitToBody({ ...hit("run"), test_id: "t9" } as SearchHit)).toEqual({ test_ids: ["t9"], source: "search" });
    });

    it("turns a grid selection into a body", () => {
        expect(gridToBody({ tests: [{ id: "t1" }], groups: [{ id: "g1" }] })).toEqual({
            test_ids: ["t1"],
            group_ids: ["g1"],
            source: "grid",
        });
    });
});
