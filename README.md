# Atlas memory demo

A Python CLI for cross-session Atlas preferences. A deterministic mock formats
synthetic project facts as bullets or a paragraph according to retrieved memory.

**Recorded run: December 5, 2026.** Setup, save, and fresh-session recall worked.
The first paragraph-correction read failed; source-review recovery and a later
read succeeded. Failures and recovery remain in [results.json](evidence/results.json).

## Submission form results

The form has nine rows, broader than the original five-task brief. The recorded
five-task summary includes eventual recovery; it does not mean nine form rows
passed or that the first correction read succeeded.

| Form row | Status | Observed coverage |
| --- | --- | --- |
| Setup and access | Passed | Authenticated live retrieval; runtime/interface recorded. |
| Save and original-job processing | Passed | Original job completed and returned one created memory ID. |
| Fresh-conversation recall | Passed | New process, zero transcript messages, retrieval before bullet response. |
| Correction and first subsequent read | Failed | Exact correction created no memory; first read still returned bullets. Later review/restatement recovered paragraph recall. |
| Project separation and switching | Not attempted | Only Atlas was exercised live; no second project or switching test. |
| Competing sources and review handling | Not attempted | Competing service writers/authority were not tested. The single-writer source-review flow was exercised successfully during recovery. |
| Pending-state and failure handling | Passed | Live unavailable holds stopped generation; timeout/unreachable cases were explicitly simulated. |
| Replay or stale replacement, where supported | Not attempted | No live server replay or stale target/version refusal test. Local idempotency checks are not evidence of those server behaviors. |
| Source/history tracing | Passed | Job, memory and source-event IDs recorded; history shows supersession and replacement creation. |

Evidence: `initial_save`, `correction_attempts` and `history_diagnostics` in
[results.json](evidence/results.json), plus [simulated failures](evidence/simulated.json).

## Setup

Requires Python 3.11+. Runtime used: **Python 3.14.4**. Integration: **REST `/v1`**,
with no SDK, third-party dependencies, or LLM calls from this CLI.

Create a workspace/key in the [dashboard](https://app.memoryo.dev).
From the repository root, copy the template and edit `.env`:

```bash
cp .env.example .env
```

| Environment variable | Purpose |
| --- | --- |
| `MEMORYOS_API_KEY` | Required workspace key with memory read/write access |
| `MEMORYOS_API_URL` | API root, without `/v1` |
| `MEMORYOS_TEST_OWNER` | Stable synthetic user ID |
| `MEMORYOS_RUN_ID` | Experiment ID |
| `MEMORYOS_REQUEST_TIMEOUT` | Socket timeout in seconds |
| `MEMORYOS_JOB_TIMEOUT` | Verification polling budget in seconds |

Shell values take precedence over `.env`. Keep credentials and local receipts
private. Use synthetic data only.

## Run

```bash
# No key or network required; injected failures are labelled simulated.
python3 -m atlas_agent --output evidence/simulated.json fallback

# Live integration; writes two synthetic preference statements.
python3 -m atlas_agent --output evidence/live.json verify
```

`verify` authenticates, saves the bullet preference, polls its job, and recalls
it in a new Python process. Correction repeats this with the same owner. No
previous transcript or retrieved context enters the responder; `--expect` only
checks output. JSON records statuses, identifiers, context, and replies.

The first-pass runner can stop on an unmet assertion or required review. Our
result includes recovery below. Incomplete verification/decisions return nonzero.

## Resume and resolve a correction

To run individual steps, replace placeholders with returned job IDs:

```bash
python3 -m atlas_agent save bullets
python3 -m atlas_agent job JOB_ID --wait
python3 -m atlas_agent recall --expect bullets
python3 -m atlas_agent save paragraph
python3 -m atlas_agent job CORRECTION_JOB_ID --wait
python3 -m atlas_agent recall --expect paragraph
```

The exact correction created no memory. Clearer wording then produced a buffered
candidate, unavailable hold, and source-review card:

```bash
python3 -m atlas_agent save paragraph --restate
python3 -m atlas_agent job RESTATEMENT_JOB_ID --wait
python3 -m atlas_agent recall --expect paragraph
```

Only when the current card offers `restate`, submit its exact ID and version:

```bash
python3 -m atlas_agent review REVIEW_ID REVIEW_VERSION restate
# Continue only if next_step is add_memory:
python3 -m atlas_agent save paragraph --after-review
python3 -m atlas_agent job REVIEWED_JOB_ID --wait
python3 -m atlas_agent recall --expect paragraph
```

`restate` returned `resolved: false` (exit status 1). The new statement created
a record; recall was initially held, then passed. These flags send separate user
statements with separate receipts, not typed-preference replacement operations.

For a returned clarification, inspect its options, then run:

```bash
python3 -m atlas_agent clarify CLARIFICATION_ID YOUR_CHOICE
python3 -m atlas_agent recall --expect paragraph
```

Use an offered `A`, `B`, `both`, or `neither`. Other review types need their
documented workflow or dashboard Conflicts tab. Record an unresolved step.

## Verification boundaries

The handler checks `memory_visibility` before using records, then scope and
unresolved choices. Holds, clarification, missing context, ambiguous formats,
and API errors produce a fallback; cached memories and review previews cannot
substitute for current context. The mock supports limited Atlas format wording.

Job completion alone does not establish recall. Verification retries processing
or empty reads up to six times; ordinary recall makes one request. In production,
persist completed turns and enqueue ingestion outside live replies. Handle
corrections before dependent answers. Retrieval still adds network latency.

Resume timed-out jobs using their original IDs. Saved operations in `.local/`
retain request keys; known receipts are reused without another write. Server
idempotency retention is finite. Keep one experiment per owner/run pair; choose
a fresh pair for an independent experiment, never to bypass an unresolved hold.

Evidence: [live results](evidence/results.json) and labelled
[simulations](evidence/simulated.json). Inspect raw logs before sharing.
Contracts: [add](https://docs.memoryo.dev/api-reference/add),
[jobs](https://docs.memoryo.dev/api-reference/jobs),
[retrieve](https://docs.memoryo.dev/api-reference/retrieve),
[conflicts](https://docs.memoryo.dev/concepts/conflict-handling), and
[visibility](https://docs.memoryo.dev/concepts/degradation).

AI assistance: Codex helped research the docs, implement the integration, and
review tests and written explanations. The responder itself uses no LLM.
