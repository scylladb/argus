import { describe, it, expect, vi, afterEach } from "vitest";
import { render, cleanup, fireEvent, screen } from "@testing-library/svelte";

vi.mock("./TestRuns.svelte", async () => await import("./TestRunsPanel.fixture.svelte"));

import TestRunsPanel from "./TestRunsPanel.svelte";

afterEach(() => cleanup());

const openTests = () => screen.getAllByRole("button").map((button) => button.getAttribute("data-test-id"));

describe("TestRunsPanel job merge", () => {
    it("shows the target job in place of the merged one", async () => {
        render(TestRunsPanel, { props: { testRuns: ["first-job", "merged-job"] } });

        await fireEvent.click(screen.getByRole("button", { name: "merged-job" }));

        expect(openTests()).toEqual(["first-job", "target-job"]);
    });

    it("keeps one panel when the target job is already open", async () => {
        render(TestRunsPanel, { props: { testRuns: ["target-job", "merged-job"] } });

        await fireEvent.click(screen.getByRole("button", { name: "merged-job" }));

        expect(openTests()).toEqual(["target-job"]);
    });
});
