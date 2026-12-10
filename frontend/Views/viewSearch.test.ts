import { describe, it, expect } from "vitest";
import { sortViews, viewSearchText, type UserCollection, type ViewEntityNames } from "./viewSearch";
import type { View } from "./Views.svelte";

const makeView = (overrides: Partial<View>): View => ({
    id: "view",
    name: "view",
    display_name: "",
    description: "",
    user_id: "",
    plan_id: "",
    tests: [],
    release_ids: [],
    group_ids: [],
    created: "",
    last_updated: "",
    widget_settings: "[]",
    ...overrides,
});

const USERS: UserCollection = {
    alice: { username: "alice", full_name: "Alice Smith" },
    bob: { username: "bob", full_name: "" },
    zed: { username: "zed", full_name: "Zed Young" },
};

const NAMES: ViewEntityNames = {
    releases: {
        r1: { name: "2025.1", pretty_name: "ScyllaDB 2025.1" },
        r2: { name: "manager-3.5", pretty_name: null },
    },
    groups: {
        g1: { name: "longevity", pretty_name: "Longevity Tests", release_id: "r1" },
    },
};

const names = (views: View[]) => views.map((view) => view.id);

describe("viewSearchText", () => {
    it("holds the view's own fields and its owner's names", () => {
        const text = viewSearchText(
            makeView({ name: "slug", display_name: "Shown", description: "About it", user_id: "alice" }),
            USERS,
            NAMES,
        );

        expect(text).toContain("slug");
        expect(text).toContain("Shown");
        expect(text).toContain("About it");
        expect(text).toContain("alice");
        expect(text).toContain("Alice Smith");
    });

    it("holds the names of its releases, its groups and the releases of its groups", () => {
        const text = viewSearchText(makeView({ release_ids: ["r2"], group_ids: ["g1"] }), USERS, NAMES);

        expect(text).toContain("manager-3.5");
        expect(text).toContain("Longevity Tests");
        expect(text).toContain("ScyllaDB 2025.1");
    });

    it("skips a release or a group it has no name for", () => {
        const text = viewSearchText(makeView({ name: "slug", release_ids: ["gone"], group_ids: ["gone"] }), USERS, NAMES);

        expect(text).not.toContain("undefined");
    });
});

describe("sortViews", () => {
    const beta = makeView({
        id: "beta", display_name: "Beta", user_id: "zed",
        created: "2026-01-02T00:00:00Z", last_updated: "2026-03-01T00:00:00Z",
    });
    const alpha = makeView({
        id: "alpha", display_name: "Alpha", user_id: "bob",
        created: "2026-01-03T00:00:00Z", last_updated: "2026-02-01T00:00:00Z",
    });
    const gamma = makeView({ id: "gamma", name: "gamma", user_id: "alice", created: "2026-01-01T00:00:00Z" });
    const all = [beta, alpha, gamma];

    it("sorts by display name, or name when it is empty", () => {
        expect(names(sortViews(all, { key: "name", descending: false }, USERS))).toEqual(["alpha", "beta", "gamma"]);
        expect(names(sortViews(all, { key: "name", descending: true }, USERS))).toEqual(["gamma", "beta", "alpha"]);
    });

    it("sorts by creation date", () => {
        expect(names(sortViews(all, { key: "created", descending: false }, USERS))).toEqual(["gamma", "beta", "alpha"]);
        expect(names(sortViews(all, { key: "created", descending: true }, USERS))).toEqual(["alpha", "beta", "gamma"]);
    });

    it("sorts a view without a date as the oldest", () => {
        expect(names(sortViews(all, { key: "last_updated", descending: false }, USERS))).toEqual(["gamma", "alpha", "beta"]);
        expect(names(sortViews(all, { key: "last_updated", descending: true }, USERS))).toEqual(["beta", "alpha", "gamma"]);
    });

    it("sorts by the owner's full name, or username when it is empty", () => {
        expect(names(sortViews(all, { key: "owner", descending: false }, USERS))).toEqual(["gamma", "alpha", "beta"]);
        expect(names(sortViews(all, { key: "owner", descending: true }, USERS))).toEqual(["beta", "alpha", "gamma"]);
    });

    it("breaks a tie by name", () => {
        const second = makeView({ id: "second", display_name: "Second", user_id: "alice" });
        const first = makeView({ id: "first", display_name: "First", user_id: "alice" });

        expect(names(sortViews([second, first], { key: "owner", descending: true }, USERS))).toEqual(["first", "second"]);
    });

    it("leaves the input array as it is", () => {
        sortViews(all, { key: "name", descending: false }, USERS);

        expect(names(all)).toEqual(["beta", "alpha", "gamma"]);
    });
});
