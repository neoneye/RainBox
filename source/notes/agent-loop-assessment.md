# As a loop for running AI agents

A candid assessment of the supervisor layer as the basis for an AI-agent system.

## What's right (OS-level)

- **Process isolation per agent.** Most agent frameworks are in-process Python — one tool hang or OOM and the whole supervisor goes. This design doesn't have that failure class.
- **Watchdog + `SIGKILL`** is the correct shape for LLM workloads where infinite loops and stuck subprocess tools are real concerns.
- **Low idle footprint** — `select` blocks in the kernel until the next deadline or socket event, and the supervisor only spawns agents when work appears. Inbox discovery is poll-based, so an idle supervisor still wakes on a timer; it backs that off to `IDLE_TICK_TIMEOUT` (5 s) when there are no live agents or pending work, keeping at-rest CPU minimal. (A `LISTEN/NOTIFY` wakeup on the inbox — as chat already uses — would take it to truly zero; see follow-ups.)
- **Small surface area** — POSIX primitives, no workflow framework, the whole thing is readable end-to-end.

## What's right (runtime layer)

- **Real persistence.** Inbox + journal in Postgres means agent state survives crashes, supervisor restarts, and machine reboots. That's the difference between "demo" and "could actually run a workload." `take_item` being atomic is the load-bearing detail: a crash leaves a durable `processing` row until the supervisor transitions it to `failed`, never a lost item.
- **Schema-enforced state machine.** The journal `state` column is constrained at the schema level (`CHECK (state IN (...))`) and at the Python level (`Literal["processing","completed","failed","stopped"]`). That's a real type-safe lifecycle, not just a convention.
- **Operator interface.** The webapp + Flask-Admin lets a human inspect tables and enqueue work without restarting the supervisor. The difference between "I can run this" and "I can operate this."
- **Type-checked.** Annotations throughout + `pyrightconfig.json` means a static check catches schema/code drift early.

## What's still missing

1. **A role with no class is a stub, not an error.** `StructuredChatAgent`, `UnstructuredChatAgent`, the `edit_document*` agents, `MCPAgent`, `KanbanWorkerAgent` and the assistant make real provider-backed LLM calls when configured. A role absent from `AGENT_CLASS_PATHS` falls back to `ModelGroupAgent`, whose `handle()` resolves its real model-group candidates and then sleeps a second — deliberately functional, so binding can be verified without an LLM, but silent about the fact that nothing is actually running.
2. **Heartbeat detects liveness, not semantic progress.** The background thread keeps a process alive during long model calls, but it also keeps heartbeating if `handle()` is deadlocked while the process itself remains healthy. Per-call model timeouts are the primary bound for that case; the supervisor watchdog covers process or status-channel failure.
3. **Retry / backoff policy.** The journal *can* hold `failed` rows (and `handle()` exceptions now produce them), but nothing reads them. A real system needs "if `failed` and attempts < N, re-enqueue with attempts+1 and an exponential delay."
4. **Bidirectional protocol post-config.** The agent reads its inbox directly from Postgres and doesn't react to anything the supervisor sends after the initial config message. Cancellation therefore goes through the database too — `journal.stop_requested_at`, polled by the worker's `StopWatch` (the direct-chat Stop button; the assistant has its own `assistant_control` rows) — and live steering of the other agents still has no channel.
5. **Routing is one hop to a fixed address.** `return_to_agent_uuid` names a single successor, chosen when the work is dispatched rather than from what came back. Real workflows need fanout (one role feeds many), fanin (many feed one), conditional routing (route on result content), and stop conditions.

## Where it sits in the landscape

- **vs LangGraph / CrewAI / AutoGen:** the inverse — those handle DAG + LLM, this handles OS isolation + durability. They compose: each spawned process here could host one LangGraph graph.
- **vs Celery:** Celery has queue + retries + result store + workflow chaining. This now has all four (inbox + on-demand spawn + journal + the routing producer), in a few hundred lines and a single Postgres database instead of a Redis/RabbitMQ broker.
- **vs Temporal:** same shape (durable workflow state, signals, history, replay) at a much smaller scale. Temporal's "history is the source of truth" is exactly what the journal table is here — just without the distributed-system machinery.

## One-line judgement

This behaves like a multi-agent system: durable, type-checked, observable through Flask-Admin, with end-to-end lineage carried in each routed payload, real structured LLM calls behind the chat agents and the assistant's ReAct loop, a live group-chat UI over SSE, and a single Ctrl-C-stoppable entrypoint. What's left to make it useful for broader LLM workloads is semantic-progress detection beyond liveness heartbeats, a retry/backoff policy for `failed` rows, and a routing topology richer than one successor.

## Where to go from here

Four paths, depending on what you want to learn or use:

- **Path A — Multi-agent workflows on the journal.** The assistant is one agent looping over its own actions; the journal can carry work between *several* agents, and nothing currently does. A worked example — a producer role whose result is reviewed by a second role, which either accepts or sends it back — would exercise the routing pass, the lineage payload, and the model-group binding that are already built and currently only used one hop at a time.
- **Path B — Conditional routing and feedback loops.** Today the successor is one address fixed at dispatch time. The architectural leap is making it conditional on the result: `{"verdict": "approved"}` → terminate; `{"verdict": "rework", "feedback": "..."}` → enqueue back to the producer with the feedback in the payload. That is an actual agentic loop rather than a linear assembly line. Needs: termination conditions (max iterations) and cycle detection.
- **Path C — Survivability.** Retry/backoff for `failed` rows (attempts column, exponential backoff), cancellation protocol over the socket (the supervisor can ask an agent to abort a specific journal_id), recovery on supervisor restart (resume `processing` rows from where you left off). Pure systems work, no API keys required.
- **Path D — Operator tools.** Dashboard view in the webapp showing live work (counts per role, in-flight items, throughput); manual "re-route this row" / "cancel this row" buttons in Flask-Admin.

**Recommended order: A → B.** A puts a second agent on the journal path the assistant already uses, and exposes gaps you'd otherwise design for hypothetically. B is where this stops being a linear workflow runtime and becomes a fully agentic system — the conditional loop is the conceptual centerpiece of the genre (LangGraph, CrewAI, AutoGen all converge on this). C and D are valuable but secondary; do them when the workload starts demanding them, not before.
