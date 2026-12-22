# Reproducing measured figures

The book distinguishes three kinds of number (Front Matter, §P.1.5 and §P.3.7):

1. **Measured**: from runs of this repository's harness, with the task set,
   run count, model and date stated. These must be reproducible from here.
2. **Illustrative** (marked †): composite cases, the fictional organisation of
   Part XIX, or the shape of an effect. Not reproduced.
3. **Sourced**: from a cited paper, report or specification.

Figures of the first kind that have not yet been regenerated on this
repository still carry a `[VERIFY: ...]` marker in the manuscript. Most need a
real model endpoint and a budget. The table
below is generated from `build/verify_inventory.tsv` in the book repository
(`python3 tools/verify_inventory.py --tsv build/verify_inventory.tsv`).

## Running against a real model

Any endpoint that accepts the chat-completions wire format of §9.4.2 works:

```
export OPENAI_API_KEY=...
python3 scripts/ch11_trace.py   --endpoint https://.../v1/chat/completions --model NAME --runs 20
python3 scripts/ch19_compare.py --endpoint https://.../v1/chat/completions --model NAME --n 20
```

`ch19_compare.py` at the defaults is 400 agent runs. Record the model
identifier exactly as the provider returns it, and the date; both go in the
table header (§19.6).

## Figures that need no model

Some measurements are of the code itself and run offline in seconds:

