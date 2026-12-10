import { describe, it, expect, afterEach, vi } from "vitest";
import { render, screen, cleanup, fireEvent, within } from "@testing-library/svelte";

vi.hoisted(() => {
    Object.assign(globalThis, { gArgusCurrentUser: { id: "me", roles: ["ROLE_USER"] } });
});

vi.mock("../Stores/AlertStore", () => ({ sendMessage: vi.fn() }));

import Views, { type View } from "./Views.svelte";

const TAB_KEY = "viewsCurrentTab";

const tabButton = (name: string) => screen.getByRole("button", { name });

const isListShown = (emptyText: string) => !screen.getByText(emptyText).parentElement?.classList.contains("d-none");

const makeView = (id: string, overrides: Partial<View> = {}): View => ({
    id,
    name: id,
    display_name: `View ${id}`,
    description: "",
    user_id: "me",
    plan_id: "",
    tests: [],
    release_ids: [],
    group_ids: [],
    created: "2026-01-01T00:00:00Z",
    last_updated: "2026-01-01T00:00:00Z",
    widget_settings: "{}",
    ...overrides,
});

const panelOf = (tab: string) => screen.getByRole("region", { name: `${tab} views` });

const rowLinks = (tab: string) =>
    within(panelOf(tab)).queryAllByRole("link", { name: /View Dashboard/ }).map((link) => link.getAttribute("href"));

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

    it("lists an archived view only in the Archived tab", async () => {
        render(Views, { props: { views: [makeView("active"), makeView("old", { archived: true })] } });

        await fireEvent.click(tabButton("Archived"));

        expect(tabButton("Archived").classList.contains("active")).toBe(true);
        expect(rowLinks("Archived")).toEqual(["/view/old"]);
        expect(rowLinks("User-Generated")).toEqual(["/view/active"]);
    });

    it("reads a view without the flag as not archived", () => {
        render(Views, { props: { views: [makeView("legacy", { archived: null })] } });

        expect(rowLinks("User-Generated")).toEqual(["/view/legacy"]);
        expect(rowLinks("Archived")).toEqual([]);
    });

    it("archives a view and moves it to the Archived tab", async () => {
        const fetchSpy = vi.fn((_url: string, init: RequestInit) => Promise.resolve({
            json: () => Promise.resolve({
                status: "ok",
                response: { ...makeView(JSON.parse(init.body as string).viewId), archived: true },
            }),
        }));
        vi.stubGlobal("fetch", fetchSpy);
        render(Views, { props: { views: [makeView("active")] } });

        await fireEvent.click(within(panelOf("User-Generated")).getByRole("button", { name: "Archive" }));

        expect(fetchSpy).toHaveBeenCalledWith("/api/v1/views/archive", expect.objectContaining({ method: "POST" }));
        expect(JSON.parse(fetchSpy.mock.calls[0][1].body as string)).toEqual({ viewId: "active" });
        await vi.waitFor(() => expect(rowLinks("Archived")).toEqual(["/view/active"]));
        expect(rowLinks("User-Generated")).toEqual([]);
        expect(within(panelOf("Archived")).getByRole("button", { name: "Unarchive" })).toBeTruthy();
    });

    it("offers no archive button on another user's view", () => {
        render(Views, { props: { views: [makeView("theirs", { user_id: "someone-else" })] } });

        expect(within(panelOf("User-Generated")).queryByRole("button", { name: "Archive" })).toBeNull();
    });
});
