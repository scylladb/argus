import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/svelte";

vi.mock("../Stores/AlertStore", () => ({ sendMessage: vi.fn() }));
vi.mock("../argus", () => ({ applicationCurrentUser: { roles: [] } }));

import ReleasePlanCreator from "./ReleasePlanCreator.svelte";

const RELEASE = { id: "r1", name: "2025.1" };

const plan = () => ({
    id: "p1",
    name: "week plan",
    description: "the weekly tests",
    owner: "u1",
    participants: [],
    target_version: "2025.1",
    release_id: "r1",
    view_id: null,
    tests: ["t1", "t2"],
    groups: [],
    assignee_mapping: {},
    options: '{"t1": {"labels": ["week1"]}}',
});

const RESPONSES: Record<string, unknown> = {
    "/api/v1/users": { u1: { id: "u1", username: "alice" } },
    "/api/v1/views/all": [],
    "/api/v1/planning/plan/p1/resolve_entities": [
        { type: "test", id: "t1", name: "test-one" },
        { type: "test", id: "t2", name: "test-two" },
    ],
    "/api/v1/planning/plan/p2/resolve_entities": [
        { type: "test", id: "t3", name: "test-three" },
        { type: "group", id: "g1", name: "group-one" },
    ],
    "/api/v1/planning/group/g1/explode": [
        { type: "test", id: "t3", name: "test-three" },
        { type: "test", id: "t4", name: "test-four" },
    ],
    "/api/v1/release/r1/versions": [],
    "/api/v1/planning/search": { hits: [] },
    "/api/v1/planning/plan/update": {},
    "/api/v1/planning/plan/create": {},
};

let fetchSpy: ReturnType<typeof vi.fn>;

beforeEach(() => {
    fetchSpy = vi.fn((url: string) =>
        Promise.resolve({
            status: 200,
            json: () => Promise.resolve({ status: "ok", response: RESPONSES[url.split("?")[0]] ?? {} }),
        }),
    );
    vi.stubGlobal("fetch", fetchSpy);
});

afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
});

function sentBody(url: string) {
    const call = fetchSpy.mock.calls.find(([called]) => called === url);
    return call ? JSON.parse(call[1].body) : undefined;
}

