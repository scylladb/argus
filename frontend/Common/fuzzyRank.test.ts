import { describe, it, expect } from "vitest";
import { fuzzyRank } from "./fuzzyRank";

interface Item {
    id: string;
    title: string;
    owner: string;
}

const LONGEVITY = { id: "longevity", title: "Longevity 2025.1 large partitions", owner: "alice" };
const UPGRADE = { id: "upgrade", title: "Rolling upgrade 2025.1", owner: "bob" };
const PERF = { id: "perf", title: "Performance regression", owner: "alice" };

const textOf = (item: Item) => `${item.title} ${item.owner}`;
const ids = (items: Item[] | null) => (items ?? []).map((item) => item.id);

describe("fuzzyRank", () => {
    it("searches the text that textOf returns", () => {
        expect(ids(fuzzyRank([LONGEVITY, UPGRADE, PERF], textOf, "bob"))).toEqual(["upgrade"]);
    });

    it("tolerates a typo", () => {
        expect(ids(fuzzyRank([LONGEVITY, UPGRADE, PERF], textOf, "longevtiy"))).toEqual(["longevity"]);
    });

    it("matches the words in another order", () => {
        expect(ids(fuzzyRank([LONGEVITY, UPGRADE, PERF], textOf, "upgrade rolling"))).toEqual(["upgrade"]);
    });

    it("finds nothing for a query that matches no item", () => {
        expect(fuzzyRank([LONGEVITY, UPGRADE], textOf, "gossip")).toEqual([]);
    });

    it("ranks nothing for a query without a word", () => {
        expect(fuzzyRank([LONGEVITY, UPGRADE], textOf, ":: --")).toBeNull();
    });
});
