import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";

vi.mock("../Stores/AlertStore", () => ({ sendMessage: vi.fn() }));
vi.mock("../Common/ApiUtils", () => ({ fetchJson: vi.fn() }));

import { fetchJson } from "../Common/ApiUtils";
import MonitorToggle from "./MonitorToggle.svelte";
import MonitorToggleHarness from "./MonitorToggleHarness.svelte";

const group = { id: "g1", name: "longevity", pretty_name: "Longevity" };
const state = (monitored: boolean, through_group = false, excluded = false) => ({
    monitored,
    through_group,
    excluded,
    group,
});

describe("MonitorToggle", () => {
    afterEach(() => {
        cleanup();
        vi.mocked(fetchJson).mockReset();
    });

    it("switches the test on and leaves the header's click handler alone", async () => {
        const bodies: unknown[] = [];
        vi.mocked(fetchJson).mockImplementation(async (url: string, init?: RequestInit) => {
            expect(url).toBe("/api/v1/jobs/monitor/t1");
            if (init?.method === "POST") {
                bodies.push(JSON.parse(String(init.body)));
                return state(true);
            }
            return state(false);
        });
        const onOuterClick = vi.fn();
        render(MonitorToggleHarness, { testId: "t1", onOuterClick });

        const button = await screen.findByRole("button", { name: /Zeus does not investigate/ });
        await fireEvent.click(button);

        expect(await screen.findByRole("button", { name: /Zeus investigates the failures/ })).toBeTruthy();
        expect(bodies).toEqual([{ monitored: true }]);
        expect(onOuterClick).not.toHaveBeenCalled();
    });

    it("names the group when the state comes from it", async () => {
        vi.mocked(fetchJson).mockImplementation(async (_url: string, init?: RequestInit) =>
            init?.method === "POST" ? state(false, true, true) : state(true, true)
        );
        render(MonitorToggle, { testId: "t1" });

        const button = await screen.findByRole("button", { name: /through its group Longevity/ });
        await fireEvent.click(button);

        expect(await screen.findByRole("button", { name: /Excluded from its monitored group Longevity/ })).toBeTruthy();
    });
});
