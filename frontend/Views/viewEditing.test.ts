import { describe, it, expect, vi, afterEach } from "vitest";
import { canEditView, fetchViewForEdit } from "./viewEditing";

afterEach(() => {
    vi.unstubAllGlobals();
});

describe("canEditView", () => {
    it("lets the owner edit the view", () => {
        expect(canEditView({ user_id: "u1" }, { id: "u1", roles: ["ROLE_USER"] })).toBe(true);
    });

    it("lets an admin edit a view of another user", () => {
        expect(canEditView({ user_id: "u2" }, { id: "u1", roles: ["ROLE_USER", "ROLE_ADMIN"] })).toBe(true);
    });

    it("refuses a plain user on a view of another user", () => {
        expect(canEditView({ user_id: "u2" }, { id: "u1", roles: ["ROLE_USER", "ROLE_MANAGER"] })).toBe(false);
    });

    it("refuses an anonymous user on a view without an owner", () => {
        expect(canEditView({ user_id: "" }, {})).toBe(false);
    });
});

describe("fetchViewForEdit", () => {
    it("returns the resolved view", async () => {
        const resolved = { id: "v1", items: [] };
        const fetchMock = vi.fn().mockResolvedValue({ json: () => Promise.resolve({ status: "ok", response: resolved }) });
        vi.stubGlobal("fetch", fetchMock);

        await expect(fetchViewForEdit("v1")).resolves.toEqual(resolved);
        expect(fetchMock).toHaveBeenCalledWith("/api/v1/views/v1/resolve");
    });

    it("throws the API error", async () => {
        const error = { status: "error", response: { arguments: ["View v1 does not exist"] } };
        vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ json: () => Promise.resolve(error) }));

        await expect(fetchViewForEdit("v1")).rejects.toEqual(error);
    });
});
