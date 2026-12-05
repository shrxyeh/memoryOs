# Atlas memory demo

A Python CLI that saves an Atlas update-format preference to MemoryOS, retrieves
it in a fresh process, and verifies a later correction. The responder is a
deterministic mock. Project status comes from fixed synthetic facts; its format
comes from the retrieved preference.

**Observed on December 5, 2026: all five assessment tasks pass.** Tasks 1–4 use
the live API; Task 5 uses labelled failure simulations. Correction required the
offered source-review flow and a later successful read. The original failed
attempt and intermediate holds remain in [results.json](evidence/results.json).
**47 local tests pass** ([output](evidence/tests.txt)).

## Setup and local checks

Requires Python 3.11+. Developed and tested with **Python 3.14.4**, using the
documented **REST `/v1` API**. No SDK or third-party dependencies are installed;
the CLI makes no LLM calls.

From the repository directory:

```bash
python3 -m unittest discover -s tests -v
python3 -m atlas_agent --output evidence/simulated.json fallback
```

These checks need no API key or external requests. One test runs a local HTTP
contract fixture. Local tests establish client behavior, not hosted-service
success; the [simulated output](evidence/simulated.json) is labelled separately.

## Configure live access

Create a test workspace and API key in the [dashboard](https://app.memoryo.dev).
Copy the template, then edit `.env` locally:

```bash
cp .env.example .env
```

| Variable | Purpose / default |
| --- | --- |
| `MEMORYOS_API_KEY` | Required workspace key with memory read/write access |
| `MEMORYOS_API_URL` | `https://api.memoryo.dev`, without `/v1` |
| `MEMORYOS_TEST_OWNER` | Stable synthetic user; `atlas_test_user_01` |
| `MEMORYOS_RUN_ID` | Experiment ID; `atlas-assignment-01` |
| `MEMORYOS_REQUEST_TIMEOUT` | Socket timeout; `5` seconds |
| `MEMORYOS_JOB_TIMEOUT` | Verification polling budget; `120` seconds |

Shell values take precedence over `.env`. Use only synthetic data. `.env` and
local receipts are ignored by Git; never publish credentials or the hiring brief.

## Verify the integration

```bash
python3 -m atlas_agent --output evidence/live.json verify
```

The runner authenticates, saves the bullet-point preference, polls its original
job, and recalls it in a new Python process. It then submits the exact paragraph
correction and repeats polling and fresh-session recall with the same owner.
No earlier transcript or retrieved context enters the responder. `--expect`
checks the result after generation; it cannot choose the response format.

The first-pass runner can stop with a failed assertion or a required review.
Our five-pass result includes **manual recovery**, not one uninterrupted run.
Follow [the recovery guide](docs/recovery.md) for individual commands, review
decisions, saved receipts, and rerun rules. Use a fresh synthetic owner/run pair
for an independent experiment; resume existing jobs and holds without changing
identity or resubmitting the same statement as a new operation.

## Behavior and limits

The handler checks `memory_visibility` before using records, then checks scope
and unresolved choices. Held context, clarification, passthrough, missing memory,
ambiguous format, and API errors produce a short fallback without generation.
It never substitutes old cached memory or treats review previews as facts.

Job completion alone does not prove recall. Verification may retry processing or
empty reads up to six times; ordinary `recall` makes one bounded request. In
production, persist completed turns and enqueue ingestion reliably outside live
replies. Handle corrections before the next dependent response. Retrieval still
adds network time, so measure it and set an appropriate deadline.

The mock recognizes a deliberately narrow set of Atlas format statements; it
is not a general preference parser. Project names in prose do not enforce scope.
Production project isolation needs the optional
[scoped-preference contract](https://docs.memoryo.dev/guides/scoped-preferences)
and application authorization. This CLI assumes one operator.

The [status grid](evidence/status.txt), [observed results](evidence/results.json),
and [walkthrough](docs/walkthrough.md) connect the claims to evidence. Raw
`evidence/live*.json` files remain ignored; inspect and sanitize them before
sharing. Automated redaction does not replace that review.

Contracts used: [add](https://docs.memoryo.dev/api-reference/add),
[jobs](https://docs.memoryo.dev/api-reference/jobs),
[retrieve](https://docs.memoryo.dev/api-reference/retrieve),
[conflicts](https://docs.memoryo.dev/concepts/conflict-handling), and
[visibility](https://docs.memoryo.dev/concepts/degradation).

AI assistance: Codex helped research the documentation, implement the REST
integration, and review tests and written explanations. The responder uses no LLM.
