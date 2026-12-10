import { describe, it, expect, afterEach, vi } from "vitest";
import { render, screen, cleanup, fireEvent, within } from "@testing-library/svelte";

vi.hoisted(() => {
    Object.assign(globalThis, { gArgusCurrentUser: { id: "u1", roles: ["ROLE_USER"] } });
});

import Views, { type View } from "./Views.svelte";

const makeView = (id: string, userId: string): View => ({
    id,
    name: `view-${id}`,
    display_name: `View ${id}`,
    description: "",
    user_id: userId,
    plan_id: "",
    tests: [],
    release_ids: [],
    group_ids: [],
    created: "2026-12-01T00:00:00Z",
    last_updated: "2026-12-01T00:00:00Z",
    widget_settings: "[]",
});

const viewRow = (displayName: string) => screen.getByText(displayName).parentElement as HTMLElement;

const TAB_KEY = "viewsCurrentTab";

const tabButton = (name: string) => screen.getByRole("button", { name });

const isListShown = (emptyText: string) => !screen.getByText(emptyText).parentElement?.classList.contains("d-none");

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

    it("shows Edit only on the views the user owns", () => {
        window.localStorage.setItem(TAB_KEY, "1");
        render(Views, { props: { views: [makeView("a", "u1"), makeView("b", "u2")] } });

        expect(within(viewRow("View a")).queryByRole("button", { name: "Edit view" })).not.toBeNull();
        expect(within(viewRow("View b")).queryByRole("button", { name: "Edit view" })).toBeNull();
    });

    it("opens the editor filled with the view", async () => {
        window.localStorage.setItem(TAB_KEY, "1");
        const view = makeView("a", "u1");
        const fetchMock = vi.fn().mockResolvedValue({
            json: () => Promise.resolve({ status: "ok", response: { ...view, items: [] } }),
        });
        vi.stubGlobal("fetch", fetchMock);
        render(Views, { props: { views: [view] } });

        await fireEvent.click(within(viewRow("View a")).getByRole("button", { name: "Edit view" }));

        const dialog = await screen.findByRole("dialog", { name: "Editing View a" });
        expect(fetchMock).toHaveBeenCalledWith("/api/v1/views/a/resolve");
        expect((within(dialog).getByPlaceholderText("Display name") as HTMLInputElement).value).toBe("View a");
    });
});