| Section | Script | What it reproduces |
|---|---|---|
| §5.1.2 | `scripts/ch05_formats.py` | five records rendered six ways and counted with a real tokenizer; the one script with a dependency (`pip install mistral-common==1.12.0`, which ships its vocabulary). `tests/test_ch05.py` holds the chapter's table to it when the package is installed and is skipped when it is not |
| §30.4.2 | `scripts/ch30_selection_timing.py` | lazy against naive greedy selection: calls, time, identical result |
| §39.3.4 | `scripts/ch39_storage.py` | bytes written by a 200-step run under each strategy; snapshot interval against replay time |
| §39.8 | `python3 -m unittest tests.test_ch39_mutations -v` | what the crash suite reports for each deliberately broken kernel |
| §40.4 | `scripts/ch40_starvation.py` | interactive wait, background turnaround and yields under seven scheduler configurations; 200 seeded workloads, about 80 s. `--yield-cost 0.25 --seeds 60` for the sensitivity quoted in the text |
| §40.6.1 | `scripts/ch40_restart.py` | nodes executed by each kind of restart of the fourteen-node triage graph |
| §42.2.1 | `scripts/ch42_lease.py` | spurious reclaims, steps redone and the stall after a crash, for four lease lengths, renewed between steps and by heartbeat; 40 seeded workloads per cell, a few minutes. `--stall-every` and `--stall-mean` set the process-freeze model the heartbeat columns assume |
| §42.5.1 | `scripts/ch42_estimator.py` | tokens held idle and tokens charged afterwards per call, for the request's cap and three rolling quantiles; the output-length distribution is the two constants at the top of the file |
| §42.6 | `scripts/ch42_idle.py` | bytes on disk per sleeping run (20,000 runs with a three-day timer each), by table, and the time of an empty sweep |
| §43.3.3 | `scripts/ch43_hedge.py` | the tail before and after hedging at p95, extra requests and extra tokens, for three kinds of call; the latency distributions are the three functions at the top of the file |
| §43.3.4 | `scripts/ch43_retry_storm.py` | load, completions and wasted work through a 90-second provider degradation under six policies for a refused request; 20 seeded days per row, about 25 s. The last row drives the real `ReliableGateway` and `TokenBucket` |
| §43.6 | `scripts/ch43_recover.py` | time for one invariant check, for folding a 604-event log, for `recover` after a truncated snapshot, and for the audit |
| §44.4 | `python3 -m unittest tests.test_ch44.Garbage -v` | the parser over the twenty-five malformed responses; the table of what §9.4.2's `decode` does with them is `test_what_chapter_9s_decode_does_with_the_same_corpus` |
| §44.5 | `python3 -m unittest tests.test_ch44.Properties -v` | 120 generated sequences against eight properties, the named counter-example, and what 200 sequences reach (steps, effects, crashes, parked, finished) |
| §44.5.1 | `scripts/ch44_mutants.py --runs 400` | ten defects put into the runtime one at a time: the generated sequence each is found on, the size it shrinks to, the property that fails; about two and a half minutes |
| §44.6.1 | `scripts/ch44_regressions.py` | the regression cases replayed against the runtime as it is (`--record` writes them again from scratch) |
| §44.9 | `scripts/ch44_suite.py` | every test sorted by what it did (built a store, called a model fake), with counts, shares and seconds |
| §25.2.5 | `python3 -m unittest tests.test_ch25 -v` | the server Chapter 25 prints, taken from the manuscript, run as a subprocess and held to the exchange of §25.2.4 (MCP revision 2026-07-28): discovery, a list, a call, a tool failure against a protocol failure, a request with no `_meta`, an unsupported version, a legacy `initialize` |
| §88.2, §88.5, §88.5.1, §88.5.2 | `frameworks/ch88_langgraph.py` (needs `pip install -r frameworks/requirements.txt`) | §88.2's refund graph on LangGraph 1.2.14 with a scripted model: the six checkpoints of one approved run and what is stored beside each; what happens when two nodes write one key, when the step limit is hit, when one node of a step fails, when a node interrupts twice; and what happens on going back to an answered approval, with and without an idempotency key. `tests/test_ch88.py` asserts all of it and is skipped when the packages are absent |
| §88.4 | `frameworks/ch88_workflows.py` | the same task on `llama-index-workflows` 2.25.0: asked before any refund, one refund after approval, none after a denial |
| §89.1.2, §89.1.3, §89.4.1 | `frameworks/ch89_sdks.py` (same requirements file) | on `openai-agents` 0.23.1 with a scripted `Model`: a tool built from a registry entry and asked of a policy, the SDK's own approval pause resumed from JSON, and an input guardrail that trips after the refund when it runs in parallel and before it when it blocks; on `semantic-kernel` 1.45.0, a function-invocation filter that blocks one call of two. `tests/test_ch89.py` |
| §10.4.2, §30.7.3, §72.2, §72.2.1 | `scripts/ch72_costs.py` | the cost of a run as it lengthens: uncached, cached, compacted two ways, with a broken prefix, with reasoning tokens. Arithmetic on the book's illustrative prices; `tests/test_arithmetic.py` holds every printed cell to it |
| §78.3.2, §78.3.4 | `scripts/ch78_blend.py` | the blended comparison of three ticket-handling designs and its sensitivity table, from the per-group figures the chapter states |
| Appendix B, §B.5 | `scripts/appB_one_run.py` | the ledger after a crash between a refund and its record, and how the resumed run ends; `tests/test_appB.py` holds the printed output to it |

Timings are from one machine and are quoted in the book with that machine
named; byte counts and call counts are exact and should reproduce anywhere.
The §40.4 table is a simulation in virtual time: its work is drawn from a
seeded distribution and its scheduler is the real one (`claim_next`,
`should_yield`, `yield_run`), so it reproduces to the last digit and says
nothing about any particular model's latency. The §42.2.1 table is the same
kind of thing: simulated work on the real store's claims, renewals and
fenced commits. The §42.5.1 table assumes a distribution of output lengths
and says so; measure your own before choosing the quantile.
The two §43.3 tables are simulations of the same kind, and each names what
it assumes: the provider in `ch43_retry_storm.py` refuses for free, which a
real one does not, so its first row is optimistic.
The §44.5.1 table depends on the generator's seed and weights, which are
in `fixtures/sim.py`; change either and the sequence numbers move, which is
why a test pins what the generator reaches. The §44.9 seconds are one
machine's; the counts and shares are exact.

