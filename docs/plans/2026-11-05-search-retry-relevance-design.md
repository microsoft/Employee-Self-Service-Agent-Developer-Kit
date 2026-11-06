# Design: Fix ambiguous search-retry trigger in ESS IT agent instructions

## Problem

Transcript diagnostics (via `tools/ESS-Diagnostics-Skills`) on three
single-turn transcripts — `child_transcript_963e4fe4` (order keyboard/mouse),
`child_transcript_f5224a67` (provide device logs to IT), and
`child_transcript_8480d48e` (request a SAW device) — each showed the same
pattern: `UniversalSearchTool` returned a non-empty but topically off-target
result set, no on-point internal article was ever retrieved (KB0058355
"MyOrder," a device-log collection procedure, and the SharePoint
"How-to-request-a-SAW" page respectively), and the agent answered after a
single search attempt with no retry or rephrase.

The agent's embedded system prompt (read directly from each transcript's
`TranscriptTrace`/`CapiClient` event) contains a persistence/retry rule in
two places:

- `GLOBAL_RULES` §3.2: "do not stop at the unsuccessful or incomplete
  result... persist by refining or rephrasing the query... The limit for
  unsuccessful or incomplete search attempts is three."
- Agent-specific instructions: "If nothing relevant comes back, retry once
  with only the user's own words."

Both read naturally as "retry only if **zero** results come back," not "if
results came back but none are relevant." Since each transcript's search
returned a non-empty (5–15 result) set, the model treated the search as
complete and never retried, even though none of the results addressed the
user's actual question. The two rules also disagree on retry count (three
vs. one).

## Scope

This design addresses only the retry/rephrase ambiguity (gap #1 across all
three transcripts). It explicitly excludes the separate
Technical_Support_Workflow context-gathering compliance gap found in
`child_transcript_f5224a67` (mandatory `ITHD-Context-Gatherer` /
`Device-List` / `Get-Outages-Queries-Only` calls skipped) — that is a
distinct, higher-priority defect to be addressed separately.

## Approaches considered

- **A — Minimal patch:** reword only the trigger phrase and merge the two
  retry counts. Lowest risk, but gives the model no guidance on *how* to
  rephrase a failed query.
- **B — Trigger + strategy, no examples (chosen):** adds a relevance test,
  one merged attempt cap, and generic rephrase strategies (broaden/narrow,
  synonym, drop narrative framing). Generalizes across failure patterns
  without hardcoding any of the three observed queries.
- **C — Full worked-example version:** same as B plus inline before/after
  examples from the three transcripts. More concrete, but costs more of the
  instructions' character budget and risks the model pattern-matching to the
  literal examples instead of generalizing.

**Chosen: Approach B.**

## Design

Replace `GLOBAL_RULES` §3.2 and the agent-specific "retry once" bullet with
a single consolidated rule (802 characters):

> **SEARCH TOOLS — Relevance Check and Retry**
> 3.2 A search call is only "complete" once at least one returned result
> actually engages with the specific subject of the request — not merely a
> shared generic or category term. Before answering from search output,
> check this for every result. If none pass, treat the search as incomplete
> (not satisfied), and retry by rephrasing: broaden or narrow the subject
> term, try a synonym, or drop any scenario/narrative framing and search
> just the core subject noun — keep to the user's own wording where
> possible, and do not add unrelated context. Make at most two retries
> (three attempts total) before concluding nothing relevant is available;
> only then tell the user what could not be found. A non-empty but
> off-topic result set is not a reason to stop early.

This single block replaces both prior locations so there is one source of
truth for the retry policy instead of two instructions that could drift or
disagree (as the "three" vs. "retry once" split already had).

Key properties:
- **Relevance test is loose/general** (per request), not an algorithmic
  keyword-overlap rule — left as a judgment call so it generalizes across
  domains (procurement, troubleshooting, access requests) rather than
  encoding one heuristic that may itself miss cases.
- **Retry count reconciled** to "three attempts total" (matching
  `GLOBAL_RULES`' original cap, the larger of the two prior numbers).
- **Rephrase strategies are generic**, not tied to any of the three observed
  queries, so the instruction remains reusable rather than overfit.
- Explicitly states that a non-empty but off-topic result set does not
  satisfy the search — directly closing the ambiguity that caused all three
  observed failures.

## Testing / validation

Since this is an instructions-text change (not code), validation is by
re-running the same three transcripts' queries (or equivalent new ones)
against the agent once the instructions are updated, and confirming via the
`ESS-Diagnostics-Skills` diagnostic walkthrough that CHECK-003 (Search Result
Topical Relevance) now shows evidence of a retry/rephrase attempt when the
first search returns only off-topic results.
