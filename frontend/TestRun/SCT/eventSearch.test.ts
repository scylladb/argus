import { describe, it, expect } from "vitest";
import { contentQuery, rankEvents } from "./eventSearch";
import type { SCTEvent } from "./SctEvents.svelte";

function makeEvent(eventId: string, message: string): SCTEvent {
    return {
        run_id: "run-1",
        severity: "ERROR",
        ts: "2026-11-19T12:00:00Z",
        event_id: eventId,
        duplicate_id: "",
        event_type: "DatabaseLogEvent",
        message,
    };
}

const STALL = makeEvent("stall", "Reactor stalled for 512 ms on shard 3");
const SEMAPHORE = makeEvent("semaphore", "reader concurrency semaphore timed out on node-2");
const COREDUMP = makeEvent("coredump", "Coredump found: std::bad_alloc in compaction manager");
const STALL_MENTION = makeEvent("mention", "compaction on node-1 was slow, possibly reactor related; nothing stalled");

const ids = (events: SCTEvent[]) => events.map((event) => event.event_id);

describe("rankEvents", () => {
    it("keeps only the events that match the query", () => {
        expect(ids(rankEvents([STALL, SEMAPHORE, COREDUMP], "semaphore"))).toEqual(["semaphore"]);
    });

    it("lists the closest match first", () => {
        expect(ids(rankEvents([STALL_MENTION, STALL], "reactor stalled"))[0]).toBe("stall");
    });

    it("tolerates a typo", () => {
        expect(ids(rankEvents([STALL, SEMAPHORE, COREDUMP], "semaphroe"))).toEqual(["semaphore"]);
    });

    it("matches the words in another order", () => {
        expect(ids(rankEvents([STALL, SEMAPHORE, COREDUMP], "bad_alloc coredump"))).toEqual(["coredump"]);
    });

    it("finds nothing for a query that matches no event", () => {
        expect(rankEvents([STALL, SEMAPHORE], "gossip")).toEqual([]);
    });

    it("lists the matches of a long query in word order first", () => {
        const inOrder = makeEvent("in-order", "Reactor stalled for 512 ms on shard 3 node-2");
        const shuffled = makeEvent("shuffled", "node-2 shard 3 was slow and its reactor finally stalled");

        expect(ids(rankEvents([shuffled, SEMAPHORE, inOrder], "reactor stalled shard node")!)).toEqual(["in-order", "shuffled"]);
    });

    it("ranks more than a thousand matches", () => {
        const many = Array.from({ length: 1500 }, (_, index) => makeEvent(`e${index}`, `slow reactor on node-${index}, compaction finally stalled`));

        expect(rankEvents([...many, STALL], "reactor stalled")![0].event_id).toBe("stall");
    });

    it("ranks nothing for a query without a word", () => {
        expect(rankEvents([STALL, SEMAPHORE], ":: --")).toBeNull();
    });
});

describe("contentQuery", () => {
    it("drops the parts that differ between two occurrences of an error", () => {
        const message = "2026-11-30 09:39:01.816 <2026-11-30 09:39:00.000>: (CassandraStressLogEvent Severity.ERROR) "
            + "period_type=one-time event_id=8719469b-b258-4601-bc72-a259c0d29ef9 line_number=68806 "
            + "node=Node raft-loader-node-70e3e314-1 [18.203.102.252 | 10.4.1.149] at 0x7f3a2c001d40 took 512 ms";

        const query = contentQuery(message);

        for (const volatile of ["2026", "09:39", "event_id", "8719469b", "a259c0d29ef9", "line_number", "68806",
            "70e3e314", "18.203", "10.4.1.149", "0x7f3a2c001d40", "512"]) {
            expect(query).not.toContain(volatile);
        }
        for (const word of ["CassandraStressLogEvent", "Severity.ERROR", "period_type=one-time", "raft-loader-node", "took ms"]) {
            expect(query).toContain(word);
        }
        expect(query).not.toMatch(/\s{2}/);
        expect(query.split(" ").every((token) => /\w/.test(token))).toBe(true);
    });

    it("keeps the first 256 distinct words of a long message", () => {
        const message = Array.from({ length: 400 }, (_, index) => `word${"abcdefghij"[index % 10]}${"klmnopqrst"[Math.floor(index / 10) % 10]}${"uvwxyz"[Math.floor(index / 100)]}`).join(" ");

        const words = contentQuery(message).split(" ");

        expect(new Set(words).size).toBe(256);
        expect(words[0]).toBe(message.split(" ")[0]);
    });

    it("keeps words with digits that are not identifiers", () => {
        expect(contentQuery("std::bad_alloc in shard3 via sstable_v2")).toBe("std::bad_alloc in shard3 via sstable_v2");
    });
});
