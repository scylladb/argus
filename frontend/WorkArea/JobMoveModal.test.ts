import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, cleanup, fireEvent, screen, waitFor } from "@testing-library/svelte";

vi.mock("../Stores/AlertStore", () => ({ sendMessage: vi.fn() }));
vi.mock("../argus", () => ({ applicationCurrentUser: {} }));

import JobMoveModal from "./JobMoveModal.svelte";

const TEST_ID = "6f0c3a52-1b1d-4b7e-9a51-2a4f0c3d9e11";
const TEST_INFO = {
    test: { id: TEST_ID, name: "longevity-frobnicator-4h", build_system_id: "staging/longevity/longevity-frobnicator-4h" },
    release: { name: "staging", user_editable: true },
    group: { name: "longevity" },
};
const NEW_BUILD_ID = "staging/longevity/longevity-frobnicator-8h";

const preview = (overrides = {}) => ({
    mode: "rename",
    source: { id: TEST_ID, build_id: TEST_INFO.test.build_system_id, name: "longevity-frobnicator-4h",
              release: "staging", group: "longevity", plugin_name: "scylla-cluster-tests" },
    target: { id: null, build_id: NEW_BUILD_ID, name: "longevity-frobnicator-8h", release: "staging",
              group: "longevity", plugin_name: "scylla-cluster-tests" },
    runs: [{ id: "a7b1c2d3-0000-4000-8000-000000000412", plugin_name: "scylla-cluster-tests", build_number: 412,
             start_time: "2026-12-01T10:00:00Z" }],
    references: [{ table: "cost rollups", count: 1, names: [] },
                 { table: "views", count: 2, names: ["Longevity overview", "Nightly"] }],
    build_number_collisions: [],
    jenkins: { action: "rename", source: TEST_INFO.test.build_system_id, target: NEW_BUILD_ID, note: null },
    warnings: [],
    blockers: [],
    ...overrides,
});

const routeFetch = (previewBody: object, moveBody: object = { status: "ok", response: {} }) =>
    vi.fn((url: string) => Promise.resolve({
        status: 200,
        json: () => Promise.resolve(url.endsWith("/move/preview") ? { status: "ok", response: previewBody } : moveBody),
    }));

const typeBuildId = async (value: string) => {
    await fireEvent.click(screen.getByRole("button", { name: "Advanced" }));
    await fireEvent.input(screen.getByLabelText("Build ID"), { target: { value } });
};

beforeEach(() => {
    vi.stubGlobal("fetch", routeFetch(preview()));
});

afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
});

describe("JobMoveModal", () => {
    it("previews a typed build ID with the runs and the references it changes", async () => {
        render(JobMoveModal, { props: { testInfo: TEST_INFO, onMoved: vi.fn(), onClose: vi.fn() } });

        await typeBuildId(` ${NEW_BUILD_ID} `);

        const shown = await screen.findByTestId("move-preview");
        expect(fetch).toHaveBeenCalledWith(`/api/v1/test/${TEST_ID}/move/preview`, expect.objectContaining({
            method: "POST", body: JSON.stringify({ buildId: NEW_BUILD_ID }),
        }));
        expect(shown.textContent).toContain("Runs moved (1)");
        expect(shown.textContent).toContain("#412");
        expect(shown.textContent).toContain("Longevity overview, Nightly");
        expect(shown.textContent).toContain(`Renames the job ${TEST_INFO.test.build_system_id}`);
        expect((screen.getByRole("button", { name: "Move" }) as HTMLButtonElement).disabled).toBe(false);
    });

    it("asks for nothing while the build ID is the current one", async () => {
        render(JobMoveModal, { props: { testInfo: TEST_INFO, onMoved: vi.fn(), onClose: vi.fn() } });

        await fireEvent.click(screen.getByRole("button", { name: "Advanced" }));

        expect(screen.getByText("Type the build ID to move to.")).toBeTruthy();
        expect(fetch).not.toHaveBeenCalled();
    });

    it("lists the blockers and keeps the move disabled", async () => {
        vi.stubGlobal("fetch", routeFetch(preview({ blockers: ["Release staging is not user editable"] })));
        render(JobMoveModal, { props: { testInfo: TEST_INFO, onMoved: vi.fn(), onClose: vi.fn() } });

        await typeBuildId(NEW_BUILD_ID);

        expect((await screen.findByRole("alert")).textContent).toContain("Release staging is not user editable");
        expect((screen.getByRole("button", { name: "Move" }) as HTMLButtonElement).disabled).toBe(true);
    });

    it("describes a merge: the shared build numbers and the Jenkins job it deletes", async () => {
        vi.stubGlobal("fetch", routeFetch(preview({
            mode: "merge", build_number_collisions: [3, 7], warnings: ["2 build numbers exist in both jobs."],
            jenkins: { action: "delete", source: TEST_INFO.test.build_system_id, target: null, note: null },
        })));
        render(JobMoveModal, { props: { testInfo: TEST_INFO, onMoved: vi.fn(), onClose: vi.fn() } });

        await typeBuildId(NEW_BUILD_ID);

        const shown = await screen.findByTestId("move-preview");
        expect(shown.textContent).toContain("In both jobs: #3, #7");
        expect(shown.textContent).toContain("Deleted after the merge");
        expect(shown.textContent).toContain(`Deletes the job ${TEST_INFO.test.build_system_id} and its builds.`);
    });

    it("moves the job and hands the result back", async () => {
        const result = { mode: "rename", test_id: TEST_ID, build_id: NEW_BUILD_ID, runs_moved: 1 };
        vi.stubGlobal("fetch", routeFetch(preview(), { status: "ok", response: result }));
        const onMoved = vi.fn();
        render(JobMoveModal, { props: { testInfo: TEST_INFO, onMoved, onClose: vi.fn() } });
        await typeBuildId(NEW_BUILD_ID);
        await screen.findByTestId("move-preview");

        await fireEvent.click(screen.getByRole("button", { name: "Move" }));

        await waitFor(() => expect(onMoved).toHaveBeenCalledWith(result));
        expect(fetch).toHaveBeenCalledWith(`/api/v1/test/${TEST_ID}/move`, expect.objectContaining({
            method: "POST", body: JSON.stringify({ buildId: NEW_BUILD_ID }),
        }));
    });
});