## Before replacing a printed figure

- Quote the distribution over the stated number of runs, not one run.
- Replace the prose around it if the result differs. §19.8's point is that
  most changes do not produce a clean win; a result that contradicts the text
  changes the text, not the result.
- The fixture is smaller than the "40,000-line service" §11.4.1 describes.
  Either describe the fixture as it is, or grow it; do not keep both the
  description and the fixture's numbers.

## Status by chapter

<!-- status:start -->
127 measurement markers remain.

| Chapter | Markers | How to reproduce |
|---|---|---|
| 5. Tokens, Embeddings, and the Context Window | 1 | pending: code in `listings/`, experiment script not yet written |
| 6. Retrieval and Ranking, Minimally | 1 | pending: code in `listings/`, experiment script not yet written |
| 7. Decoding: Sampling, Logprobs, and Determinism | 1 | pending: code in `listings/`, experiment script not yet written |
| 9. Structured Output and Tool Calling at the Protocol Level | 1 | pending: code in `listings/`, experiment script not yet written |
| 10. The Inference Stack: A First Look | 1 | pending: code in `listings/`, experiment script not yet written |
| 11. The Minimal Agent: Building the Loop from Scratch | 1 | `scripts/ch11_trace.py --endpoint URL --model NAME --runs 20` |
| 12. Instructions: Prompting the Agent | 1 | pending: code in `listings/`, experiment script not yet written |
| 13. Reactive, Deliberative, and Hybrid Architectures | 1 | pending: code in `listings/`, experiment script not yet written |
| 14. ReAct and Its Descendants | 3 | pending: code in `listings/`, experiment script not yet written |
| 15. Planner–Executor Architectures | 1 | pending: code in `listings/`, experiment script not yet written |
| 16. Code as Action: Programmatic Agents | 1 | pending: code in `listings/`, experiment script not yet written |
| 17. Reflection and the Limits of Self-Correction | 1 | pending: code in `listings/`, experiment script not yet written |
| 19. Measuring an Agent: The Minimum Harness | 2 | `scripts/ch19_compare.py --endpoint URL --model NAME` for §19.6; add `--variant planner` for §19.8 |
| 20. What a Tool Really Is | 1 | pending: code in `listings/`, experiment script not yet written |
| 21. Designing Tool Schemas, Interfaces, and Output Contracts | 3 | pending: code in `listings/`, experiment script not yet written |
| 22. Tool Selection, Routing, and Composition at Scale | 6 | pending: code in `listings/`, experiment script not yet written |
| 26. The Memory Problem | 1 | pending: code in `listings/`, experiment script not yet written |
| 27. Short-Term and Conversational Memory | 2 | pending: code in `listings/`, experiment script not yet written |
| 28. Long-Term Memory: Episodic, Semantic, Procedural | 1 | pending: code in `listings/`, experiment script not yet written |
| 29. Memory Lifecycle and Evaluation | 1 | pending: code in `listings/`, experiment script not yet written |
| 30. Context Engineering | 5 | pending: code in `listings/`, experiment script not yet written |
| 31. Context Failure Modes | 2 | pending: code in `listings/`, experiment script not yet written |
| 32. Decomposition and Hierarchical Planning | 2 | pending: code in `listings/`, experiment script not yet written |
| 33. Search for Agents: Trees, Graphs, Beam, Monte Carlo | 3 | pending: code in `listings/`, experiment script not yet written |
| 36. Reasoning Techniques and What They Buy | 8 | pending: code in `listings/`, experiment script not yet written |
| 37. Verification and Critique | 4 | pending: code in `listings/`, experiment script not yet written |
| 41. Concurrency, Parallelism, and Cancellation | 1 | pending: code in `listings/`, experiment script not yet written |
| 42. Queues, Backpressure, Rate Limits, and Distribution | 1 | pending: code in `listings/`, experiment script not yet written |
| 45. Storage Substrates: Vectors, Keyword, Graph, Relational | 1 | pending: code in `listings/`, experiment script not yet written |
| 46. The Knowledge Pipeline: Ingestion, Sync, and Permissions | 1 | pending: code in `listings/`, experiment script not yet written |
| 47. Retrieval Fundamentals for Agent Builders | 2 | pending: code in `listings/`, experiment script not yet written |
| 48. From RAG to Agentic Retrieval | 6 | pending: code in `listings/`, experiment script not yet written |
| 49. Multi-Hop, Iterative, and Verified Retrieval | 4 | pending: code in `listings/`, experiment script not yet written |
| 50. Grounding, Attribution, and Hallucination Control | 3 | pending: code in `listings/`, experiment script not yet written |
| 51. Why Coding Agents Are Different | 1 | pending: code in `listings/`, experiment script not yet written |
| 52. Understanding a Repository | 3 | pending: code in `listings/`, experiment script not yet written |
| 53. The Edit–Build–Test–Debug Loop | 1 | pending: code in `listings/`, experiment script not yet written |
| 54. Long-Horizon Coding: Patches, Review, CI, and Git | 1 | pending: code in `listings/`, experiment script not yet written |
| 55. Computer Use I: Observation, Grounding, and Action | 2 | pending: code in `listings/`, experiment script not yet written |
| 56. Computer Use II: Reliability, Recovery, and Security | 3 | pending: code in `listings/`, experiment script not yet written |
| 57. When Multiple Agents Are Justified | 3 | pending: code in `listings/`, experiment script not yet written |
| 58. Coordination Architectures | 4 | pending: code in `listings/`, experiment script not yet written |
| 59. Communication, Protocols, and Shared State | 2 | pending: code in `listings/`, experiment script not yet written |
| 60. Multi-Agent Failure Modes and Fault Tolerance | 2 | pending: code in `listings/`, experiment script not yet written |
| 62. Prompt Injection | 2 | pending: code in `listings/`, experiment script not yet written |
| 63. Excessive Agency, Exfiltration, and Poisoning | 1 | pending: code in `listings/`, experiment script not yet written |
| 64. Sandboxing, Isolation, and Secrets | 2 | pending: code in `listings/`, experiment script not yet written |
| 68. Building an Evaluation Harness | 1 | pending: code in `listings/`, experiment script not yet written |
| 69. Judges: LLM and Human | 1 | pending: code in `listings/`, experiment script not yet written |
| 72. Token Economics and Cost Models | 1 | pending: code in `listings/`, experiment script not yet written |
| 73. Latency Engineering | 6 | pending: code in `listings/`, experiment script not yet written |
| 74. Running Models Yourself | 4 | pending: code in `listings/`, experiment script not yet written |
| 78. Customer Support Agent | 2 | pending: code in `listings/`, experiment script not yet written |
| 79. Coding Agent | 2 | pending: code in `listings/`, experiment script not yet written |
| 80. Research Agent | 1 | pending: code in `listings/`, experiment script not yet written |
| 83. Enterprise Knowledge Agent | 1 | pending: code in `listings/`, experiment script not yet written |
| 85. Browser Automation at Scale | 2 | pending: code in `listings/`, experiment script not yet written |
| 87. What Frameworks Abstract | 1 | pending: code in `listings/`, experiment script not yet written |
| 89. Agent SDKs and Vendor Patterns | 1 | pending: code in `listings/`, experiment script not yet written |
| 98. The Agent Kernel | 1 | pending: code in `listings/`, experiment script not yet written |
| 99. The Tool Plane | 1 | pending: code in `listings/`, experiment script not yet written |
| 100. The Memory and Retrieval Plane | 1 | pending: code in `listings/`, experiment script not yet written |
<!-- status:end -->
