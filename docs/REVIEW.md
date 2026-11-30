# Review policy of argus

These checks add to the shared review policy of the qatools-sdlc plugin. A
review runs the checks of each pass of the shared policy, then the checks
under the same pass below. The rules under Findings apply to every finding.

## Pass 1 — Bugs and logic

## Pass 2 — Security

## Pass 3 — Compliance against the spec

## Findings

### Scope

The diff is the review boundary. Report a finding on a line the pull request
changes. A problem in unchanged code is a separate task.

Report the highest-confidence findings, up to five.

### Before you report a finding

Each check below removes a class of false report seen in this repository. Drop
the finding when a check fails.

1. **Read the full context.** Read the complete CSS rule, the whole function,
   or the component. Do not report `color: black` before you check the
   `background-color` of the same selector. Do not call a name unused before
   you search for it. Do not call a function broken before you read its
   callers.
2. **Name a concrete failure.** A report of `Critical` or `likely a bug` needs
   a realistic reproduction. Call a rare race or an unlikely input a
   `potential concern` instead.
3. **Weigh the runtime evidence.** A pull request that links a staging URL or
   describes a manual test carries evidence. A static finding against that
   evidence needs a qualifier.
4. **Treat a repeated pattern as a convention.** A pattern in three or more
   places is a decision of the team.
5. **Read the existing comments first.** Do not report what a human reviewer
   already found.
6. **Leave migration code alone.** A fallback or a dual path inside a
   migration is deliberate.
7. **Apply the frontend standards.** `standards/frontend/components.md` states
   the Svelte 5 rune semantics, and `standards/frontend/css.md` states the
   self-contained color pair. Apply both before you report a frontend finding.

### A pull request without a task

A pull request that predates the flow carries no `tasks/<KEY>/`. Record the
outcome `not applicable — no task spec` for pass 3 and check the standards
only. Do not ask the author to write a spec for work that is already open.
