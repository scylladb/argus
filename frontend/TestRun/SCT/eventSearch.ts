import uFuzzy from "@leeoniya/ufuzzy";
import type { SCTEvent } from "./SctEvents.svelte";

const PERMUTED_TERMS = 3;
const CONTENT_QUERY_WORDS = 256;

const fuzzy = new uFuzzy({ intraMode: 1 });

const rankInOrder = function (events: SCTEvent[], query: string): SCTEvent[] {
    const [indexes, info, order] = fuzzy.search(events.map((event) => event.message), query, 0, Infinity);
    if (info && order) return order.map((position) => events[info.idx[position]]);
    return (indexes ?? []).map((index) => events[index]);
};

export const rankEvents = function (events: SCTEvent[], query: string): SCTEvent[] | null {
    if (fuzzy.split(query).length === 0) return null;
    const [indexes, info, order] = fuzzy.search(events.map((event) => event.message), query, PERMUTED_TERMS, Infinity);
    if (info && order) return order.map((position) => events[info.idx[position]]);
    const matches = (indexes ?? []).map((index) => events[index]);
    const inOrder = rankInOrder(matches, query);
    const ranked = new Set(inOrder);
    return [...inOrder, ...matches.filter((event) => !ranked.has(event))];
};

const VOLATILE_PATTERNS = [
    /\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?/g,
    /\b(?:event_id|line_number)=\S*/g,
    /\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b/gi,
    /\b\d{1,3}(?:\.\d{1,3}){3}\b/g,
    /\b0x[0-9a-f]+\b/gi,
    /\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,}\b/gi,
    /\b\d+(?:\.\d+)?\b/g,
];

const firstDistinctWords = function (limit: number) {
    const seen = new Set<string>();
    return (token: string) => {
        if (seen.size < limit) seen.add(token);
        return seen.has(token);
    };
};

export const contentQuery = function (message: string): string {
    return VOLATILE_PATTERNS
        .reduce((text, pattern) => text.replace(pattern, " "), message)
        .split(/\s+/)
        .filter((token) => /\w/.test(token))
        .filter(firstDistinctWords(CONTENT_QUERY_WORDS))
        .join(" ");
};
