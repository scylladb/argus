import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { render, screen, cleanup, fireEvent, waitFor } from "@testing-library/svelte";

vi.hoisted(() => {
    Object.assign(globalThis, { gArgusCurrentUser: {} });
});

vi.mock("../Stores/UserlistSubscriber", async () => {
    const { readable } = await import("svelte/store");
    return {
        userList: readable({
            alice: { id: "alice", username: "alice", full_name: "Alice Smith", picture_id: null },
            bob: { id: "bob", username: "bob", full_name: "Bob Jones", picture_id: null },
        }),
    };
});

import Views, { type View } from "./Views.svelte";

const TAB_KEY = "viewsCurrentTab";
const SORT_KEY = "viewsSort";

const ENTITY_NAMES = {
    releases: { r1: { name: "2025.1", pretty_name: "ScyllaDB 2025.1" } },
    groups: { g1: { name: "longevity", pretty_name: "Longevity Tests", release_id: "r1" } },
};

const makeView = (overrides: Partial<View>): View => ({
    id: "view",
    name: "view",
    display_name: "",
    description: "",
    user_id: "alice",
    plan_id: "",
    tests: [],
    release_ids: [],
    group_ids: [],
    created: "2026-01-01T00:00:00Z",
    last_updated: "2026-01-01T00:00:00Z",
    widget_settings: "[]",
    ...overrides,
});

const USER_VIEWS = [
    makeView({ id: "b", name: "bravo", display_name: "Bravo", user_id: "bob", created: "2026-03-01T00:00:00Z", description: "Rolling upgrade checks" }),
    makeView({ id: "a", name: "alpha", display_name: "Alpha", user_id: "alice", created: "2026-01-01T00:00:00Z", group_ids: ["g1"] }),
    makeView({ id: "c", name: "charlie", display_name: "Charlie", user_id: "alice", created: "2026-02-01T00:00:00Z" }),
];

const tabButton = (name: string) => screen.getByRole("button", { name });

const isListShown = (emptyText: string) => !screen.getByText(emptyText).parentElement?.classList.contains("d-none");

const shownViewNames = () => screen
    .queryAllByRole("link", { name: "View Dashboard" })
    .map((link) => link.getAttribute("href")?.replace("/view/", ""));

const renderUserViews = () => {
    window.localStorage.setItem(TAB_KEY, "1");
    return render(Views, { props: { views: USER_VIEWS } });
};

const typeFilter = (text: string) => fireEvent.input(screen.getByRole("textbox", { name: "Filter views" }), { target: { value: text } });

beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ json: async () => ({ status: "ok", response: ENTITY_NAMES }) })));
});

afterEach(() => {
    cleanup();
    window.localStorage.clear();
    vi.unstubAllGlobals();
});

describe("Views.svelte", () => {
    it("opens on the Automatic tab when no tab is saved", () => {
        render(Views, { props: { views: [] } });

        expect(tabButton("Automatic").classList.contains("active")).toBe(true);
        expect(tabButton("User-Generated").classList.contains("active")).toBe(false);
        expect(isListShown("No automatic views.")).toBe(true);
        expect(isListShown("No user-generated views.")).toBe(false);
    });

    it("opens on the saved tab", () => {
        window.localStorage.setItem(TAB_KEY, "1");

        render(Views, { props: { views: [] } });

        expect(tabButton("User-Generated").classList.contains("active")).toBe(true);
        expect(isListShown("No user-generated views.")).toBe(true);
        expect(isListShown("No automatic views.")).toBe(false);
    });

    it("switches to the clicked tab and saves it", async () => {
        render(Views, { props: { views: [] } });

        await fireEvent.click(tabButton("Favorite"));

        expect(tabButton("Favorite").classList.contains("active")).toBe(true);
        expect(tabButton("Automatic").classList.contains("active")).toBe(false);
        expect(isListShown("No favorite views.")).toBe(true);
        expect(isListShown("No automatic views.")).toBe(false);
        expect(window.localStorage.getItem(TAB_KEY)).toBe("2");
    });

    it("lists the views by name when no sort is saved", () => {
        renderUserViews();

        expect(shownViewNames()).toEqual(["alpha", "bravo", "charlie"]);
    });

    it("sorts by the chosen key and direction and saves the choice", async () => {
        renderUserViews();

        await fireEvent.change(screen.getByLabelText("Sort by"), { target: { value: "created" } });
        expect(shownViewNames()).toEqual(["alpha", "charlie", "bravo"]);

        await fireEvent.click(screen.getByRole("button", { name: "Sort ascending" }));
        expect(shownViewNames()).toEqual(["bravo", "charlie", "alpha"]);
        expect(JSON.parse(window.localStorage.getItem(SORT_KEY)!)).toEqual({ key: "created", descending: true });
    });

    it("sorts by owner", async () => {
        renderUserViews();

        await fireEvent.change(screen.getByLabelText("Sort by"), { target: { value: "owner" } });

        expect(shownViewNames()).toEqual(["alpha", "charlie", "bravo"]);
    });

    it("restores the saved sort", () => {
        window.localStorage.setItem(SORT_KEY, JSON.stringify({ key: "name", descending: true }));

        renderUserViews();

        expect(shownViewNames()).toEqual(["charlie", "bravo", "alpha"]);
        expect(screen.getByRole("button", { name: "Sort descending" })).toBeTruthy();
    });

    it("falls back to the name sort when the saved sort is unknown", () => {
        window.localStorage.setItem(SORT_KEY, JSON.stringify({ key: "bogus", descending: true }));

        renderUserViews();

        expect(shownViewNames()).toEqual(["alpha", "bravo", "charlie"]);
    });

    it("finds a view by a word of its description, with a typo", async () => {
        renderUserViews();

        await typeFilter("upgrdae");

        expect(shownViewNames()).toEqual(["bravo"]);
    });

    it("finds a view by its owner's full name", async () => {
        renderUserViews();

        await typeFilter("Bob Jones");

        expect(shownViewNames()).toEqual(["bravo"]);
    });

    it("finds a view by the name of its group and of the group's release", async () => {
        renderUserViews();
        await waitFor(() => expect(fetch).toHaveBeenCalledWith("/api/v1/views/entity_names"));

        await typeFilter("Longevity");
        await waitFor(() => expect(shownViewNames()).toEqual(["alpha"]));

        await typeFilter("ScyllaDB 2025.1");
        expect(shownViewNames()).toEqual(["alpha"]);
    });

    it("disables the sort while the filter has text", async () => {
        renderUserViews();

        await typeFilter("alpha");

        expect((screen.getByLabelText("Sort by") as HTMLSelectElement).disabled).toBe(true);
        expect(screen.getByText("by relevance")).toBeTruthy();
    });

    it("says so when no view matches the filter", async () => {
        renderUserViews();

        await typeFilter("gossip");

        expect(shownViewNames()).toEqual([]);
        expect(screen.getAllByText("No views match the filter.")).toHaveLength(3);
    });
});
