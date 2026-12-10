import { fuzzyRank } from "../../Common/fuzzyRank";
import type { SCTEvent } from "./SctEvents.svelte";

const CONTENT_QUERY_WORDS = 256;

export const rankEvents = function (events: SCTEvent[], query: string): SCTEvent[] | null {
    return fuzzyRank(events, (event) => event.message, query);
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
