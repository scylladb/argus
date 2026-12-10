import { describe, it, expect, vi, afterEach } from "vitest";
import { fetchViewForEdit } from "./viewEditing";

afterEach(() => {
    vi.unstubAllGlobals();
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
