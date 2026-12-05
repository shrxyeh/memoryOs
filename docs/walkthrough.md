# Walking through the Atlas demo

Use this as preparation, then explain the code in your own words. The most useful
demonstration is a short run with the evidence open beside the implementation.

## A five-minute tour

1. **Explain the boundary.** The project facts are synthetic constants. MemoryOS
   supplies the user's saved format. A deterministic mock makes it clear whether
   the retrieved preference affected the reply; it avoids unrelated LLM variance.
2. **Show the write.** `cli.save` records the user statement and stable request key
   before sending it. `client.add` authenticates with a workspace key. Admission
   returns a job ID, not a promise that extraction succeeded.
3. **Show the job.** `wait_for_job` polls that exact ID with a finite budget. The
   dedicated docs say `failed` may still be waiting for a worker retry. Even
   `completed` does not prove a preference is active or visible.
4. **Show the fresh read.** `verify` starts a separate process for `recall`.
   `answer_question` receives only the owner, current question, and client.
   It has no earlier chat transcript or expected style. Follow its
   `retrieve → gate → generate` trace and inspect the returned memory IDs/content.
5. **Show the change.** The follow-up statement requests a short paragraph.
   Explain the actual observed result: applied, held for review, or blocked.
   Never substitute a successful job for evidence that the new format was recalled.
6. **Show a failure.** Run `fallback`. The processing case includes an otherwise
   usable bullet preference, yet the responder does not use it. Explain why a
   timeout cannot authorize using an old cached preference either.

## Questions to be comfortable answering

**Why REST instead of the SDK?**
The small standard-library client makes the request and response boundaries
visible and needs no install. A larger application could use the SDK for typed
models and async integration. Here, response validation and polling are explicit.

**Does the code just choose the expected answer?**
No. `--expect` is checked after the response. It is not passed to the responder.
Only an accepted, recognized current preference can select the output style.
The tests cover a deliberately wrong expectation.

**Why not retry every failed request?**
A lost write response may still correspond to an accepted job. Reusing the same
request/key or an existing receipt prevents an accidental second operation.
Reads can be retried when appropriate; writes need their identity preserved.

**What happens if the service needs a decision?**
The answer stops. A returned A/B clarification can be shown and answered with
the CLI's `clarify` command. Other review types use their documented workflow.
The client never invents a choice or strips version/authority checks to force a pass.

**What would change for production?**
Map authenticated users to stable IDs server-side. Authorize project access,
use an explicit scope contract where needed, persist completed turns, and send
them through a durable background worker. Add observability and choose latency
budgets from measurements. Do not poll extraction inside ordinary live replies.
If using an LLM, construct its prompt only after the same visibility gate.

**What does this demo not prove?**
Offline tests do not prove hosted service behavior. The mock is not a general
language interpreter. A successful Atlas run does not establish multi-project
isolation, latency guarantees, or perfect contradiction detection.

**What AI assistance was used?**
State the actual tools and tasks: Codex helped with documentation research,
implementation, tests, and draft explanations. Explain which parts you have
personally run and reviewed. Do not claim a review you have not done.