describe("ReleasePlanCreator labels", () => {
    it("shows the labels of each item and saves an added one", async () => {
        render(ReleasePlanCreator, { props: { release: RELEASE, mode: "edit", plan: plan() } });
        const input = await screen.findByLabelText("New label for test-two");
        expect(screen.getByLabelText("Remove label week1 from test-one")).toBeTruthy();

        await fireEvent.input(input, { target: { value: "sanity" } });
        await fireEvent.keyDown(input, { key: "Enter" });
        await fireEvent.click(screen.getByRole("button", { name: "Edit" }));

        await waitFor(() => expect(sentBody("/api/v1/planning/plan/update")).toBeDefined());
        const diff = sentBody("/api/v1/planning/plan/update");
        expect(diff.options_set).toEqual({ t2: { labels: ["sanity"] } });
        expect(diff.options_remove).toEqual([]);
    });

    it("refuses a label the item already carries", async () => {
        render(ReleasePlanCreator, { props: { release: RELEASE, mode: "edit", plan: plan() } });
        const input = await screen.findByLabelText("New label for test-one");

        await fireEvent.input(input, { target: { value: "WEEK1" } });
        await fireEvent.keyDown(input, { key: "Enter" });

        expect((await screen.findByRole("alert")).textContent).toContain("already there");
    });

    it("keeps the labels when a plan is created from this one", async () => {
        render(ReleasePlanCreator, { props: { release: RELEASE, mode: "createFrom", plan: plan() } });
        await screen.findByLabelText("New label for test-one");

        await fireEvent.click(screen.getByRole("button", { name: "Create" }));

        await waitFor(() => expect(sentBody("/api/v1/planning/plan/create")).toBeDefined());
        expect(sentBody("/api/v1/planning/plan/create").options).toEqual({ t1: { labels: ["week1"] } });
    });

    it("shows every item again once the filtered label is gone", async () => {
        render(ReleasePlanCreator, { props: { release: RELEASE, mode: "edit", plan: plan() } });
        await screen.findByLabelText("New label for test-two");
        await fireEvent.click(screen.getByRole("button", { name: /week1/, pressed: false }));
        expect(screen.queryByLabelText("New label for test-two")).toBeNull();

        await fireEvent.click(screen.getByLabelText("Remove label week1 from test-one"));

        expect(screen.getByLabelText("New label for test-two")).toBeTruthy();
        expect(screen.getByLabelText("New label for test-one")).toBeTruthy();
    });

    it("gives the tests of a split group its labels, keeping their own", async () => {
        const grouped = {
            ...plan(),
            id: "p2",
            tests: ["t3"],
            groups: ["g1"],
            options: '{"t3": {"labels": ["week1"]}, "g1": {"labels": ["sanity"]}}',
        };
        render(ReleasePlanCreator, { props: { release: RELEASE, mode: "edit", plan: grouped } });

        await fireEvent.click(await screen.findByRole("button", { name: "Split group into tests" }));
        await screen.findByLabelText("New label for test-four");
        await fireEvent.click(screen.getByRole("button", { name: "Edit" }));

        await waitFor(() => expect(sentBody("/api/v1/planning/plan/update")).toBeDefined());
        const diff = sentBody("/api/v1/planning/plan/update");
        expect(diff.options_set).toEqual({ t3: { labels: ["week1", "sanity"] }, t4: { labels: ["sanity"] } });
        expect(diff.options_remove).toEqual(["g1"]);
    });

    it("filters the items by label", async () => {
        render(ReleasePlanCreator, { props: { release: RELEASE, mode: "edit", plan: plan() } });
        await screen.findByLabelText("New label for test-two");

        await fireEvent.click(screen.getByRole("button", { name: /week1/, pressed: false }));

        expect(screen.queryByLabelText("New label for test-two")).toBeNull();
        expect(screen.getByLabelText("New label for test-one")).toBeTruthy();
    });
});

describe("ReleasePlanCreator view picker", () => {
    const VIEWS = [
        { id: "v1", name: "active-view", display_name: "Active view", archived: false },
        { id: "v2", name: "old-view", display_name: "Old view", archived: true },
        { id: "v3", name: "legacy-view", display_name: "Legacy view", archived: null },
    ];

    const openViewPicker = async () => {
        const picker = screen.getByText("Existing view").nextElementSibling as HTMLElement;
        await fireEvent.pointerUp(picker.querySelector(".svelte-select") as HTMLElement);
        return picker;
    };

    beforeEach(() => {
        RESPONSES["/api/v1/views/all"] = VIEWS;
        Element.prototype.scrollIntoView = vi.fn();
    });

    afterEach(() => {
        RESPONSES["/api/v1/views/all"] = [];
    });

    it("leaves archived views out", async () => {
        render(ReleasePlanCreator, { props: { release: RELEASE, mode: "create" } });
        await waitFor(() => expect(fetchSpy).toHaveBeenCalledWith("/api/v1/views/all"));

        const picker = await openViewPicker();

        await waitFor(() => expect(picker.textContent).toContain("Active view"));
        expect(picker.textContent).toContain("Legacy view");
        expect(picker.textContent).not.toContain("Old view");
    });

    it("does not give a plan created from another one its archived view", async () => {
        render(ReleasePlanCreator, { props: { release: RELEASE, mode: "createFrom", plan: { ...plan(), view_id: "v2" } } });
        await screen.findByLabelText("New label for test-one");

        expect((await openViewPicker()).textContent).not.toContain("Old view");
        await fireEvent.click(screen.getByRole("button", { name: "Create" }));

        await waitFor(() => expect(sentBody("/api/v1/planning/plan/create")).toBeDefined());
        expect(sentBody("/api/v1/planning/plan/create").view_id).toBeNull();
    });

    it("keeps the plan's own view when it is archived", async () => {
        render(ReleasePlanCreator, { props: { release: RELEASE, mode: "edit", plan: { ...plan(), view_id: "v2" } } });

        await waitFor(() => expect(screen.getByText("Existing view").nextElementSibling?.textContent).toContain("Old view"));
    });
});
