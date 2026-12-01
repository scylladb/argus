import { describe, it, expect, afterEach, vi } from "vitest";
import { render, cleanup, fireEvent } from "@testing-library/svelte";

vi.mock("../Stores/UserlistSubscriber", () => ({
    userList: {
        subscribe: (fn: (v: unknown) => void) => {
            fn({
                u1: { id: "u1", username: "alice", full_name: "Alice Smith" },
                u2: { id: "u2", username: "bob", full_name: "Bob Jones" },
            });
            return () => {};
        },
    },
}));

import AssigneeFilter from "./AssigneeFilter.svelte";

afterEach(cleanup);

if (!Element.prototype.scrollIntoView) {
    Element.prototype.scrollIntoView = function () {};
}

const mount = (user?: unknown) => {
    const selected = vi.fn();
    const result = render(AssigneeFilter, { props: { user }, events: { selected } });
    return { ...result, selected };
};

const openList = async (container: HTMLElement) => {
    await fireEvent.pointerUp(container.querySelector(".svelte-select") as HTMLElement);
};

describe("AssigneeFilter", () => {
    it("lists every user through the user item template", async () => {
        const { container } = mount();

        await openList(container);

        const items = [...container.querySelectorAll(".list-item")].map((item) => item.textContent);
        expect(items).toHaveLength(2);
        expect(items[0]).toContain("Alice Smith");
        expect(items[0]).toContain("@alice");
        expect(container.querySelectorAll(".list-item .img-profile")).toHaveLength(2);
    });

    it("reports the picked user", async () => {
        const { container, selected } = mount();

        await openList(container);
        await fireEvent.click(container.querySelectorAll(".list-item")[1]);
        await vi.waitFor(() => expect(selected).toHaveBeenCalledTimes(1));

        expect(selected.mock.calls[0][0].detail).toMatchObject({ id: "u2", username: "bob" });
    });

    it("reports no user when the filter is cleared", async () => {
        const { container, selected } = mount({ id: "u1", username: "alice", full_name: "Alice Smith" });

        await fireEvent.click(container.querySelector(".clear-select") as HTMLElement);

        expect(selected).toHaveBeenCalledTimes(1);
        expect(selected.mock.calls[0][0].detail).toBeNull();
    });
});
