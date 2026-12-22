# Artificial Intelligence Agents: companion repository

Code for *Artificial Intelligence Agents* (Volume I: Foundations and
Construction; Volume II: Production, Platform, and Research). The book prints the parts worth reading; this repository holds the
rest, the fixtures every measurement ran against, and the tests that keep the
two in step.

Standard library only. Python 3.11 or later, as in the book. Everything
except Chapter 41's stage also runs on 3.10, where that stage's tests are
skipped (it uses `asyncio.TaskGroup` and `except*`). No network is needed to
run the tests; a model endpoint is needed only to reproduce measured figures.
One script is the exception to "standard library only": `scripts/ch05_formats.py`
counts tokens, which needs a tokenizer, and says which package to install.

```
python3 -m unittest discover -s . -p 'test_*.py' -t .
```

## Layout

| Path | What it is | Book |
|---|---|---|
| `agentplatform/` | Part XIX's platform, one package per plane (`sdk`, `gateway`, `tools`, `memory`, `security`, `kernel`, `observe`, `api`, `deploy`), built on `ref/`; needs Python 3.11, and Node with `tsc` for the edge's test | Chapters 96 to 104 |
| `ref/model.py` | the adapter, `complete()`, routing, an HTTP transport; `parse_model_output` and the `Total` adapter, which turn anything an endpoint can return into a completion or one typed failure | §9.4.2, §44.4 |
| `ref/tools.py` | tool registry and dispatcher | §11.2.3 |
| `ref/agent_v1.py` | the naive loop, exactly as printed | §11.2.5 |
| `ref/trace.py` | the span schema | §11.3 |
| `ref/agent.py` | the hardened loop: budgets, loop detection, structured errors, `finish`, overflow guard, tracing | §11.6 |
| `ref/plan.py`, `ref/executor.py` | plan representation, sequential executor, replan triggers | §15.2 to §15.4 |
| `ref/planner.py` | the planner-executor agent, same interface as `Agent` | Chapter 15, §19.8 |
| `ref/machine.py` | the same agent as an explicit state machine, with approval, backoff, suspension and replay | Chapter 18 |
| `ref/context.py` | the context assembler: budgets, lazy greedy selection, compression, prefix watcher, seven segments for the Chapter 11 agent | Chapter 30 |
| `ref/taskgraph.py` | the task graph, the plan verifier and its structural checks, the four planning-failure detectors, the hierarchical planner | Chapter 32 |
| `ref/graph.py` | executing a task graph: running one node, the expression walker behind `done_when`, the ready-set loop, declared loops with guards and progress, mutations, reconciliation of nodes in flight, content keys and reuse, the tick executor and its pool | Chapter 40 |
| `ref/graphrun.py` | a graph run made durable: the graph tables, commit before start, the worker loop, child runs with delegated capability, the artifact and effect indexes | §40.5, §40.6 |
| `ref/scheduler.py` | when a worker gives a run back: preemption and the fairness quantum (the queue order is in `store.py`'s claim) | §40.4 |
| `ref/concurrency.py` | what runs together and what cancellation may promise: independence and waves, the step executor on `asyncio`, cancel scopes and the shielded commit, copy-on-write branches and their merge, the speculation rule, and `ParallelKernel`, which puts the step executor under Chapter 39's kernel | Chapter 41 |
| `ref/queues.py` | many runs at once: the worker loop and one claim, the heartbeat, classes and the per-tenant concurrency cap, the dead-letter queue and replay, the token bucket with reserve and settle, a shared quota with tenant floors, the output estimator, timers and the sweep, health signals, the degradation ladder and the admission controller | Chapter 42 |
| `ref/reliability.py` | the reliability layer, as three wrappers around the durable runtime: the tool plane's one retry loop with its breaker and bulkhead, the gateway that makes a run wait for a failing provider, and the step boundary (invariants, the budget hierarchy, the mode, out-of-ideas); with the retry budget, hedging, repair from the log and quarantine, the degradation controller, escalation with a deadline, and wasted spend | Chapter 43, §24.2.2 |
| `ref/contract.py` | a tool's schema and its handler held to each other: argument generators from a schema, the validator the tool plane uses, a signature check that calls nothing | §44.3 |
| `ref/proptest.py` | property testing in under a hundred lines: an example is a list of integers, `forall`, and a shrinker that runs to a fixed point | §44.5 |
| `ref/regress.py` | a failed run as a test: record a run's log as a case, replay it against the runtime as it is now, and a verdict | §44.6.1 |
| `ref/durable.py` | the durable kernel: durable and ephemeral state, the effect ledger, `step_and_emit` and the reducer, resumption and reconciliation, migrations, the kill switch | Chapter 39 |
| `ref/store.py` | the state store on SQLite: the printed schema, the fenced transaction, claims and leases | §38.5, §39.3.3, §39.7 |
| `ref/crashtest.py` | the failure-injection test as printed, and its helpers; kill at the n-th boundary, crash twice | §39.8 |
| `ref/harness.py` | the minimum honest harness | Chapter 19 |
| `ref/table.py` | the §19.6 report format | §19.6 |
| `ref/fakes.py` | scripted and policy-driven fake models in the provider wire format; `Recorder` and `ReplayTransport` for recorded responses, keyed by prompt hash and checked against the model they were recorded on | used by all tests; §44.4 |
| `fixtures/orders_service/` | the codebase the Chapter 11 and 19 agents investigate, with its planted defect and traps | §11.4, §19.2 |
| `fixtures/codebase_tools.py` | `list_dir`, `read_file`, `search`, with switches for the tool-design fixes | §1.5.1, §9.5.3, §11.4.2, §11.6.3 |
| `fixtures/support_desk.py` | a far side with effects: five tools covering every branch of effect reconciliation | §39.4, §39.8 |
| `fixtures/migration.py` | the running example of Chapters 32 and 40: a billing migration with nine tools, a far side that counts every write and can be made slow or made to fail, a scripted planner model that can make each of §32.7's mistakes, and the run-time expansion of §40.3 | §32.4.2, §32.7, Chapter 40 |
| `fixtures/repair.py` | the repair loop of Figure 40.2: a repository whose failing-test count follows a script | §40.2 |
| `fixtures/triage.py` | a fourteen-node support-triage graph of pure tools and one effect, for restarts | §40.6.1 |
| `fixtures/workbench.py` | tools with the shapes Chapter 41 cares about: timed reads, writes on named resources, a search that writes into the shared context, a tool that cannot be interrupted | Chapter 41 |
| `fixtures/flaky.py` | failures on demand: a tool plane and a gateway that fail, lose a response or refuse on a script, and three scripted agents (one that hits a wall three ways, one that asks a person, one that reads what it is told about the run); `Unreliable`, a far side that fails and stalls at a stated rate from a seed | Chapter 43, §44.7 |
| `fixtures/sim.py` | a run with everything that can happen to it, driven by a list of integers: transitions, a model told what to say (half of it wrong), tool and provider faults, crashes at durable boundaries, timers, cancellation and a person's replies, with eight properties checked after every event | §44.5 |
| `fixtures/all_tools.py` | every tool in every fixture, for tests that hold all of them to one rule | §44.3 |
| `fixtures/malformed/` | twenty-five responses that are not completions, one per shape | §44.4 |
| `fixtures/regressions/` | one case per defect that was found by a run going wrong | §44.6.1 |
| `fixtures/checkpoints/` | one saved state per schema version, for the migration test | §39.6 |
| `fixtures/policies.py` | deterministic model "brains" for tests | |
| `tasks/codebase.py` | the ten tasks of §19.2 | §19.2 |
| `scripts/` | reproduce printed traces and tables, offline or against an endpoint (`ch11_trace.py`, `ch19_compare.py`, `ch30_selection_timing.py`, `ch39_storage.py`, `ch40_starvation.py`, `ch40_restart.py`, `ch42_lease.py`, `ch42_idle.py`, `ch42_estimator.py`, `ch43_hedge.py`, `ch43_retry_storm.py`, `ch43_recover.py`, `ch44_mutants.py`, `ch44_regressions.py`, `ch44_suite.py`), and `appB_one_run.py`, the one run Appendix B prints: a refund, a killed process, a second worker | |
| `listings/` | every code block in the book, extracted, with `MANIFEST.tsv` | all |
| `tests/` | behaviour tests, and a test that printed code and repository agree; `tests/golden/` holds the rendered tool block of every registry and a token baseline (`UPDATE_GOLDEN=1` rewrites them) | |

The modules in `ref/` use the book's flat imports (`from model import ...`), so
`ref/` goes first on `sys.path`. One consequence: `ref/trace.py` shadows the
standard library's `trace` module inside this process. (`ref/scheduler.py`
is named that way so as not to shadow the standard library's `sched`.)

## The contract with the book

`tests/test_listings.py` parses every listing named in it straight from the
manuscript and requires each printed function, class and capitalised
constant to appear in `ref/` with an identical syntax tree (docstrings and
comments excepted). A class may have more in the repository than in print,
never something different. Where the book prints only a signature, with `...`
for a body, the signature is what is compared; where it prints one method on
its own, or one class constant, some class in the module must have it in that form. When
the book or the code changes, that test says which one drifted.

`tests/test_ch39_mutations.py` is the same idea pointed at the tests: it breaks
the durable kernel five ways and requires the crash suite to notice each.

`tests/test_ch40_durable.py` kills a graph run at each of its three durable
boundaries on every tick, lets whatever had been sent land on the far side,
resumes under a second worker, and compares what the far side saw with a
clean run.

`tests/test_ch42.py` runs real worker threads over one store: two workers, six runs and two tenants to completion; a run that cannot afford its turn giving its worker back; a poison run and a run whose state will not load going to the dead-letter queue without taking a worker with them.

`tests/test_ch43.py` breaks things on purpose: a far side that fails, loses responses and refuses on a script; a provider that is down for ten minutes; a snapshot cut short, a log with a bad tail, a log with no healthy prefix. It also runs Chapter 39's crash suite with every reliability wrapper in place.

`tests/test_ch44.py` is the chapter on testing, as tests: a table over one tool handler; the context assembler's guarantees; every tool's schema held to its handler in both directions; the parser over the malformed corpus, and what the runtime does with an answer it cannot use, including what the run is charged for it; recorded responses that refuse to serve a prompt nobody recorded; generated sequences of everything that can happen to a run, held to eight properties after every event, with the one counter-example they found kept as a named test and the generator's reach pinned; the regression cases, and one of them shown to fail when its defect is put back; forty seeded runs over a far side that fails one call in five; and a token baseline that trips when a prompt grows. Most of the tests printed in Chapter 44 are compared with this file by the listing contract.

`tests/test_appB.py` runs Appendix B's script and compares what it prints with what the appendix prints.

`frameworks/` is the one directory that is not the book's own code. Chapters 88 and 89 make claims about LangGraph, LangChain, LlamaIndex Workflows, the OpenAI Agents SDK and Semantic Kernel; `frameworks/requirements.txt` pins the versions those claims were checked against, the scripts beside it run the chapters' examples on them with scripted models, and `tests/test_ch88.py` and `tests/test_ch89.py` assert what the chapters say they do. Without those packages installed the test is skipped and nothing else is affected.

`tests/test_ch25.py` has no reference module behind it: it takes the MCP server that Chapter 25 prints out of the manuscript, runs it as a subprocess and talks to it over stdio. `tests/test_ch05.py` holds §5.1.2's table of token counts to `scripts/ch05_formats.py`, when the tokenizer that script needs is installed.

`tests/test_ch41.py` runs Chapter 39's crash suite again with the parallel
kernel in place of the sequential one, and requires the same task to end in
the same state with the same effects under both.

`tools/extract_listings.py` (in the book repository) extracts all 842 code
blocks and checks that every Python block compiles, either as written or, for
the 10 deliberate excerpts, once the elided parts are filled in.

## Stages

The reference implementation is extended, never rewritten (§11.7). Present:

- [x] Chapter 9: model interface
- [x] Chapter 11: naive and hardened loop, trace
- [x] Chapter 15: planner-executor
- [x] Chapter 18: state machine
- [x] Chapter 19: harness and task set
- [x] Chapter 30: context assembler (wired into `machine.LocalContext`)
- [x] Chapter 32: task graph, plan verification, hierarchical planner
- [x] Chapter 39: durable kernel, store, crash suite and its mutation tests
- [x] Chapter 40: graph execution, loops, dynamic graphs, the scheduler, child runs, durable graph runs and their crash suite, restart
- [x] Chapter 41: waves and the step executor, cancellation (scopes, the shielded commit, durable cancel requests that reach child runs), branches and merge, the parallel kernel under the Chapter 39 crash suite
- [x] Chapter 42: workers over the durable store (classes, tenant caps, heartbeat, clean shutdown, poison runs), dead letters and replay, token buckets and the shared quota, timers, admission and the degradation ladder
- [x] Chapter 43: one retry layer and a retry budget, hedging, breakers the model can see, bulkheads, the gateway that waits, the budget hierarchy with durable grants, invariants and repair from the log, the degradation controller and read-only runs, escalation with a deadline; Chapter 39's crash suite passing with all of it wrapped around the kernel
- [x] Chapter 44: schema contracts and the validating tool plane, total decoding and the malformed corpus, recorded-response replay, property tests with shrinking over the durable runtime, mutants, regression cases from run logs, a far side that fails at a rate, golden tool blocks and a token baseline
- [ ] Part XIX: the platform

Stages not yet here have their printed code in `listings/`.

## Reproducing the book's figures

See `REPRODUCING.md`. In short: figures marked † in the book are
illustrative and are not reproduced. Figures presented as measurements carry
their model, hardware, date and run count. The local measurements (Llama 3.2,
Qwen3 and nomic-embed-text through Ollama on an RTX 3060 Laptop GPU) were
produced by the kits in `local/` (`batch1.py` to `batch4.py`); their raw
results are in `local/results/`, and `local/README_PC.md` explains how to
run them on your own machine.

## Copyright

Copyright (c) 2027 Laxmen Murali. All rights reserved. Readers of the book
may download and run this code to follow its examples and reproduce its
measurements; see `LICENSE` for the terms.
