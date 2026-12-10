import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, cleanup, fireEvent, waitFor } from "@testing-library/svelte";

vi.hoisted(() => {
    Object.assign(globalThis, { gArgusCurrentUser: {} });
});

vi.mock("../Stores/AlertStore", () => ({ sendMessage: vi.fn() }));

import ViewEditor from "./ViewEditor.svelte";
import type { ResolvedView } from "../Views/viewEditing";

const VIEW: ResolvedView = {
    id: "v1",
    name: "my-view",
    display_name: "My View",
    description: "A view",
    user_id: "u1",
    plan_id: "",
    tests: ["t1"],
    release_ids: [],
    group_ids: [],
    created: "",
    last_updated: "",
    widget_settings: JSON.stringify([{ position: 1, type: "testDashboard", settings: {}, filter: [] }]),
    items: [{ id: "t1", type: "test", name: "longevity-test", release: "scylla-master", group: "longevity" }],
};

const mockFetch = (response: unknown) => {
    const fetchMock = vi.fn().mockResolvedValue({ json: () => Promise.resolve({ status: "ok", response }) });
    vi.stubGlobal("fetch", fetchMock);
    return fetchMock;
};

const postedBody = (fetchMock: ReturnType<typeof vi.fn>, url: string) => {
    const call = fetchMock.mock.calls.find(([calledUrl]) => calledUrl === url);
    return JSON.parse(call?.[1].body);
};

afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
});

describe("ViewEditor", () => {
    it("creates a view and reports it", async () => {
        const created = { ...VIEW, id: "v2", name: "new-view" };
        const fetchMock = mockFetch(created);
        const onSaved = vi.fn();
        render(ViewEditor, { props: { onSaved } });

        const displayName = screen.getByPlaceholderText("Display name");
        await fireEvent.input(displayName, { target: { value: "New View" } });
        await fireEvent.change(displayName);
        await fireEvent.click(screen.getByRole("button", { name: "Create view" }));

        await waitFor(() => expect(onSaved).toHaveBeenCalledWith(created));
        const body = postedBody(fetchMock, "/api/v1/views/create");
        expect(body.name).toBe("new-view");
        expect(body.displayName).toBe("New View");
    });

    it("fills the form from the view and updates it", async () => {
        const fetchMock = mockFetch(true);
        const onSaved = vi.fn();
        render(ViewEditor, { props: { view: VIEW, onSaved } });

        expect((screen.getByPlaceholderText("Display name") as HTMLInputElement).value).toBe("My View");
        expect((screen.getByPlaceholderText("Description (optional)") as HTMLTextAreaElement).value).toBe("A view");
        expect(screen.getByRole("option", { name: /longevity-test/ })).toBeTruthy();

        await fireEvent.input(screen.getByPlaceholderText("Description (optional)"), { target: { value: "Changed" } });
        await fireEvent.click(screen.getByRole("button", { name: "Update view" }));

        await waitFor(() => expect(onSaved).toHaveBeenCalledWith({ id: "v1" }));
        const body = postedBody(fetchMock, "/api/v1/views/update");
        expect(body.viewId).toBe("v1");
        expect(body.updateData.description).toBe("Changed");
        expect(body.updateData.items).toEqual(["test:t1"]);
    });

    it("warns about an unsupported widget and leaves it out of the update", async () => {
        const fetchMock = mockFetch(true);
        const view = {
            ...VIEW,
            widget_settings: JSON.stringify([
                { position: 1, type: "retiredWidget", settings: {}, filter: [] },
                { position: 2, type: "testDashboard", settings: {}, filter: [] },
            ]),
        };
        render(ViewEditor, { props: { view, onSaved: vi.fn() } });

        expect(screen.getByRole("alert").textContent).toContain("1 widget the editor does not support");

        await fireEvent.click(screen.getByRole("button", { name: "Update view" }));

        await waitFor(() => expect(fetchMock).toHaveBeenCalled());
        const widgets = JSON.parse(postedBody(fetchMock, "/api/v1/views/update").updateData.widget_settings);
        expect(widgets.map((w: { type: string; position: number }) => [w.type, w.position])).toEqual([["testDashboard", 1]]);
    });

    it("updates the view it was opened with when the prop changes", async () => {
        const fetchMock = mockFetch(true);
        const onSaved = vi.fn();
        const { rerender } = render(ViewEditor, { props: { view: VIEW, onSaved } });

        await rerender({ view: { ...VIEW, id: "v9", display_name: "Other View" }, onSaved });
        await fireEvent.click(screen.getByRole("button", { name: "Update view" }));

        await waitFor(() => expect(onSaved).toHaveBeenCalledWith({ id: "v1" }));
        const body = postedBody(fetchMock, "/api/v1/views/update");
        expect(body.viewId).toBe("v1");
        expect(body.updateData.display_name).toBe("My View");
    });

    it("cancels through onCancel", async () => {
        const onCancel = vi.fn();
        render(ViewEditor, { props: { view: VIEW, onSaved: vi.fn(), onCancel } });

        await fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

        expect(onCancel).toHaveBeenCalledTimes(1);
        expect(screen.queryByRole("button", { name: "Reset" })).toBeNull();
    });
});
