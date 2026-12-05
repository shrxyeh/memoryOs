# Verifying and recovering a correction

The chosen path is a follow-up user update, followed by the applicable review
when MemoryOS requests one. A correction passes only when a current read in a
fresh process returns the paragraph preference and the responder uses it. A
completed job, submitted decision, or history entry does not establish recall.

## What happened in the recorded run

All five tasks eventually passed on December 5, 2026. The original failed
correction and intermediate holds are preserved in
[results.json](../evidence/results.json), alongside the final successful read.

| Step | Observed outcome |
| --- | --- |
| Exact paragraph correction | Job completed with zero new memories; current retrieval still returned bullets. The paragraph assertion failed. |
| Clearer ongoing preference | One candidate buffered; retrieval returned an unavailable hold and a `restate_source` review. |
| Offered `restate` action | `resolved: false`, `next_step: add_memory`; a further user statement was required. |
| New replacement statement | Job created one record; the first current read was still unavailable, with no review card. |
| Later fresh-session read | At `2026-12-05T17:59:24Z`, current retrieval returned the paragraph record with `memory_visibility: null`; the responder generated a paragraph. |

History also recorded supersession of the bullet-point memory, but only the last
current read established successful correction. No dashboard resolution was
needed. These are observed beta outcomes; another run may require a different
offered decision or take a different amount of time.

## Run or resume individual steps

From the repository root, using the same configured synthetic owner:

```bash
python3 -m atlas_agent check
python3 -m atlas_agent save bullets
# Use the job_id returned by admission:
python3 -m atlas_agent job JOB_ID --wait
python3 -m atlas_agent --output evidence/live-initial.json recall --expect bullets

python3 -m atlas_agent save paragraph
python3 -m atlas_agent job CORRECTION_JOB_ID --wait
python3 -m atlas_agent --output evidence/live-corrected.json recall --expect paragraph
```

Replace the uppercase placeholders with actual returned IDs. Commands print
JSON and return nonzero when their verification or decision is not complete.
The `--expect` argument is an assertion after generation, never a format hint.

The first-pass `verify` command retries empty or processing reads at most six
times, two seconds apart, after job completion. An ordinary `recall` makes one
request. If a read is still held, retain its evidence and try a later current
read; never use an earlier client copy as the current preference. Missing review
cards do not cancel a visibility hold.

## Follow an offered source review

In our run, the original exact correction did not apply. This separate statement
made the ongoing preference explicit:

```bash
python3 -m atlas_agent save paragraph --restate
python3 -m atlas_agent job RESTATEMENT_JOB_ID --wait
python3 -m atlas_agent recall --expect paragraph
```

`--restate` sends “For all future Project Atlas status updates, I prefer a short
paragraph.” It is a new user statement with a separate receipt, not a retry of
the original request. Use it when that statement represents the intended change.

If retrieval returns a current source-review card offering `restate`, use its
exact ID and opaque version:

```bash
python3 -m atlas_agent review REVIEW_ID REVIEW_VERSION restate
# Continue only when the returned next_step is add_memory:
python3 -m atlas_agent save paragraph --after-review
python3 -m atlas_agent job REVIEWED_JOB_ID --wait
python3 -m atlas_agent --output evidence/live-reviewed.json recall --expect paragraph
```

In the observed run, `review` returned `resolved: false` and exit status 1. This
meant the review required another save, not that a corrected preference was
already available. `--after-review` sends “I want to replace my saved preference
for Project Atlas status updates. For project Atlas, use a short paragraph.”
This is conversational replacement wording, not the optional typed preference
replacement API. The review action itself is bound to the returned version.

If the final read is held, keep the job and review evidence and retrieve again
later. Do not repeat new statements or change identities to bypass a hold.
Only use actions actually offered by the current card; after a stale-version
refusal, retrieve the current state before making another decision.

## Other decisions

If retrieval returns a clarification instead, read its question and options,
then submit the actual chosen option:

```bash
python3 -m atlas_agent clarify CLARIFICATION_ID YOUR_CHOICE
python3 -m atlas_agent recall --expect paragraph
```

`YOUR_CHOICE` must be an offered `A`, `B`, `both`, or `neither`. Do not select one
by position without inspecting it. A resolved decision still needs current-read
verification. The CLI supports clarification and versioned source-review
endpoints; other review types require their documented workflow or the dashboard
**Conflicts** tab. If no applicable resolution is available, record the card and
blocked step rather than inventing an operation.

## Receipts and reruns

Keep one complete experiment per owner/run pair. After correction, the current
preference should be a paragraph: rerunning the whole experiment cannot recreate
the earlier bullet-point state. For an independent experiment, deliberately
choose a new synthetic `MEMORYOS_TEST_OWNER` and `MEMORYOS_RUN_ID` in `.env`.
For an unfinished job or held read, resume the existing experiment instead.

Before a write, the CLI saves its operation in `.local/RUN_ID/`. If admission
times out, a retry of the same `save` reuses that request and idempotency key.
A known receipt is reused locally without another write. A changed payload
cannot silently reuse an existing operation. Preserve these files: server-side
idempotency retention is finite and does not provide permanent deduplication.
The CLI is intended for one operator, not concurrent writes to one receipt.

The client follows the dedicated [job contract](https://docs.memoryo.dev/api-reference/jobs):
`failed` can be a retry-waiting state. The PowerShell sample on the
[add page](https://docs.memoryo.dev/api-reference/add) stops on `failed`; the
client deliberately follows the dedicated contract instead. Polling is bounded
verification work and should stay outside production live replies.

Raw `evidence/live*.json` files are ignored by Git. Before sharing a report,
review synthetic content, cards, and diagnostics; automatic redaction removes
known credentials but cannot establish that arbitrary text contains no personal
data. The public `results.json` retains relevant outcomes and identifiers while
omitting verbose internal diagnostics. Keep `.env`, local receipts, and the
original hiring brief private.

Reference: [conflict handling](https://docs.memoryo.dev/concepts/conflict-handling),
[source reviews](https://docs.memoryo.dev/api-reference/source-reviews),
[clarifications](https://docs.memoryo.dev/api-reference/clarifications), and
[visibility](https://docs.memoryo.dev/concepts/degradation).
