import GeminiTabBodyComponent from "./Gemini/GeminiTabBodyComponent.svelte";

export const Subtests = {
    GEMINI: "gemini",
};

export const SubtestTabMeta = {
    [Subtests.GEMINI]: { key: "gemini", label: "Gemini" },
};

export const SubtestTabBodyComponents = {
    [Subtests.GEMINI]: GeminiTabBodyComponent,
};
