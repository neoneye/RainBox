# Adaptive WBS Execution, Compatibility-Driven Workers, and Empirical Calibration

**Status:** Blocked on the planner gate. Proposed architecture / Engineering RFC — version 3.2, RainBox integration baseline

**Architecture checked against:** repository implementation on 2026-12-06. WBS components described below are proposed, not implemented.

**Planner gate: not passed.** Runtime work is blocked on the screening in [2026-12-06-flat-plan-vs-react.md](2026-12-06-flat-plan-vs-react.md). The RFC's central assumption is that the model writes a plan that code can execute, and that this beats a step-by-step loop. Eight configurations were run on gemma4:e4b-mlx, on 2026-12-06 and 2026-12-07, and none passed. Correct answers out of 14, plan arm against the minimal ReAct loop: 2/6, 9/13, 9/14, 10/14, 12/14, 9/14, 12/14. The loop has answered all 14 in five straight runs. The plan arm stopped at 12, with failures that move between cases. Once both arms had the same reads, the plan arm was not clearly faster except on a single read. Plans work only where every dependent argument can only be a reference: a uuid or a diary citation, never a date. A copy costs no call, a choice one call per step, and derive never ran. Four more cases, aimed at the traps the harness had set, went the other way: plan 8 of 8, loop 6 of 8. The loop answered a two-part request early. Across all eleven cases both arms are at 20 of 22, with different failure modes. An eighth configuration let the day read take a literal date: the plan invented dates for dependent days and fell to 7 of 22 against the loop's 15, so it was reverted. On this model the flat plan is about as correct as the loop, and not clearly faster. Two samples per case don't separate a change from run-to-run spread.

---

## 1. Executive Summary

RainBox should add adaptive, objective-driven execution above its existing process supervisor and PostgreSQL inbox/journal runtime. The current ReAct assistant remains the interactive entry point and experimental baseline while WBS execution is introduced incrementally.

Instead of repeatedly asking an LLM to decide what action to take next, RainBox maintains an explicit, versioned strategy represented by a work breakdown structure (WBS).

An event-driven, deterministic coordinator selects compatible workers, dispatches bounded work through RainBox's existing inboxes, and accepts structured results into a persistent workbench. Workers remain supervised child processes; they do not poll a new shared queue or run inside the Flask/supervisor process.

The initial strategy is treated as a hypothesis about how an objective can be satisfied.

Execution tests this hypothesis against reality. When assumptions are contradicted, prerequisites are discovered, or the strategy proves insufficient, RainBox creates a revised strategy.

Discrepancies between predicted and observed outcomes become calibration data. This data may subsequently improve planning, worker selection, resource estimation, and the system's empirical understanding of its own capabilities.

The architecture is based on five fundamental ideas:

- **Compatibility-driven execution:** workers contribute to pending work according to their capabilities rather than relying on an LLM to orchestrate every operation.
- **Adaptive work decomposition:** the WBS can be refined during execution without necessarily changing the overall strategy.
- **Versioned strategies:** the system can change its approach when execution contradicts its expectations.
- **Hypothesis-driven planning:** predictions are explicitly recorded before outcomes become known.
- **Empirical calibration:** execution experience informs future planning and execution.

All modes admitted to the new WBS subsystem, including its fast path, use the same workbench, operation contracts, and resource accounting. Existing assistant turns, direct chat, kanban execution, cron, and housekeeping keep their current behavior unless explicitly adapted. A shared substrate does not require migrating every RainBox activity into a WBS job.

The initial implementation should remain deliberately small.

The architectural advantages must be demonstrated through continuous benchmarking against the existing ReAct implementation.

Version 3.2 maps the version 3.1 contracts to RainBox's actual runtime. It preserves the planning design while making integration, recovery, authorization, and rollout boundaries explicit.

---

## 2. Motivation and Architectural Hypotheses

### 2.1 Limitations of the Existing ReAct Architecture

RainBox already externalizes action dispatch, capability policy, traces, model selection, write intents, and operator controls. The remaining hypothesis concerns the assistant model's responsibility for selecting each next action and maintaining task strategy. This proposal does not introduce deterministic enforcement or durable execution records for the first time.

The conventional ReAct loop combines multiple responsibilities within a single reasoning process:

- Understanding the objective.
- Maintaining awareness of previous actions.
- Determining what information is missing.
- Selecting tools.
- Executing actions.
- Interpreting observations.
- Revising the approach.
- Determining when the objective has been satisfied.

This architecture is flexible, but it places considerable cognitive demands on the underlying model.

As the number of available capabilities increases, the LLM must reason over a larger action space.

As execution progresses, the conversation history grows, making it increasingly difficult to maintain a coherent understanding of the overall strategy.

Context compaction may reduce token consumption but can also remove information that remains strategically important.

These limitations are particularly relevant when using smaller local models or executing objectives that span extended periods.

RainBox should externalize responsibilities that can be represented as structured state or implemented through deterministic software.

### 2.2 Lessons from PlanExe

PlanExe generates comprehensive plans through a predetermined directed acyclic graph (DAG).

This architecture provides:

- Predictable execution.
- Reproducibility.
- Clearly defined responsibilities.
- Explicit dependencies.
- Consistent output structure.

However, its execution topology cannot currently be modified while a plan is being generated.

A node may discover that an earlier assumption was incorrect or that the overall approach is inadequate, but the remaining execution pipeline is still predetermined.

The limitation is not inherent to DAGs as mathematical structures. It is a consequence of committing to a fixed execution topology before execution begins.

RainBox should take a different approach.

Rather than executing a predetermined DAG, RainBox maintains an evolving WBS representing its current understanding of the work required to satisfy an objective.

The WBS can evolve as execution produces new information.

| Property | PlanExe generation pipeline | Proposed RainBox WBS execution |
|---|---|---|
| Execution structure | Fixed DAG | Evolving WBS |
| Workflow | Predetermined | Discovered during execution |
| Strategy | Embedded in pipeline | Explicit and versioned |
| Unexpected discoveries | Consumed by existing nodes | May introduce new work packages |
| Self-correction | Within predefined stages | Across the execution strategy |
| Task discovery | Before execution | Before and during execution |
| Calibration | Primarily offline evaluation | Structured execution observations |

RainBox may use dependency relationships, readiness conditions, and provenance graphs internally.

However, these must not become an immutable global execution topology.

### 2.3 Architectural Hypotheses

The proposed architecture is itself a collection of hypotheses.

| Hypothesis | Evaluation method |
|---|---|
| Externalizing strategy reduces context requirements | Compare token consumption against ReAct |
| Compatibility routing reduces tool-selection errors | Measure routing and completion accuracy |
| Versioned strategies improve recovery | Controlled fault-injection experiments |
| Narrow workers improve small-model performance | Compare identical models across architectures |
| Persistent state improves resumability | Interrupt and resume active jobs |
| Explicit predictions produce useful calibration data | Evaluate prediction quality on held-out executions |
| Planning overhead is justified | Measure total cost per satisfied objective |
| Unified workbench execution avoids unnecessary architectural duplication | Compare execution paths and operational complexity |

The architecture should be revised when these hypotheses are contradicted.

RainBox's development should follow the same empirical methodology that RainBox is intended to apply to its own objectives.

---

## 3. Architecture and Responsibility Boundaries

The proposed subsystem separates three logical responsibility planes within RainBox's existing runtime. These are not three new services or independent process supervisors.

### 3.1 Control Plane

The control plane consists primarily of deterministic software. Process lifecycle and result transport remain in `source/core.py`; job orchestration belongs in a new coordinator role and its database helpers. No planner, tool call, or blocking job loop runs in the supervisor's selector loop.

Responsibilities include:

- Job lifecycle management.
- Workbench management.
- Fast-path work package synthesis.
- Work package validation.
- Runtime input resolution.
- Compatibility matching.
- Readiness evaluation.
- Scheduling.
- Work package claiming.
- Strategy activation.
- WBS refinement activation.
- Resource accounting.
- Permission enforcement.
- Artifact registration.
- Processing structured execution signals.
- Environment fact promotion and invalidation.
- Suspension and resumption.
- Termination.
- Execution history.

The control plane must not require an LLM to determine ordinary state transitions.

It reacts to structured state and declared observations.

It does not attempt to independently interpret arbitrary natural-language evidence.

### 3.2 Execution Plane

The execution plane contains components that perform work.

Initially, three primary reasoning responsibilities are sufficient.

| Responsibility | Purpose |
|---|---|
| Planning | Create or revise the strategy and WBS |
| Execution | Perform bounded work packages |
| Evaluation | Validate artifacts and assess objective satisfaction |

These responsibilities do not require a separate role for every operation. Each executable role still uses RainBox's child-process lifecycle; a role can implement several operation contracts, and a model slot is a configuration binding rather than another process.

Planning produces structured proposals that the harness validates and activates.

Execution and evaluation operate through registered workers receiving compatible packages selected and reserved by the coordinator. Worker-start validation converts that reservation into an active attempt; workers do not choose arbitrary pending work.

In particular, artifact validation and objective evaluation are ordinary typed work packages. They are not invoked through a separate evaluator side-channel.

Workers may be implemented using:

- Deterministic Python functions.
- Database queries.
- Statistical models.
- Local LLMs.
- Cloud LLMs.
- External tools and services.
- Bounded local ReAct loops.

A worker is a capability-bearing component, not necessarily an LLM. Deterministic functions and database queries run inside a registered `Agent` child; reasoning workers reuse `ModelGroupAgent` or `StructuredLLMAgent` and the existing provider/model-group machinery.

### 3.3 Learning Plane

The learning plane operates independently of active job execution.

Responsibilities include:

- Analyzing predictions and observations.
- Measuring calibration.
- Evaluating worker competence.
- Identifying recurring failure patterns.
- Improving resource estimates.
- Generating benchmark reports.
- Preparing potential training datasets.
- Producing empirical priors for future planning.

Learning-plane operations should not introduce unnecessary latency into ordinary user requests.

### 3.4 Architecture Overview

```mermaid
flowchart TD
    U[Experiment or assistant admission] --> I[Existing Inbox]
    I --> S[Existing supervisor]
    S -->|Spawn on demand| C[WBS coordinator child]
    C <-->|Guarded transitions| B[WBS job and workbench tables]
    C -->|Reserve and enqueue| I
    S -->|Spawn selected role| W[WBS worker or reasoner child]
    W -->|Bounded work| A[Guarded capabilities and model groups]
    W -->|Result| J[Existing Journal]
    C -->|Invocation complete| J
    J -->|Return routing| S
    S -->|Coordinator wake| I
    C -->|Progress and delivery| D[Flask views and chat SSE]
    B -->|Historical records| L[Background analysis]
    L -->|Validated priors| B
```

This shows the proposed domain layer attached to existing runtime components. The supervisor manages processes and transports completion; the coordinator chooses work and activates validated state. Planning and evaluation run as typed reasoner invocations. Fast-path synthesis happens in coordinator code. Waiting, failure, and completion are durable job states, not dedicated processes.

The harness owns orchestration.

The planner proposes strategies.

Workers perform transformations.

Evaluation workers produce assessments.

The learning plane analyzes historical execution data.

Fast-path requests enter the same workbench as planned requests. They do not use a separate execution engine.

No centralized LLM needs to continuously select the next operation.

### 3.5 Mapping to the Existing RainBox Runtime

Paths in this RFC are relative to the repository root. Existing behavior is grounded in the implementation; design notes provide supporting context and may lag behind code.

| Concern | Existing implementation | WBS integration |
|---|---|---|
| Process ownership | `source/main.py`, `source/core.py` | Keep launcher, `posix_spawn`, socketpair/JSONL status, watchdog, and one live child per role |
| Dispatch and completion | `source/db/queue.py`, `source/agents/base.py` | Reuse `Inbox`, `Journal`, `Agent.run()`, and dispatcher-authored `return_to_agent_uuid` |
| Role registration | `source/agents/config.py` | Register new roles with stable UUIDs and lazy `AGENT_CLASS_PATHS`; no model-invented roles |
| Model selection | `source/agents/model_groups.py`, `source/providers/` | Reuse model bindings, priority fallback, structured output, deadlines, and attempt capture |
| Action policy | `Capability`, `CAPABILITIES`, and dispatch in `source/agents/assistant.py` | Add versioned operation schemas around selected capabilities; preserve effective settings, validation, and gates |
| Writes | `source/agents/assistant_writes.py`, `AssistantWriteIntent` | Preserve preview, payload hash, confirmation, undo, and stale-input checks; explicit WBS integration before enabling writes |
| Persistence | `source/db/models.py`, `source/db/__init__.py` | Add WBS models and helpers to the existing Flask-SQLAlchemy/PostgreSQL application |
| Interactive trace | `AssistantRun`, `AssistantStep`, `source/webapp/assistant_views.py` | Keep the initiating turn's trace and link it to a longer-lived WBS job |
| Call accounting | `source/llm/activity.py`, `LlmCall`, `/activity` | Reuse per-call records and add job/attempt correlation rather than counting a second copy of each call |
| Kanban | `source/db/kanban.py`, `source/tools/kanban_dispatcher.py`, `source/tools/kanban_runner.py` | Optional task/job links and progress projection; retain board authority and claim semantics |
| Background work | `source/agents/housekeeping.py`, `source/db/cron.py` | Reuse bounded background scheduling conventions; keep analysis off the interactive critical path |
| UI updates | `source/db/chat.py`, `source/webapp/chat_api.py`, existing SSE | Extend server-rendered Flask/Jinja inspection and notifications; no browser polling or new frontend framework |
| Configuration | `source/db/settings.py` | Code-owned, initially disabled admission setting and explicit execution budgets |

The new workbench is a domain model above `Inbox`/`Journal`, just as assistant and housekeeping records already sit above that transport. It is not a replacement message broker, supervisor, or general workflow framework.

### 3.6 Coordinator and Worker Roles

Proposed module and role names below are implementation targets, not existing APIs:

| Proposed component | Responsibility |
|---|---|
| `source/wbs/contracts.py` and `source/wbs/operations.py` | Typed proposals/results, versioned schemas, compatibility metadata, and capability adapters |
| `source/wbs/coordinator.py` | Deterministic readiness, input binding, proposal validation, selection, and transitions |
| `source/db/wbs.py` | Transactional state changes, reservations, accepted results, recovery, and events |
| `source/agents/wbs_coordinator.py` — role `wbs_coordinator` | Short `Agent.handle()` invocations; `uses_model_group = False` |
| `source/agents/wbs_worker.py` — role `wbs_worker` | Bounded deterministic operation adapters; `uses_model_group = False` |
| `source/agents/wbs_reasoner.py` — role `wbs_reasoner` | Planning, bounded semantic work, and evaluation with typed results and separately attributable model calls |

Start with these few roles; add specialists only when isolation, capabilities, or measured resource contention justify them. Register roles through `agent_config` and `AGENT_CLASS_PATHS`, with `requires_structured_output` where appropriate. Define any new model-slot fallback chain explicitly using existing resolution helpers; new `wbs.*` slots do not automatically inherit `assistant.default`.

The coordinator handles an admission, completion, control, or recovery event, persists a bounded transition, dispatches eligible work, and returns. It never waits inside `handle()` for a worker or human response. Its process drains the inbox and exits when idle. A waiting job is database state, not a sleeping agent.

One live process per role remains the scheduling constraint. Different jobs can have pending work, but attempts sent to the same worker role execute serially. A model's presence in a group is not proof of provider availability; use bounded dispatch/fallback and explicit waiting/failure outcomes. Initially allow one active attempt per job and avoid unbounded reservations across jobs sharing a local model runtime.

### 3.7 Queue Protocol and Result Acceptance

For each ready package, the coordinator records the chosen role, exact resolved input snapshot, operation/schema versions, current job state version, and a unique attempt UUID. It enqueues only trusted references, for example:

```json
{
  "source": "wbs",
  "job_uuid": "<job UUID>",
  "attempt_uuid": "<attempt UUID>",
  "work_package_revision_uuid": "<revision UUID>",
  "return_to_agent_uuid": "<wbs_coordinator role UUID>"
}
```

This is a new domain payload carried by the existing queue. The worker loads the recorded contract and inputs, atomically verifies that it owns a current, unstarted reservation, associates its `journal_id`, then executes. It checkpoints the typed result and staged artifact references on the attempt before returning to `Agent.run()` for journal settlement. A duplicate delivery must not run the operation again. Planner output never supplies an executable role UUID or return address.

`Agent.run()` preserves the return address as `result._routing`. The supervisor currently forwards completed and failed journal rows in an envelope containing `from`, `from_journal_id`, `state`, `input`, and `result`. The coordinator checks that envelope against the expected attempt, role, journal, and package revision before accepting it. It atomically records acceptance, publishes validated output slots, appends an event, and advances job state. Repeated notifications return the already-recorded decision.

Queue completion and work completion are separate: a `completed` journal means `handle()` returned, even if its domain result says `failed_permanent` or `waiting_for_user`. A failed journal may carry only an exception; map that to a recorded attempt failure without inventing domain evidence. Workers may stage immutable output artifacts, but only coordinator acceptance makes them authoritative inputs for downstream work.

### 3.8 Transaction and Recovery Requirements

Sequential execution does not eliminate crash windows. The current `db.enqueue()` and `db.mark_routed()` each commit; `core.py` calls them separately. A crash between routing enqueue and `mark_routed` can redeliver the same result. `take_item()` also relies on one consumer per role rather than providing a general multi-consumer locking protocol.

Before Phase 1 claims durable execution, implement these specific additions:

1. **Atomic admission and dispatch.** Persist job changes, an attempt reservation, and its `Inbox` row in one transaction. Add a transaction-aware queue helper or stage the inbox row through `db/wbs.py`; composing helpers that commit independently is insufficient.
2. **Duplicate suppression.** Use unique attempt identities and guarded start/accept transitions. A terminal attempt cannot execute or publish twice, including after a routing crash.
3. **Restart reconciliation.** Extend startup recovery to WBS attempts and journals, including attempts interrupted before their journal link was written. Reconcile stored attempt IDs against inbox/journal payloads. Recover coordinator transitions too, and wake nonterminal jobs that have no pending dispatch. The existing startup sweep covers assistant runs and housekeeping, not arbitrary WBS work.
4. **Missing terminal notifications.** Current `fetch_unrouted_terminal()` excludes `stopped`; `Agent.run()` can write it after `TurnStopped`. Supervisor kill recovery can also produce a failure result without `_routing`. A small bounded reconciliation hook must find these attempt outcomes and enqueue coordinator wakes. Alternatively extend transport routing deliberately with regression coverage; do not assume every terminal path already returns to the coordinator.
5. **Unknown side effects.** If a worker dies after an effect but before recording its result, reconcile or require review before retrying. An idempotency key is effective only when the operation enforces it. The initial operation allowlist is read-only.
6. **Current-state checks.** Stop, redirect, confirmation, and late results must be checked against the current job/package version, even before parallel WBS execution exists. Use guarded database updates or row locks, not a process-local flag.

Recovery hooks in `core.py` perform bounded bookkeeping and enqueue wakes; actual job scheduling remains in the coordinator child. A committed result whose notification was lost must be accepted without rerunning its operation. A missing result must not be interpreted as success.

### 3.9 Relationship to Kanban and Assistant Turns

Kanban already provides task leases, authority-aware worker operations, and an event trail. It does not provide immutable strategy snapshots, typed artifact bindings, objective revisions, or versioned execution attempts. Keep it as the human coordination surface, with an optional link from a card to a WBS job. Its mutable card description and column are not authoritative WBS state.

Import a selected card's request and acceptance criteria as a snapshot. Later card edits require an explicit objective update; moving a card to Done is not proof of WBS objective satisfaction. If a kanban-launched job holds a task lease, use the existing claim/renew/release protocol and preserve unverified-worker review behavior. Do not copy lease fields into a competing kanban implementation or let a coordinator bypass `kanban_dispatch` authority checks. Claim expiry is not a WBS fencing token.

`AssistantRun` currently represents one bounded `AssistantAgent.handle()` invocation and requires a room. A WBS job can outlive that turn, wait for input, and resume through several inbox/journal items. Store optional initiating run, room, message, and kanban task references on the job; do not stretch one assistant run into a permanent job or reuse its status constraint for WBS states.

Initially admit jobs through an explicit experiment entry point. Later add an assistant capability that creates or resumes a job and returns its identity. Register only the assistant as the chat responder for that flow; adding the coordinator as another room responder would execute the request twice. Direct-chat rooms and existing standalone agents remain outside WBS admission.

### 3.10 Source References and Integration Limits

Supporting notes: [supervisor](../supervisor-design.md), [assistant](../assistant-design.md), [kanban](../kanban-design.md), [data model](../data-model.md), [housekeeping](../housekeeping-design.md), [settings](../settings-design.md), [model providers](../llm-providers.md), and [chat frontend rules](../chat-frontend-rules.md).

Two details in older supervisor documentation no longer describe the code: current `core.py` routes by the dynamic return address without a static `next` fallback, and `Agent.run()` can now write `stopped`. This RFC uses the current implementation for both behaviors.

The policy boundaries above are application-level controls. Agents currently share a local OS/database trust domain; process isolation makes agents killable but does not itself isolate filesystem or database permissions. Stronger isolation and authenticated remote control are separate changes, not properties supplied by WBS schemas.

---

## 4. Objectives and the Shared Workbench

### 4.1 Objective

An objective represents what the user wants to accomplish.

It is independent of the current strategy.

```yaml
objective_id: OBJ001

user_request: >
  Investigate the cause of the failed service without
  modifying the production environment.

desired_outcome: >
  A supported explanation of the service failure.

constraints:
  - production_environment_read_only

acceptance_criteria:
  - Relevant evidence is identified.
  - Candidate explanations are evaluated.
  - Verified facts are distinguished from hypotheses.
  - Remaining uncertainties are stated.
  - An investigation report is delivered.
```

A strategy revision must not silently redefine the objective to make execution easier.

If the user changes the requirements, the objective itself may need to be versioned.

Objective revision is distinct from revising the strategy used to satisfy an unchanged objective.

### 4.2 Shared Workbench

The workbench is the authoritative coordination mechanism for active WBS jobs. It is persisted in the existing application database; `Inbox` transports invocations and `Journal` records their lifecycle. Neither a journal result nor a kanban column replaces the workbench's job state.

It contains or references:

- Objectives and acceptance criteria.
- Execution modes.
- Active strategies.
- WBS snapshots.
- Pending work packages.
- Resolved and unresolved inputs.
- Assumptions and hypotheses.
- Environment facts.
- Evidence.
- Artifacts.
- Execution attempts.
- Validation results.
- Resource consumption.
- Replanning signals.
- Suspension conditions.

WBS execution workers do not explicitly invoke other workers. This restriction applies to the new protocol, not to every existing RainBox subsystem. The coordinator is the sole dispatcher for a WBS job.

Instead, a worker processes a compatible work package and publishes a structured result.

Publishing that result may satisfy readiness conditions for other work packages.

The scheduler then identifies the next actionable work.

### 4.3 Core Invariants

RainBox should enforce the following:

1. Every WBS execution attempt belongs to a persistent job and a registered work package; legacy RainBox runs remain valid without these references.
2. An objective cannot be silently changed by a strategy revision.
3. An unplanned job uses the reserved strategy version `0`, representing harness-synthesized work rather than an LLM-generated strategy.
4. A planned job has exactly one authoritative strategy version, starting at version `1`.
5. Exactly one WBS snapshot is authoritative for the active strategy version.
6. Work package revisions and historical predictions are immutable.
7. Execution history is append-only under normal operation.
8. Only the harness may activate strategies and change authoritative execution state.
9. Workers cannot grant themselves additional permissions.
10. Untrusted artifacts cannot acquire control-plane authority.
11. Proposed environment facts cannot become verified solely through worker assertion.
12. Resource consumption persists across retries, refinements, escalation, and strategy revisions.
13. Objective satisfaction is distinct from completion of planned work packages.
14. Runtime binding failures must produce explicit diagnostic states rather than silent blocking.
15. Attempt dispatch and state transitions are transactional; duplicate queue deliveries cannot repeat an accepted operation or result.
16. Queue status, worker outcome, artifact acceptance, and objective satisfaction remain distinct.

Strategy version `0` is an execution convention, not a substantive planning hypothesis. It provides consistent bookkeeping for jobs that do not initially require an explicit strategy.

---

## 5. Typed Work Packages and Worker Compatibility

### 5.1 Registered Operations

A deterministic worker cannot reliably execute arbitrary natural-language instructions.

RainBox must distinguish between:

- The category of work being performed.
- The concrete registered operation.
- Machine-readable parameters.
- Natural-language instructions for reasoning workers.

The initial registry should adapt a small read-only subset of the existing `CAPABILITIES` registry, such as `workspace_read_command`, `find_uuid`, and `kanban_read`. Their current argument validation and `{ok, text, data}` observations are useful starting points, but are not yet versioned input/output contracts. Each adapter must add explicit schemas and retain the original observation and provenance.

Later operation categories might include the following. These are illustrative contracts, not an inventory of currently implemented RainBox tools:

| Work package type | Registered operation examples |
|---|---|
| `retrieve_information` | `fetch_url`, `fetch_metrics`, `query_database` |
| `inspect_artifact` | `inspect_json`, `inspect_document`, `identify_service` |
| `transform_artifact` | `convert_format`, `extract_fields` |
| `execute_tool` | Registered bounded tool operations |
| `generate_content` | `compose_report`, `generate_summary` |
| `validate_artifact` | `validate_schema`, `review_report` |
| `investigate_assumption` | `check_resource`, `assess_evidence` |
| `evaluate_objective` | `evaluate_acceptance_criteria` |
| `general_reasoning` | `reason_over_artifacts` |

Each registered operation declares:

- Stable operation identifier and contract version.
- Input schema.
- Output schema.
- Required capabilities.
- Required permissions.
- Expected side-effect classification.
- Compatible workers.
- Whether semantic reasoning is required.

The planner receives the relevant operation contracts.

It cannot invent executable operations merely by generating new operation names.

Keep one source of truth for permissions and execution gates. Existing capability metadata includes read/write/network/secrets flags, write tier, enablement, prompt exposure, output caps, and second-opinion requirements. WBS adapters may restrict those policies further but cannot override them. `agent_config` describes executable roles and model requirements; it is not a second action-permission registry. Skills supply procedural context, not executable operation registration.

Most enforcement currently surrounds `cap.action` in `AssistantAgent.handle()`. Calling that function directly would bypass loop-owned controls. Extract or wrap a shared guarded dispatcher before exposing an operation through WBS; keep the legacy assistant on that same path and prove policy parity. Do not copy the registry and let two versions drift.

`AssistantActionContext` currently includes room, agent, message, step, and model-locality context. An adapter must declare which of these it needs. Factor a room-independent service boundary for operations that can run headlessly; require a real linked room/run for operations that cannot. Never synthesize fake room or step identities merely to satisfy the existing signature.

### 5.2 Generic Semantic Operations

Semantic work should generally use a small vocabulary of registered operations.

For example, the following activities do not necessarily require separate registered operations:

- Analyze diagnostic information.
- Compare candidate explanations.
- Evaluate contradictory evidence.
- Identify weaknesses in an argument.
- Synthesize investigation findings.

These may all use the registered `reason_over_artifacts` operation.

Their differences are expressed through:

- Natural-language instructions.
- Resolved input artifacts.
- Registered output schemas.
- Acceptance criteria.
- Resource budgets.

For example:

```yaml
operation: reason_over_artifacts

instructions: >
  Evaluate candidate explanations using the provided evidence.
  Distinguish direct observations from causal hypotheses.
  Identify conflicting evidence and unresolved uncertainties.

typed_input:
  output_schema_id: investigation_findings.v1

input_bindings:
  artifacts:
    from_work_package: WP003-R1
    output_slot: evidence_bundle

output_slots:
  findings:
    artifact_type: investigation_findings.v1
```

The operation contract defines the permitted shape of the artifact inputs and the registered output schemas it supports.

The planner may select among registered schemas but cannot invent an arbitrary executable contract.

New specialized operations should be registered only when they provide meaningful differences in capabilities, permissions, deterministic implementation, or output requirements.

This keeps the operation registry small without unnecessarily restricting semantic work.

### 5.3 Work Package Contract

A work package combines human-readable intent with an executable contract.

```yaml
logical_id: WP005
revision_id: WP005-R1

type: retrieve_information
operation: fetch_metrics

description: Retrieve monitoring metrics for the affected service.

instructions: null

typed_input:
  window_minutes: 60
  metric_names:
    - error_rate
    - request_latency

input_bindings:
  service_id:
    from_work_package: WP001-R1
    output_slot: service_identity
    field: service_id

output_slots:
  monitoring_metrics:
    artifact_type: metrics_snapshot.v1

acceptance_criteria:
  - Metrics snapshot conforms to its registered schema.

required_permissions:
  - monitoring.read

side_effect_class: read_only
```

The `description` explains the intended work.

The `typed_input` contains literal machine-readable parameters.

The `input_bindings` describe values that will become available during execution.

The `instructions` field is available for LLM-driven workers.

A deterministic worker must not be expected to interpret prose in order to discover missing execution parameters.

Operation requirements, permissions, and side-effect classifications are derived from or checked against the trusted operation registry.

The planner cannot weaken these requirements through its proposed work package.

If a required parameter cannot be resolved through literals, bindings, or deterministic defaults, the package is not ready.

### 5.4 Runtime Input Resolution

Before execution, the harness resolves all required inputs into a concrete input object.

For example:

```json
{
  "service_id": "billing-api",
  "window_minutes": 60,
  "metric_names": [
    "error_rate",
    "request_latency"
  ]
}
```

The resolved object is validated against the registered operation's input schema.

Only then may the work package be claimed.

The resolved input object, including its provenance, is retained as part of the execution attempt.

This supports reproducibility and prevents workers from independently guessing which artifacts or parameters they should use.

Runtime input resolution must distinguish between inputs that have not yet become available and inputs that are available but invalid.

### 5.5 Runtime Binding Failure Semantics

A producer package may complete successfully while its published output cannot satisfy a downstream binding.

Examples include:

- A referenced field is missing.
- A required field contains `null`.
- A field has an incompatible type.
- An artifact uses an incompatible schema version.
- A referenced output slot was not populated.
- A resolved input violates operation-specific constraints.
- A referenced artifact has been invalidated.

These conditions must not leave the consumer indefinitely blocked.

The harness should distinguish two principal failure categories.

| Failure | Meaning |
|---|---|
| `binding_failed` | A published artifact or output cannot satisfy the declared reference |
| `invalid_resolved_input` | Binding resolution succeeds, but the resulting input violates the operation contract |

Example:

```yaml
work_package_revision: WP005-R1
state: binding_failed

binding_error:
  input_name: service_id
  source_artifact: ART001
  field: service_id
  reason_code: required_field_missing

resolution:
  classification: requires_refinement_or_replanning
```

Possible corrective actions include:

- Revalidate the source artifact.
- Correct the producer's output.
- Introduce an explicit artifact transformation.
- Replace the binding with a valid alternative.
- Refine the consumer package.
- Revise the strategy.
- Suspend pending user input.
- Terminate if the required information cannot be obtained.

A binding failure must never be repaired by silently inventing a missing value.

A deterministic default may be used only when explicitly permitted by the operation contract.

Repeated binding failures are subject to the same resource budgets and circuit breakers as execution failures.

### 5.6 Worker Interface

A worker adapter exposes a small conceptual interface. This is not a replacement for `Agent.handle(journal_id, payload)`: compatibility predicates run in the coordinator, while the registered child role calls the execution adapter after validating its attempt reservation.

```python
class Worker(Protocol):
    def is_compatible(
        self,
        package: ReadyWorkPackage,
        context: ExecutionContext,
    ) -> CompatibilityResult:
        ...

    def execute(
        self,
        package: ReadyWorkPackage,
        context: ExecutionContext,
    ) -> ExecutionResult:
        ...
```

Compatibility should primarily be determined using deterministic predicates.

Relevant conditions include:

- Registered operation.
- Input schema compatibility.
- Required capabilities.
- Worker permissions.
- Execution environment.
- Resource availability.
- Worker availability.
- Side-effect restrictions.

Compatibility and competence are separate concepts.

Compatibility determines whether a worker can perform the operation.

Competence estimates how reliably the worker performs comparable operations.

Model-group fallback selects a model within an authorized worker; it does not select a new operation or grant more tool access. Every fallback and rejected-response repair consumes the same attempt/job budget.

### 5.7 Compatibility Diagnostics

A compatibility result should include an explanation.

```json
{
  "compatible": false,
  "reason_code": "missing_permission",
  "details": {
    "required_permission": "monitoring.read"
  }
}
```

Relevant reason categories include:

- Unsupported operation.
- Invalid input schema.
- Missing input artifact.
- Missing permission.
- Unsupported environment.
- Resource unavailable.
- Worker unavailable.
- Worker disabled.
- Work package superseded.

Workers should be indexed by their registered operations and capabilities.

The harness should avoid comparing every pending work package with every available worker.

Semantic compatibility matching, if introduced, should operate on a small candidate set.

### 5.8 Blocked, Unassigned, and Invalid Work

RainBox must distinguish between:

| Condition | Meaning |
|---|---|
| Blocked | Required inputs or prerequisites have not yet become available |
| Binding failed | An available source cannot satisfy a declared binding |
| Invalid resolved input | Resolved input violates the registered operation contract |
| Unassigned | Package is ready but no compatible worker exists |
| Waiting | A compatible worker or resource is temporarily unavailable |
| Invalid | Package specification does not conform to its operation contract |
| Superseded | Package is no longer part of the active WBS |

An unassigned work package may trigger:

- Worker substitution.
- General-purpose fallback.
- Local decomposition.
- Strategy revision.
- Suspension.
- Infeasibility reporting.

A blocked package may remain pending while its prerequisites are progressing.

However, if its prerequisites reach a terminal state without satisfying the required bindings, the harness must classify the situation as an actionable failure rather than continuing to wait indefinitely.

No blocked, invalid, or unassigned package should cause a silent deadlock.

---

## 6. Versioned Strategy, WBS, and Runtime Dataflow

### 6.1 Initial Strategy

When an objective requires planning, the planner produces an initial strategy.

The strategy includes:

- Overall approach.
- Initial WBS.
- Important assumptions.
- Relevant constraints.
- Testable predictions.
- Known prerequisites.
- Resource estimates where useful.

The initial strategy does not need to be comprehensive.

It only needs to provide a credible starting point.

Execution may subsequently reveal that important work was omitted or that the overall approach is unsuitable.

### 6.2 Hierarchical Work Breakdown

The WBS represents the current understanding of the work required.

```text
Objective
├── Establish relevant facts
│   ├── Identify affected service
│   ├── Retrieve diagnostic information
│   └── Validate diagnostic information
├── Investigate candidate explanations
│   ├── Generate hypotheses
│   ├── Evaluate supporting evidence
│   └── Evaluate conflicting evidence
└── Deliver findings
    ├── Produce report
    └── Evaluate objective satisfaction
```

RainBox does not require the entire WBS to be fully expanded before execution begins.

A work package may initially represent a broad activity.

If execution reveals that the activity is too complex, the package may be decomposed into smaller work packages.

The first implementation of planned execution may use a flat collection of leaf packages.

Full hierarchical decomposition and roll-up semantics can be introduced after typed dataflow and basic planning have been validated.

### 6.3 Composite and Leaf Packages

The WBS distinguishes two package kinds.

**Leaf packages**

- Represent executable work.
- Declare a registered operation.
- Have typed inputs and output slots.
- Can be claimed by workers when ready.
- May return a request for decomposition.

**Composite packages**

- Represent a collection of subordinate work packages.
- Are not directly claimable by execution workers.
- Have child membership and completion conditions.
- Expose outputs through explicit aggregation or publication bindings.

An initially broad executable leaf may be attempted by a compatible worker.

If the worker determines that the operation requires further decomposition, it returns a structured `decomposition_required` result.

The planner may then replace the leaf with a composite package containing smaller leaves.

The original execution attempt remains in the historical record.

### 6.4 Parent Completion and Output Roll-Up

Composite packages require explicit completion semantics.

The initial implementation of composite packages should use a simple rule:

- All required child packages must reach an acceptable terminal state.
- Required composite output slots must be populated.
- Any declared composite acceptance criteria must be satisfied.

Optional children may be omitted if the active WBS permits it.

Child artifacts are not automatically concatenated or semantically merged.

A composite output may either reference an existing child artifact or be produced by an explicit aggregation work package.

```yaml
composite_package: WP010-R2

children:
  - WP011-R1
  - WP012-R1
  - WP013-R1

completion_policy: all_required_children

output_bindings:
  investigation_summary:
    from_work_package: WP013-R1
    output_slot: summary
```

If aggregation requires semantic interpretation, it is performed by a reasoning worker.

The harness only performs deterministic output resolution and completion checks.

### 6.5 Runtime Dataflow and Late Binding

When a planner creates a strategy, some execution parameters may not yet be known.

For example, the planner may know that monitoring metrics must be retrieved but not yet know the affected service identifier.

RainBox supports named output slots and late-bound input references.

```yaml
work_packages:
  - revision_id: WP001-R1
    operation: identify_service

    typed_input:
      incident_id: INC042

    output_slots:
      service_identity:
        artifact_type: service_identity.v1

  - revision_id: WP002-R1
    operation: fetch_metrics

    typed_input:
      window_minutes: 60
      metric_names:
        - error_rate

    input_bindings:
      service_id:
        from_work_package: WP001-R1
        output_slot: service_identity
        field: service_id
```

When WP001 completes, the harness registers its output.

The output satisfies the input binding declared by WP002.

WP002 becomes ready without requiring another planner invocation.

For the initial implementation, bindings should support:

- References to immutable artifacts.
- Named work package output slots.
- Simple structured field selection.
- References to registered objective inputs.
- References to validated environment facts.

### 6.6 Binding Entire Artifacts and Individual Fields

The `field` property of an input binding is optional.

When `field` is omitted, the binding resolves to the entire typed artifact payload.

When `field` is provided, the binding resolves to the specified structured field.

Binding the entire artifact:

```yaml
input_bindings:
  candidate_report:
    from_artifact: ART005
```

Binding an individual field:

```yaml
input_bindings:
  service_id:
    from_artifact: ART001
    field: service_id
```

Nested field selection may use a restricted, documented field-path syntax.

For example:

```yaml
input_bindings:
  error_rate:
    from_artifact: ART002
    field: observation.error_rate
```

Bindings must not execute arbitrary code or expressions.

Artifact metadata, including provenance and trust classification, remains associated with the resolved input even when only an individual field is selected.

Ambiguous artifact selection requires explicit resolution rather than silently selecting the most recent matching artifact.

### 6.7 WBS Is Not a Fixed Execution DAG

Runtime bindings and readiness conditions create local ordering constraints.

These constraints may form a dependency graph within an active WBS snapshot.

However:

- The graph is not the authoritative representation of the overall strategy.
- It can change as the WBS evolves.
- Work packages can be introduced or removed during execution.
- The entire future execution topology need not be known.
- Previously completed work can be incorporated into new strategies.

RainBox validates readiness dependencies to prevent circular blocking.

This does not require RainBox to execute a predetermined, immutable DAG.

The WBS remains the primary representation of intended work.

### 6.8 Strategy Versions and WBS Refinements

RainBox should distinguish between two kinds of plan evolution.

**Strategy revision**

A change to the overall approach, important assumptions, or substantive execution branches.

**Local WBS refinement**

A change to work decomposition or execution detail that preserves the current overall strategy.

Both changes must be recorded.

However, local refinement should not automatically increment the strategy version.

```text
Objective
│
├── Strategy v0
│   └── Harness-synthesized fast-path package
│
├── Strategy v1
│   ├── WBS revision 1: initial decomposition
│   ├── WBS revision 2: expand investigation package
│   └── WBS revision 3: clarify output bindings
│
├── Strategy v2
│   ├── WBS revision 1: alternative evidence source
│   └── WBS revision 2: expand evidence analysis
│
└── Strategy v3
    └── WBS revision 1: revised final approach
```

Strategy v0 exists only when execution begins without an explicit planner-generated strategy.

Each WBS revision is an immutable snapshot.

This preserves auditability without interpreting every minor decomposition as a new overall strategy.

The initial distinction should be conservative:

- Refining a package without changing its intended outcome may be a local WBS revision.
- Changing an important assumption, abandoning an approach, or introducing a materially different approach creates a strategy revision.

The planner declares the proposed change classification.

The harness enforces structural rules, while semantic classification may require reasoning.

### 6.9 Work Package Identity

A work package has both a logical identity and an immutable revision identity.

```yaml
logical_id: WP004
revision_id: WP004-R2

supersedes: WP004-R1

introduced_in:
  strategy_version: 2
  wbs_revision: 1

operation: compose_report
```

Logical identity preserves continuity.

Identifiers such as `JOB042`, `WP004-R2`, and `ART017` in this RFC are readable example labels. Persistent entities use RainBox UUID conventions; strategy/WBS version numbers remain separate fields. Include job and revision identity in cross-process references rather than treating a display label as a globally unique key.

Revision identity distinguishes changes to the specification, bindings, acceptance criteria, or other execution-relevant properties.

An unchanged work package may be referenced by multiple WBS snapshots.

A modified package receives a new revision identity.

---

## 7. Execution Results, Evidence, and Provenance

### 7.1 Structured Execution Results

Workers must return structured execution results.

The harness cannot deterministically interpret arbitrary natural-language descriptions of what happened.

A conceptual execution result might contain:

```yaml
execution_attempt_id: ATT012
work_package_revision: WP005-R1

outcome: succeeded

outputs:
  monitoring_metrics: ART017

signals:
  - kind: environment_fact_proposed
    reference: F004
    initial_status: unverified

observations:
  - OBS021

resource_usage:
  llm_calls: 0
  tool_calls: 1
  input_tokens: 0
  output_tokens: 0
  elapsed_ms: 420
```

Relevant worker outcome categories include:

- `succeeded`
- `failed_transient`
- `failed_permanent`
- `invalid_input`
- `decomposition_required`
- `missing_prerequisite`
- `permission_denied`
- `waiting_for_user`
- `waiting_for_resource`
- `cancelled`

Binding failures discovered before execution are recorded by the harness rather than falsely attributed to a worker execution attempt.

Additional information is communicated through typed signals.

An adapted `AssistantObservation.ok` describes the action result, not objective satisfaction. Preserve its `text`, structured `data`, shown sources, and any truncation metadata. Classify failure from explicit adapter semantics; do not infer a transient error or success by parsing free-form prose. The typed execution result is returned inside the normal journal result, with pointers to larger artifacts and traces.

Resource consumption should be measured by the harness and tool adapters wherever possible rather than relying solely on worker self-reporting.

### 7.2 Semantic Signals

Some conditions cannot be determined through deterministic software alone.

Examples include:

- Evidence semantically contradicts an assumption.
- A report does not satisfy a natural-language acceptance criterion.
- A previous conclusion is no longer supported.
- An investigation requires a previously unanticipated activity.

These conditions must be detected by the appropriate reasoning or evaluation worker.

The worker publishes a structured signal.

```yaml
signals:
  - kind: assumption_contradiction_proposed
    assumption_id: A001

    evidence_ids:
      - E014

    explanation: >
      The requested endpoint appears unavailable in
      the current deployment.

  - kind: missing_prerequisite

    description: >
      The deployed software version must be identified
      before the compatibility issue can be assessed.
```

The harness validates the signal's schema, references, provenance, and the worker's authority to publish that signal type.

It then reacts deterministically according to configured policy.

For example:

| Signal or event | Possible harness response |
|---|---|
| Transient failure | Retry within budget |
| Missing input | Block package or request refinement |
| Binding failure | Revalidate source, refine, or replan |
| Invalid resolved input | Correct the input specification or replan |
| Permission denied | Suspend, choose permitted alternative, or replan |
| Proposed contradiction | Record and request validation if required |
| Validated important contradiction | Mark assumption invalid and request replanning |
| Environment fact proposed | Register an unverified claim |
| Environment fact verified | Promote through authorized harness transition |
| Decomposition required | Request local WBS refinement |
| Artifact rejected | Schedule correction or replan |
| Objective satisfied | Complete job if mandatory conditions hold |

A structured signal is not automatically true merely because it conforms to a schema.

High-impact semantic claims may require independent validation.

### 7.3 Observations Versus Interpretations

RainBox must distinguish three levels of information.

| Level | Example |
|---|---|
| Observation | HTTP request returned status 403 |
| Interpretation | The current credentials may lack permission |
| Attribution | The planner failed to account for access restrictions |

The observation is directly supported by the tool result.

The interpretation and attribution may remain uncertain.

Historical records must preserve this distinction.

### 7.4 Artifact Provenance

Artifacts should record how they were produced.

```yaml
artifact_id: ART017
content_hash: sha256:...

produced_by_attempt: ATT012
work_package_revision: WP005-R1

execution_context:
  strategy_version: 2
  wbs_revision: 1

derived_from:
  - ART005

relied_on_assumptions:
  - A002

resolved_input_snapshot: INPUT012
```

Changed artifacts receive new immutable identities.

Historical artifacts remain available for inspection and calibration.

### 7.5 Separate Intended Work From Observed Reality

RainBox maintains three distinct representations.

| Representation | Purpose |
|---|---|
| WBS | What the system currently intends to accomplish |
| Provenance | How existing evidence and artifacts were produced |
| Execution history | What actually happened |

The WBS is prospective and revisable.

Provenance records actual relationships between inputs, assumptions, execution attempts, and outputs.

The execution history records historical state transitions.

A provenance graph may support invalidation and traceability, but it is not a predetermined execution DAG.

### 7.6 Artifact Invalidation and Reuse

When an assumption, environment fact, or input artifact becomes invalid, the harness can follow recorded dependency relationships to identify potentially affected results.

Possible artifact states include:

- Available.
- Validated.
- Requires revalidation.
- Invalidated.
- Superseded.

Deterministic invalidation can only follow relationships that have actually been recorded.

Missing dependencies remain a source of uncertainty.

The initial implementation should favor conservative revalidation when the continued applicability of an artifact cannot be established.

Replanning must not automatically restart the job.

Existing work can be reused when its inputs, assumptions, outputs, and acceptance criteria remain applicable.

### 7.7 Shared Environment Facts

Narrow worker contexts can create tunnel vision.

A discovery made in one WBS branch may have consequences elsewhere.

RainBox maintains a compact collection of job-level environment facts and constraints.

Examples include:

- Operating system.
- Installed software versions.
- Database access restrictions.
- Available APIs.
- Observed service capabilities.
- Resource availability.
- Relevant environmental invariants.

However, a worker must not directly promote a discovered claim into an authoritative environment fact.

Workers publish proposed facts.

```yaml
environment_fact_proposal:
  id: F001-R1
  key: python_version
  value: "3.11"

  status: unverified

  provenance:
    origin: external_untrusted

  evidence_ids:
    - E014

  proposed_by_attempt: ATT009
```

The harness registers the proposed fact with its provenance and validation state.

The fact is not automatically injected into downstream contexts as verified knowledge.

### 7.8 Environment Fact Verification and Promotion

Environment facts require explicit promotion.

A fact may become verified through:

- An authorized deterministic observation appropriate to the claim.
- A registered verification operation.
- Independent corroborating evidence.
- An authorized semantic validation procedure when deterministic verification is insufficient.

For example, the Python runtime version can be verified through an authorized local runtime inspection rather than relying solely on a README file.

```yaml
environment_fact:
  id: F001-R2
  supersedes: F001-R1

  key: python_version
  value: "3.11"

  status: verified

  provenance:
    original_origin: external_untrusted
    verification_method: authorized_runtime_inspection

  evidence_ids:
    - E014
    - E019

  verified_by_attempt: ATT013
```

The harness validates the verification result and performs the authoritative state transition.

Verification does not erase the original provenance.

A schema-valid worker assertion is insufficient to establish verification.

An LLM summarizing external content must not independently promote its summary into a verified environment fact.

Environment facts may have the following states:

| State | Meaning |
|---|---|
| Proposed | A claim has been introduced |
| Unverified | Evidence exists but verification is incomplete |
| Verified | An authorized verification criterion has been satisfied |
| Contested | Relevant evidence contradicts the current claim |
| Invalidated | The claim is no longer applicable |
| Superseded | A newer revision replaces the fact |

The verified fact store represents supported knowledge within a specified context and time.

Verification does not imply permanent truth.

Only relevant, currently applicable verified facts should be automatically included in downstream contexts as established environmental information.

Unverified facts may be included separately as hypotheses when relevant.

Model-generated claims do not automatically become verified environment facts, and verified environment facts do not acquire instructional or authorization authority.

Keep these facts job-scoped. RainBox's long-term memory already has claims, evidence, candidates, activation, rejection, and tombstones through `source/memory/` and `source/db/memory.py`. Reference retrieved claims with their existing provenance; do not create a second global memory store. A verified job fact is not permission to activate a `MemoryClaim`, change a user profile, or revive forgotten material. Any promotion into persistent memory must use the existing governed write path.

---

## 8. Adaptive Execution and Replanning

### 8.1 Replanning Triggers

The harness may request replanning when structured execution state indicates that the current strategy is insufficient.

Relevant triggers include:

- Validated contradiction of an important assumption.
- Failure to satisfy a required prerequisite.
- Runtime binding failure.
- Invalid resolved input.
- Exhausted retry budget.
- Unassigned work.
- Unavailable required resource.
- Rejected deliverable.
- Validated contradiction of an important conclusion.
- Invalidated environment fact.
- Exhausted strategy-level resource allowance.
- Objective evaluation indicating insufficient progress.

Semantic conditions must first be expressed through structured worker or validator signals.

The harness does not independently perform semantic reasoning over arbitrary evidence.

### 8.2 Correction Levels

Not every problem requires a new strategy.

| Correction level | Scope |
|---|---|
| Retry | Repeat a transiently failed operation |
| Parameter adjustment | Change permitted execution parameters |
| Worker substitution | Select another compatible worker |
| Artifact correction | Repair or replace an invalid input or output |
| Local refinement | Expand or adjust WBS decomposition |
| Strategy revision | Change the overall approach |
| Suspension | Wait for input, approval, or resources |
| Termination | Report infeasibility or exhausted budgets |

The smallest sufficient correction should generally be preferred.

Parameter changes that modify the authoritative work specification require a new work package revision. Attempt-level retry parameters may vary within the operation's permitted retry policy.

### 8.3 Replanning Input

A planner creating a revised strategy receives:

- Objective and acceptance criteria.
- Current strategy.
- Current WBS snapshot.
- Valid completed work.
- Remaining work.
- Contradicted assumptions.
- Relevant observations.
- Binding and input-validation failures.
- Known failed approaches.
- Verified environment facts.
- Relevant unverified claims, clearly distinguished from facts.
- Available worker operations and registered schemas.
- Remaining resource budget.

It should not need the complete conversation or execution history.

Relevant historical details remain available for retrieval.

### 8.4 Replanning Output

The planner produces a proposed revision.

```yaml
proposal:
  base_strategy_version: 1
  base_wbs_revision: 3

  change_kind: strategy_revision

  reason: >
    The diagnostic API is unavailable under the
    current access restrictions.

  evidence_ids:
    - E014

  retained_work:
    - WP001-R1

  superseded_work:
    - WP002-R1
    - WP003-R1
    - WP004-R1

  introduced_work:
    - WP005-R1
    - WP006-R1
    - WP007-R1
    - WP004-R2

  revised_assumptions:
    - A002
```

The complete proposal includes the definitions, parent relationships, input bindings, output contracts, and acceptance criteria for newly introduced packages.

The planner proposes changes but does not directly mutate authoritative state.

### 8.5 Hard Acceptance Invariants

Before activating a proposed strategy or WBS revision, the harness validates:

1. **Schema conformance:** all proposed entities conform to registered schemas.
2. **Operation validity:** executable leaves reference supported operations.
3. **Input contract validity:** required inputs have valid literals, bindings, or permitted defaults.
4. **Output contract validity:** referenced output slots and artifact types exist.
5. **Referential integrity:** all referenced revisions, artifacts, and assumptions exist or are introduced by the proposal.
6. **Membership consistency:** retained and superseded package sets do not overlap.
7. **WBS integrity:** parent-child relationships form a valid hierarchy.
8. **Readiness acyclicity:** required-input and explicit readiness relationships do not create circular blocking.
9. **Objective immutability:** the proposal does not alter authoritative user requirements.
10. **Permission consistency:** proposed operations do not exceed authorized capabilities.
11. **Revision consistency:** the proposal targets the current authoritative strategy and WBS snapshot.
12. **Resource consistency:** the proposal respects remaining hard execution limits.
13. **Historical consistency:** known invalid artifacts are not silently treated as valid.
14. **Repetition policy:** a previously failed strategy is not repeated under equivalent conditions without explicit justification.
15. **Trust consistency:** unverified facts and untrusted evidence are not silently promoted into authoritative configuration.
16. **Operation registry consistency:** task-specific instructions do not introduce new executable operations or unsupported output schemas.

These checks establish structural validity.

They do not guarantee that the proposed strategy is semantically correct, efficient, or likely to succeed.

Runtime binding validation remains necessary because structurally valid bindings may fail when their actual source artifacts become available.

### 8.6 Invalid Planner Output

Planner-generated proposals may be invalid.

The harness must return structured validation errors.

```yaml
proposal_status: rejected

errors:
  - code: unsupported_operation
    location: work_packages.WP009.operation

  - code: unresolved_binding
    location: work_packages.WP011.input_bindings.service_id

  - code: circular_readiness_dependency

    involved_packages:
      - WP012-R1
      - WP013-R1
```

The planner may receive these errors and produce a corrected proposal.

Repair attempts must be bounded.

An invalid proposal does not replace the current authoritative strategy.

Repeated invalid proposals trigger fallback, suspension, or termination according to policy.

### 8.7 Repeated Strategy Detection

RainBox should recognize strategies that have already failed under materially equivalent conditions.

Potential mechanisms include:

- Normalized strategy fingerprints.
- Repeated failure signatures.
- Identical operation and parameter combinations.
- Historical assumption contradictions.
- Work package similarity.

Exact repetition can often be detected deterministically.

Semantic equivalence between differently worded strategies is more difficult and may require reasoning.

A previously failed approach may become viable if relevant conditions change.

Repeated-strategy detection should therefore consider environmental changes rather than permanently banning an approach.

---

## 9. Scheduling, Evaluation, and Completion

### 9.1 Sequential Execution First

The initial implementation should execute one work package at a time per job.

This deliberately postpones several distributed-systems problems.

Sequential execution allows the fundamental hypotheses to be tested before introducing parallel scheduling.

Different jobs may still execute independently, subject to RainBox's one-process-per-role limit and shared model resources. Sequential-per-job execution is not permission to spawn several instances of one role or assume unlimited local inference capacity.

### 9.2 Deterministic Scheduling

The scheduler identifies actionable leaf packages and compatible workers.

Initial scheduling policies may consider:

- Readiness.
- Priority.
- Required capabilities.
- Worker availability.
- Previous attempts.
- Resource budgets.
- Permissions.

Historical competence and estimated execution cost may be added when sufficient calibration data becomes available.

The scheduler should provide inspectable explanations for selection and non-selection.

### 9.3 Detecting Lack of Progress

When no actionable package can be selected, the harness must classify the situation.

Potential explanations include:

- All required work is completed.
- Required inputs remain unavailable.
- Input bindings have failed.
- Resolved parameters violate operation contracts.
- No compatible worker exists.
- A resource is temporarily unavailable.
- User input is required.
- The active strategy is invalid.
- The objective may already be satisfied.
- The objective is infeasible.

A quiescent workbench is not automatically evidence of successful completion.

The harness may enqueue an objective evaluation package, request replanning, suspend the job, or terminate with an explicit reason.

A failed producer or invalid output must not leave its consumers indefinitely waiting for an input that cannot become available.

### 9.4 Evaluation as Work

Artifact validation and objective evaluation are registered work package operations.

```yaml
revision_id: WP020-R1

type: evaluate_objective
operation: evaluate_acceptance_criteria

input_bindings:
  candidate_report:
    from_work_package: WP004-R2
    output_slot: final_report

typed_input:
  objective_id: OBJ001

output_slots:
  evaluation:
    artifact_type: objective_evaluation.v1
```

An evaluator worker returns structured results.

```yaml
evaluation:
  objective_id: OBJ001

  outcome: satisfied

  criteria:
    - criterion_id: C001
      status: satisfied
      evidence_ids:
        - E017

    - criterion_id: C002
      status: satisfied
      evidence_ids:
        - E018

  unresolved_uncertainties:
    - Exact causal mechanism remains unconfirmed.
```

Evaluation may be deterministic, semantic, or a combination of both.

The harness is responsible for interpreting the structured evaluation result and enforcing mandatory completion conditions.

The existing assistant acceptance-criteria and reply-audit calls provide schema/prompt and trace reuse opportunities, not a ready-made WBS completion gate. The reply audit can fail open and stop rejecting after its retry cap. WBS objective evaluation must represent unavailable, inconclusive, and rejected assessments explicitly; none of those is `satisfied`. Preserve the existing assistant behavior for baseline runs and measure any stricter WBS policy separately. Pre-execution gates such as the `python_run` second opinion remain mandatory dispatch prerequisites under their existing configured policy, not optional final evaluations.

### 9.5 Evaluation Scheduling

The harness may automatically enqueue objective evaluation when:

- A candidate deliverable is marked as ready for final evaluation.
- Required work is completed.
- No actionable domain work remains.
- An existing evaluation becomes invalidated.
- A strategy revision changes the applicability of a previous evaluation.

Evaluation attempts must be associated with the relevant objective, candidate deliverables, and state snapshot.

The same evaluation should not be repeatedly scheduled against unchanged inputs without justification.

Straightforward deterministic requests may satisfy their acceptance criteria through registered output validation without requiring an additional LLM evaluation.

### 9.6 Objective Satisfaction

Completion of every work package is neither necessary nor sufficient to establish objective satisfaction.

RainBox may finish before all optional activities have been executed if the objective is already satisfied.

Conversely, completing all planned activities does not guarantee that the objective has been satisfied.

Mandatory safety, authorization, reconciliation, and delivery requirements must not be bypassed merely because an evaluator claims success.

An evaluation can establish that a deliverable is ready for delivery. The job should only be marked completed once any required delivery operation has succeeded.

### 9.7 Future Parallel Execution

Parallel execution introduces the possibility that a strategy or WBS changes while workers are still operating under an earlier snapshot.

Every execution attempt should therefore carry:

- Strategy version at claim time.
- WBS revision at claim time.
- Work package revision.
- Resolved input snapshot.
- Execution attempt identifier.
- Attempt identity and current job/package version from Phase 1; additional lease/fencing ownership when parallelism is introduced.

When a new strategy or WBS snapshot activates, the harness identifies obsolete work.

Workers should be cancelled where possible.

Late results may be retained as historical observations or candidate evidence, but must not silently modify authoritative job state.

An earlier result may be incorporated after the harness establishes that:

- Its work package revision remains applicable.
- Its resolved inputs remain valid.
- Its assumptions remain applicable.
- Its output contract remains compatible.
- Its execution claim is still authorized or its result has been explicitly reconciled.

A local WBS refinement should not unnecessarily invalidate unrelated in-flight work.

Cross-worker fencing and cancellation are prerequisites for introducing concurrent WBS execution. Basic stale-result rejection, stop handling, and crash reconciliation are Phase 1 requirements even for sequential jobs.

---

## 10. Job Lifecycle, Fast Path, and Resource Budgets

### 10.1 Proportional Planning

Not every request warrants an extensive planning process.

The proposed WBS subsystem supports several execution modes.

| Mode | Intended use |
|---|---|
| Direct invocation | Trivial deterministic requests |
| Single work package | Simple bounded requests |
| Bounded local reasoning | Flexible but limited operations |
| Versioned WBS | Objectives requiring several activities |
| Adaptive strategy execution | Uncertain or long-running objectives |

These modes do not represent separate execution engines.

They differ primarily in how work packages are created and how much explicit planning is required.

### 10.2 Unified Fast-Path Execution

Fast-path execution uses harness-synthesized work packages.

When the harness can map a request to a registered operation without generating a strategy, it creates a persistent job using strategy version `0`.

For example:

```yaml
job_id: JOB042
objective_id: OBJ042

execution_mode: fast_path

strategy_version: 0
wbs_revision: 1

work_packages:
  - logical_id: WP001
    revision_id: WP001-R1

    kind: leaf
    type: execute_tool
    operation: calculate_square_root

    typed_input:
      value: 256

    output_slots:
      result:
        artifact_type: numeric_result.v1
```

The example assumes `calculate_square_root` is a newly registered deterministic operation; RainBox does not currently have that capability. Its existing `python_run` path involves program generation, sandbox execution, and a second-opinion gate, so it must not be presented as a zero-LLM equivalent. Appendix A.0 provides a first experiment using an existing read capability.

The harness places the synthesized work package on the ordinary workbench.

The same scheduler, compatibility checks, worker interfaces, execution attempts, artifact registration, and resource accounting are used.

No planner invocation is necessary.

A bounded general-purpose reasoning worker can also be represented as a synthesized work package.

The fast path must not bypass:

- Persistence.
- Permission checks.
- Operation validation.
- Resource accounting.
- Artifact provenance.
- Execution history.
- Required output validation.

### 10.3 Progressive Escalation

A straightforward request may become unexpectedly complicated.

RainBox must support promotion from fast-path execution to adaptive planning.

Possible escalation triggers include:

- Missing prerequisites.
- Runtime binding failures.
- Unexpected complexity.
- Repeated execution failures.
- Unresolved ambiguity.
- Insufficient worker capabilities.
- Resource thresholds.
- Need for multiple independent activities.
- High-impact external operations.

When escalation occurs, the planner receives the existing objective, synthesized work package, execution attempts, observations, and available artifacts.

It produces strategy version `1`.

The harness validates and activates the proposed strategy within the same persistent job.

```text
JOB042
│
├── Strategy v0
│   ├── Synthesized work package
│   ├── Initial execution attempt
│   └── Unexpected prerequisite discovered
│
├── Strategy v1
│   ├── Explicit strategy
│   ├── Additional work packages
│   └── Previously collected observations retained
│
└── Strategy v2
    └── Revised approach if necessary
```

Observations and artifacts from the fast path are retained and provided to the planner.

The initial strategy can therefore benefit from work already performed.

All previously consumed tokens, financial cost, tool calls, execution attempts, and elapsed execution time carry over into the job's resource accounting.

Escalation does not reset resource budgets.

### 10.4 Relationship to ReAct

RainBox does not need to eliminate all reasoning loops.

A small ReAct loop may remain useful inside a worker when its assigned operation requires iterative tool interaction.

The important distinction is scope.

| Responsibility | Owner |
|---|---|
| Global objective | Harness |
| Active strategy | Versioned strategy store |
| Work package selection | Scheduler |
| Worker compatibility | Registered contracts |
| Local reasoning | Worker |
| Global strategy revision | Planner |
| Objective evaluation | Evaluation workers |
| Completion transition | Harness |
| Calibration | Offline learning plane |

A local ReAct worker can discover that its assigned operation is impossible.

It publishes the result and supporting observations rather than independently changing the entire strategy.

A bounded general-purpose ReAct worker may also serve as a fallback for work that does not fit existing specialist contracts.

Its activation rate can be measured to identify missing capabilities.

The current `AssistantAgent` is not a drop-in headless worker: it constructs room/profile context, manages its own trace and controls, posts replies, and ends turns. Keep it unchanged as the baseline initially. A later bounded ReAct adapter must return artifacts and signals without posting an independent final answer, creating another job, or changing the parent objective. Its internal actions use the same guarded capability dispatcher and contribute all inner calls to the parent budget.

### 10.5 Job Lifecycle

RainBox should support persistent lifecycle states.

| State | Meaning |
|---|---|
| Created | Objective received |
| Running | Work packages are being processed |
| Planning | Initial strategy is being prepared |
| Replanning | Strategy revision is being prepared |
| Waiting for user | Clarification or approval is required |
| Waiting for resource | Required resource is unavailable |
| Completed | Objective satisfaction and required delivery established |
| Partially completed | Useful results exist, but the objective is not fully satisfied |
| Infeasible | Objective cannot currently be satisfied |
| Budget exhausted | Execution limits reached |
| Cancelled | Execution intentionally stopped |
| Failed | Unrecoverable system-level failure |

Waiting for user input is not a terminal failure.

The strategy, WBS, completed work, observations, resource consumption, and outstanding questions must be preserved.

When the necessary input arrives, RainBox resumes the existing job.

Resumption requires an explicit job/suspension reference. Do not attach every subsequent room message to an outstanding job. A clarification is stored as user input; a change to the goal creates an objective revision. Existing `AssistantControl` rows target a run, so WBS needs job-scoped control records and endpoints, linked from the assistant inspector rather than silently reinterpreting run controls.

Stopping a job prevents further dispatch and invalidates queued reservations. A worker checks cancellation before effects and between bounded steps; late results are recorded but cannot reactivate the job. Reuse RainBox's `Journal.stop_requested_at`/`StopWatch` mechanisms where applicable, with an explicit mapping to the job's active journals. Killing a role can affect other queued work, so it is not the normal job-level stop implementation. Waiting releases the child process; resume enqueues a new coordinator event.

### 10.6 Meta-Reasoning Budget

Replacing one ReAct loop with numerous LLM-driven coordination agents would undermine the architecture.

Routine operations should remain deterministic.

The initial implementation should target one planner invocation per valid strategy proposal or local refinement proposal.

Additional invocations may be required to repair invalid planner output, but these must be measured and bounded.

RainBox should distinguish coordination overhead from productive execution.

```text
Meta-reasoning ratio =
    Planning and coordination token usage
    -------------------------------------
           Total job token usage
```

Equivalent measurements should be collected for:

- LLM invocation counts.
- Wall-clock execution time.
- Financial cost.
- Local compute utilization.

The classification of productive work versus coordination should remain consistent across benchmarks.

A universal overhead threshold should not be selected before baseline measurements exist.

### 10.7 Circuit Breakers

The harness should enforce limits on:

- Total LLM invocations.
- Planning invocations.
- Strategy revisions.
- Local WBS refinements.
- Consecutive revisions without productive execution.
- Repeated validation failures.
- Repeated binding failures.
- Tool calls.
- Tokens.
- Execution time.
- Financial cost.
- Other constrained resources.

Retries, refinements, replanning, and escalation share the same job-level accounting.

Reuse `llm_call` for measured call telemetry and correlate every planner, evaluator, retrieval subcall, failed model attempt, and repair with its WBS attempt. Add explicit correlation fields or a join table; do not put a job UUID into an assistant-run field without defining its meaning. Count each call once across activity and domain traces. Successful embeddings require their separate capture path and accounting.

`llm.activity` is best-effort observational telemetry, so missing rows cannot enforce a hard budget. Reserve limits in durable attempt state before dispatch, pass remaining call/token/time limits into nested adapters, then reconcile measured usage. Preserve unknown usage on interrupted calls rather than recording zero, and distinguish enforceable limits from estimates. Optional housekeeping cost is reported separately from delivery latency.

A strategy revision must not provide a mechanism for bypassing global limits.

The system should terminate or suspend when further progress is not justified by the remaining resources.

### 10.8 Observable Progress

For interactive requests, RainBox should expose useful progress without revealing unnecessary internal deliberation.

Potential progress events include:

- Relevant evidence retrieved.
- Work package completed.
- Important assumption contradicted.
- Required input could not be resolved.
- Strategy revised.
- User input required.
- Deliverable validated.

Time to first useful action and time to first useful result should be measured independently of total execution time.

Extend the existing Flask/Jinja inspector pattern with a proposed WBS job view and links to source assistant runs, journals, attempts, artifacts, and write intents. A job progress row needs its own `wbs_job_uuid` metadata and cleanup rules: current assistant progress can be removed when the initiating turn replies, even while the job continues. Workers never post competing progress or final answers. Use PostgreSQL notifications and the existing SSE convention; hidden views stay idle and refresh on return. Persist final delivery with an idempotency key before marking a job completed so a recovery wake cannot post the answer twice.

---

## 11. Context Management, Security, and Trust

### 11.1 Context Management

RainBox externalizes strategic working memory from the conversation history.

Different reasoning components receive different context representations.

**Worker context**

```yaml
objective: ...
assigned_work_package: ...
resolved_inputs: ...
work_package_acceptance_criteria: ...
relevant_assumptions: ...
verified_environment_facts: ...
relevant_unverified_claims: ...
known_constraints: ...
resource_budget: ...
```

**Planner context**

```yaml
objective: ...
objective_acceptance_criteria: ...
active_strategy: ...
active_wbs_snapshot: ...
completed_work: ...
remaining_work: ...
invalidated_assumptions: ...
new_evidence: ...
binding_failures: ...
verified_environment_facts: ...
relevant_unverified_claims: ...
registered_operations: ...
registered_output_schemas: ...
previously_failed_strategies: ...
remaining_resources: ...
```

**Evaluation context**

```yaml
objective: ...
acceptance_criteria: ...
candidate_deliverables: ...
supporting_evidence: ...
contradictory_evidence: ...
verified_environment_facts: ...
unresolved_uncertainties: ...
validation_results: ...
```

The complete history remains available for retrieval.

A worker should not need to process the entire history to perform a bounded operation.

However, context isolation must not prevent relevant cross-cutting discoveries and constraints from reaching affected workers.

Context construction should itself be instrumented.

For user-facing admission and delivery, reuse existing chat-context, persona, profile, response-language, and prompt-layout builders rather than rebuilding their policies in WBS. Planner and worker prompts receive only relevant snapshots and evidence. Room summaries/topics are background hints, not authoritative execution state. Preserve exact prompt and model/override versions in attempts for inspection and calibration.

Retrieval adapters retain the existing sensitivity, deletion, and model-locality checks. In particular, diary material must not become eligible for remote model fallback merely because it was copied into a WBS artifact; validate every receiving role and fallback member, not only the originating assistant slots. Exclude diary operations from the initial registry until this cross-worker check exists.

This allows missing context, irrelevant context, and stale context to be investigated during failure analysis.

### 11.2 Provenance and Trust Classification

Artifacts and evidence should record their origin.

Possible provenance classifications include:

```text
system_configuration
user_instruction
internal_deterministic
external_untrusted
model_generated
```

Validation status should be represented separately.

```text
unverified
schema_validated
independently_validated
contradicted
invalidated
```

Provenance and validation are different concepts.

A deterministic component can process incorrect external information.

An independently validated artifact can still contain untrusted text.

A model-generated summary does not automatically remove the taint of its source material.

Derived artifacts retain relevant provenance and taint information.

### 11.3 Untrusted Evidence in Planner and Evaluator Contexts

External content may contain malicious instructions intended to influence execution.

Planner and evaluator contexts should separate:

- Authoritative objectives.
- System constraints.
- Registered capabilities.
- Verified environment facts.
- Unverified environment claims.
- Untrusted evidence.
- Model-generated interpretations.

Untrusted payloads should be structured, quoted, bounded in size, and accompanied by provenance metadata.

Where practical, deterministic extraction should replace unnecessary raw external text.

Untrusted content must not directly populate executable work package parameters, authoritative environment facts, or permission settings without appropriate validation.

Structural validation alone does not establish that a value is safe.

Validation must consider the operation's semantics, permitted destinations, allowed parameter ranges, authorization, and side effects.

A proposed environment fact derived from untrusted evidence must remain unverified until an authorized verification procedure establishes the claim.

The verification result must retain its source lineage.

Even a verified factual statement does not become an instruction that the harness must follow.

Prompt delimiting is useful but insufficient as a security boundary.

### 11.4 Control-Plane Protection

The harness enforces:

- Schema validation.
- Registered operation contracts.
- Permission boundaries.
- Restricted tool access.
- Strategy activation invariants.
- Explicit authorization requirements.
- Resource limits.
- Environment fact promotion policies.
- External destination restrictions where applicable.
- Separation between evidence and executable instructions.

An LLM may propose an operation.

The harness determines whether the operation is permitted.

A strategy cannot grant permissions that the job does not already possess.

The existing local control endpoints do not establish an authenticated multi-user boundary (see [the assistant control caveat](../assistant-design.md#controls-stop--redirect)). A WBS API must not claim stronger authentication merely because it adds job IDs. Preserve the local-operator deployment assumptions; any expansion to remote callers requires an explicit authorization design.

### 11.5 External Side Effects

RainBox should distinguish between:

- Internal read-only operations.
- Internal reversible transformations.
- External read-only operations.
- External reversible operations.
- External irreversible operations.

Changing a strategy does not undo actions already performed in the external world.

External operations require appropriate safeguards:

- Explicit authorization.
- Durable execution records.
- Idempotency where supported.
- Reconciliation after uncertain outcomes.
- Compensation or recovery procedures where applicable.

Fencing protects internal state but cannot reverse an already completed external operation.

Subsequent strategies must account for the actual external state.

RainBox's `log_and_undo` and `confirm` tiers remain authoritative for adapted writes. `AssistantWriteIntent` currently requires an `AssistantRun` reference and carries room/step context; it cannot represent an arbitrary roomless WBS approval unchanged. Before enabling writes, generalize intent ownership with explicit job/attempt linkage and compatible inspector/confirm/undo APIs, or implement an explicitly linked assistant-owned approval flow. Do not create a parallel approval ledger or dummy assistant runs.

Approval is bound to the exact previewed payload and package revision. Changed bindings, revised work, or a stale file hash invalidate the proposed execution and require a new preview under the existing policy. A proposed intent yields `waiting_for_user`, not successful operation completion. The current confirmation handler executes the stored intent; the coordinator must consume that recorded outcome rather than execute the write again. Approval, rejection, and undo need durable coordinator notifications plus reconciliation for lost notifications. Defer these operations until this path is implemented and tested.

### 11.6 Learning-Plane Isolation

Automated counterfactual execution, fault injection, and calibration experiments must occur in isolated or explicitly authorized test environments.

Historical executions involving external side effects must not be automatically replayed against live systems.

Where possible, experiments should use:

- Recorded tool responses.
- Simulated external services.
- Synthetic inputs.
- Read-only snapshots.
- Sandboxed environments.
- Explicitly permitted test accounts.

The learning plane must not acquire operational permissions merely because it can inspect historical execution records.

---

## 12. Minimum Viable Architecture and Design Boundaries

### 12.1 Minimum Viable Implementation

The central architectural hypothesis should be testable with a relatively small implementation.

| Component | Initial implementation |
|---|---|
| Runtime | Existing launcher, supervisor, and short-lived `Agent` children |
| Transport | Existing PostgreSQL `Inbox`/`Journal`, with transactional dispatch and idempotent result acceptance |
| Persistence | Existing Flask-SQLAlchemy/PostgreSQL database, UUIDs, and JSONB |
| Objective | Structured text and acceptance criteria |
| Strategy | Immutable versioned JSON |
| Work packages | Initially flat typed leaf packages |
| Workbench | Relational tables |
| Compatibility | Deterministic Python predicates |
| Runtime dataflow | Named output slots and late-bound inputs |
| Binding resolution | Deterministic with explicit failure states |
| Planner | One invocation per proposal, with bounded repair |
| Workers | Small role collection registered through `agents/config.py`; shared capability adapters |
| Semantic operations | Small vocabulary with flexible instructions |
| Evaluation | Typed work packages |
| Scheduling | Sequential per job |
| Replanning | Structured triggers |
| Provenance | Explicit input and output references |
| Calibration | Recorded predictions and observations |
| Execution history | WBS events/attempts linked to journals, source assistant runs, and `llm_call` |
| Configuration and UI | Existing settings registry, Flask/Jinja, and SSE conventions |
| Benchmarking | Existing benchmark subprocess pattern; same-model comparison with ReAct |

A separate distributed message broker is not required for the initial experiment.

WBS is initially disabled for normal chat and accepts only explicitly selected experiments. Enabling or disabling admission must not strand existing jobs: active jobs retain a visible stop/resume path, and rollback disables new admission while preserving history and reconciling in-flight attempts. Do not silently restart a failed WBS job as a fresh assistant turn with reset budgets.

Full hierarchical WBS execution, composite roll-up, and progressive escalation can be introduced incrementally after flat planned execution has demonstrated its value.

### 12.2 Explicit Non-Goals

The initial implementation should exclude:

- Distributed swarm coordination protocols.
- Multiple competing planners.
- Mandatory multi-agent criticism.
- Generalized workflow engines.
- Sophisticated automatic causal attribution.
- Parallel execution within a job.
- Automatic fine-tuning.
- Extensive capability ontologies.
- Arbitrary executable binding expressions.
- Mandatory probabilistic predictions for every operation.
- A separate reasoning agent for every control-plane responsibility.
- Predetermined global execution DAGs.
- Separate fast-path and planned execution engines.
- Large collections of narrowly named semantic operations.
- Replacing `main.py`, `core.py`, `Inbox`/`Journal`, or model-provider integration.
- Migrating direct chat, cron, housekeeping, and all assistant turns into WBS jobs.
- Treating kanban cards as executable WBS records or adding a second memory/approval system.
- Generalizing the queue to multiple concurrent consumers of the same role.

These capabilities may eventually become valuable where applicable, but they are not prerequisites for evaluating the core architecture.

### 12.3 Open Architectural Decisions

Several decisions require experimentation:

- How much planning should occur before execution begins?
- What is the appropriate work package granularity?
- Which changes justify strategy revision rather than local refinement?
- How large should the registered operation vocabulary become?
- How should competing compatible workers be ranked?
- Which assumptions justify explicit investigation?
- Which predictions provide useful calibration signals?
- How reliably can objective satisfaction be evaluated?
- How should relevant environment facts be selected for worker context?
- How can missing provenance relationships be detected?
- How should semantic strategy repetition be recognized?
- How can calibration knowledge transfer between models?
- When does parallel execution justify its complexity?
- How much of the existing ReAct implementation should remain?

These questions should not be resolved through architectural speculation alone.

### 12.4 Principal Trade-Off

The architecture moves complexity from the LLM into the harness.

This trade-off is only worthwhile if it produces measurable improvements in:

- Reliability.
- Resource consumption.
- Adaptability.
- Objective satisfaction.
- Debuggability.
- Resumability.
- Small-model suitability.

A more elaborate architecture is not inherently a more capable architecture.

### 12.5 Implementation Baseline

Version 3.2 should serve as the integration baseline for Phase 0 and the subsequent initial implementation. The operation, dataflow, and strategy contracts retain the version 3.1 design; sections 3.5–3.10 and Appendix B specify how they attach to RainBox.

The RFC intentionally describes both near-term and later capabilities.

However, the implementation roadmap determines when those capabilities should be introduced.

A mechanism being documented in the RFC does not imply that it must be implemented immediately.

Further specification changes should generally be motivated by:

- Implementation blockers.
- Measured performance problems.
- Incorrect architectural assumptions.
- Benchmark failures.
- Security or correctness defects.
- Newly discovered operational requirements.

The next development activity should be baseline measurement rather than another speculative architecture revision.

---

## 13. Conclusion

RainBox should add an objective-driven, adaptive execution layer to its existing process-supervised architecture, while retaining the current assistant until comparisons justify changing its execution path.

Its defining characteristic should be the ability to revise its own execution strategy as reality becomes better understood.

The WBS represents the current understanding of the work required.

Typed operation contracts make work executable.

Late-bound inputs allow execution to produce information needed by subsequent activities.

Compatibility-driven workers perform bounded transformations.

Structured signals communicate discoveries and failures.

The deterministic harness maintains consistency and controls execution.

Hypotheses make expectations explicit.

Observations expose discrepancies.

Strategy revisions correct the current approach.

Calibration data informs future approaches.

RainBox should not attempt to predict its entire execution workflow before work begins.

It should begin with a sufficiently credible strategy, make progress, observe the consequences, and revise its understanding when necessary.

A failed assumption is not merely an execution error. It is evidence.

A strategy revision is not merely a recovery mechanism. It is a record of changing understanding.

An execution history is not merely a log. It is a potential empirical dataset.

RainBox should apply its own methodology to its development: propose an architecture, test its assumptions, observe the results, and revise the architecture accordingly.

**The objective remains stable. The strategy evolves. The experience accumulates.**

---

# Appendix A — End-to-End Worked Example

## A.0 First Integration Experiment Using an Existing Capability

Before implementing the hypothetical incident connectors below, execute an explicitly supplied read-only package through the real RainBox queue. In a sandbox workspace, create a small `sample.txt` fixture with known bytes and admit the objective: "Read sample.txt and return its contents."

```yaml
execution_mode: fast_path
strategy_version: 0
wbs_revision: 1

work_packages:
  - logical_id: WP001
    revision_id: WP001-R1
    kind: leaf
    type: execute_tool
    operation: workspace_read_command
    operation_version: 1
    typed_input:
      command: cat sample.txt
    output_slots:
      observation:
        artifact_type: rainbox_observation.v1
```

`workspace_read_command` exists; its versioned WBS adapter and `rainbox_observation.v1` schema are proposed. The schema preserves `{ok, text, data}` and relevant source/truncation metadata. The file must be inside the workspace allowed by `source/tools/workspace_policy.py`, not an arbitrary repository or user path. Retain `command_policy.py` validation and non-shell execution.

The coordinator reserves an attempt and enqueues it to `wbs_worker` in one transaction. The supervisor spawns that role; it validates the reservation, runs the guarded read adapter, and returns a typed result through `Journal`. The supervisor routes completion to `wbs_coordinator`, which accepts it once and publishes the observation. A deterministic fixture comparison validates the required bytes; any output truncation must fail that full-content criterion rather than silently pass. An idempotent result publication through the experiment endpoint completes delivery.

This experiment needs no planner, semantic evaluator, chat-room worker, or new integration credentials. Repeat it with duplicate delivery, a denied path, a worker interruption, and a coordinator restart. The tests must show explicit failure/recovery and no duplicate accepted output. A later flat-planning experiment can bind the same observation to `reason_over_artifacts`; that operation and its schema must be implemented before it is offered to the planner.

## A.1 Scenario

The user requests:

> Investigate why incident INC042 occurred and produce a supported explanation without modifying the production environment.

For this illustrative example, assume RainBox has access to registered read-only operations for:

- Looking up incident records.
- Retrieving diagnostic API information.
- Retrieving monitoring metrics.
- Retrieving deployment history.

These interfaces are hypothetical.

The example demonstrates runtime contracts and execution semantics rather than claiming that these integrations already exist.

Each hypothetical worker below still uses the coordinator → inbox → supervised role → journal → coordinator protocol from section 3.7. Planning and evaluation calls use the same transport and model-group accounting. They are not direct service calls from the supervisor.

## A.2 Registered Operations

Before the planner is invoked, the harness exposes the relevant registered operations.

| Operation | Worker implementation | Required input | Output |
|---|---|---|---|
| `identify_service` | Deterministic | Incident identifier | Service identity |
| `fetch_diagnostic_data` | Deterministic | Service identifier and time window | Diagnostic snapshot |
| `fetch_metrics` | Deterministic | Service identifier, metric names, and time window | Metrics snapshot |
| `fetch_deployment_history` | Deterministic | Service identifier and time window | Deployment history |
| `reason_over_artifacts` | LLM | Artifact collection, instructions, and registered output schema | Structured reasoning result |
| `compose_report` | LLM | Investigation findings | Investigation report |
| `evaluate_acceptance_criteria` | LLM or deterministic validator | Objective and candidate deliverable | Objective evaluation |

For this example, the registered artifact schemas include:

```text
service_identity.v1
diagnostic_snapshot.v1
metrics_snapshot.v1
deployment_history.v1
investigation_findings.v1
investigation_report.v1
objective_evaluation.v1
```

The `reason_over_artifacts` operation accepts an artifact collection containing registered artifact types and a registered output schema identifier.

It does not require separate operations for diagnostic analysis, evidence synthesis, or candidate explanation evaluation.

The planner expresses those differences through instructions.

## A.3 Objective

```yaml
objective_id: OBJ001

typed_inputs:
  incident_id: INC042

desired_outcome: >
  Supported explanation of the service failure.

constraints:
  - production_environment_read_only

acceptance_criteria:
  - id: C001
    description: Relevant evidence is identified.

  - id: C002
    description: Candidate explanations are evaluated.

  - id: C003
    description: Verified facts and hypotheses are distinguished.

  - id: C004
    description: An investigation report is produced and delivered.
```

## A.4 Strategy v1

The initial planner invocation produces a strategy based on the hypothesis that diagnostic API data will be accessible.

```yaml
strategy_version: 1
wbs_revision: 1

approach: >
  Investigate the affected service using its diagnostic API.

assumptions:
  - id: A001

    statement: >
      Diagnostic API data is accessible using the
      currently authorized credentials.

work_packages:
  - revision_id: WP001-R1
    type: inspect_artifact
    operation: identify_service

    typed_input:
      incident_id: INC042

    output_slots:
      service_identity:
        artifact_type: service_identity.v1

  - revision_id: WP002-R1
    type: retrieve_information
    operation: fetch_diagnostic_data

    typed_input:
      window_minutes: 60

    input_bindings:
      service_id:
        from_work_package: WP001-R1
        output_slot: service_identity
        field: service_id

    relied_on_assumptions:
      - A001

    output_slots:
      diagnostic_data:
        artifact_type: diagnostic_snapshot.v1

  - revision_id: WP003-R1
    type: general_reasoning
    operation: reason_over_artifacts

    instructions: >
      Analyze the diagnostic information. Identify
      relevant observations, candidate explanations,
      and remaining uncertainties.

    typed_input:
      output_schema_id: investigation_findings.v1

    input_bindings:
      artifacts:
        diagnostic_data:
          from_work_package: WP002-R1
          output_slot: diagnostic_data

    output_slots:
      findings:
        artifact_type: investigation_findings.v1

  - revision_id: WP004-R1
    type: generate_content
    operation: compose_report

    input_bindings:
      findings:
        from_work_package: WP003-R1
        output_slot: findings

    output_slots:
      final_report:
        artifact_type: investigation_report.v1
        final_candidate: true
```

The registered input contract for `reason_over_artifacts` permits a named mapping of artifacts. The harness resolves the individual references into that mapping.

The harness validates the proposal and activates the initial strategy.

Only WP001 is immediately ready.

## A.5 Service Identification

A deterministic incident lookup worker executes WP001.

Resolved input:

```json
{
  "incident_id": "INC042"
}
```

Output artifact:

```yaml
artifact_id: ART001
artifact_type: service_identity.v1

content:
  service_id: billing-api
  incident_id: INC042
```

Execution result:

```yaml
execution_attempt_id: ATT001
work_package_revision: WP001-R1
outcome: succeeded

outputs:
  service_identity: ART001

resource_usage:
  llm_calls: 0
  tool_calls: 1
```

The harness resolves the `service_id` binding for WP002.

No planner invocation is required.

## A.6 Diagnostic Retrieval

WP002 receives:

```json
{
  "service_id": "billing-api",
  "window_minutes": 60
}
```

Before execution, the relevant hypothesis is registered.

```yaml
hypothesis_id: H001
strategy_version: 1
work_package_revision: WP002-R1

prediction:
  expected_outcome: diagnostic_data_retrieved
  probability: 0.85

evaluation_criterion: >
  The authorized diagnostic request returns
  a valid diagnostic snapshot.
```

The deterministic API worker executes the request.

The response is HTTP 403.

```yaml
execution_attempt_id: ATT002
work_package_revision: WP002-R1

outcome: permission_denied

observations:
  - id: OBS001
    type: http_response
    http_status: 403

signals:
  - kind: required_resource_unavailable
    resource: diagnostic_api
    scope: current_authorized_request

resource_usage:
  llm_calls: 0
  tool_calls: 1
```

The observation establishes that the attempted request was denied.

It does not establish that all diagnostic endpoints are permanently unavailable or why access was denied.

H001 is contradicted because its explicitly defined expected retrieval outcome did not occur.

The harness cannot continue through the current diagnostic path.

It requests a strategy revision without attempting unauthorized access.

## A.7 Strategy v2

The planner receives the objective, current strategy, retained service identity, failed retrieval observation, and remaining budget.

It proposes an alternative evidence source.

```yaml
strategy_version: 2
wbs_revision: 1

approach: >
  Investigate the incident using monitoring metrics
  and deployment history.

retained_work:
  - WP001-R1

superseded_work:
  - WP002-R1
  - WP003-R1
  - WP004-R1

new_work:
  - revision_id: WP005-R1
    type: retrieve_information
    operation: fetch_metrics

    typed_input:
      window_minutes: 60
      metric_names:
        - error_rate
        - request_latency

    input_bindings:
      service_id:
        from_artifact: ART001
        field: service_id

    output_slots:
      monitoring_metrics:
        artifact_type: metrics_snapshot.v1

  - revision_id: WP006-R1
    type: retrieve_information
    operation: fetch_deployment_history

    typed_input:
      window_minutes: 1440

    input_bindings:
      service_id:
        from_artifact: ART001
        field: service_id

    output_slots:
      deployment_history:
        artifact_type: deployment_history.v1

  - revision_id: WP007-R1
    type: general_reasoning
    operation: reason_over_artifacts

    instructions: >
      Compare monitoring metrics with deployment history.
      Identify candidate explanations for the incident.
      Evaluate supporting and conflicting evidence.
      Distinguish observed temporal relationships from
      established causal relationships.

    typed_input:
      output_schema_id: investigation_findings.v1

    input_bindings:
      artifacts:
        monitoring_metrics:
          from_work_package: WP005-R1
          output_slot: monitoring_metrics

        deployment_history:
          from_work_package: WP006-R1
          output_slot: deployment_history

    output_slots:
      findings:
        artifact_type: investigation_findings.v1

  - revision_id: WP004-R2
    supersedes: WP004-R1
    type: generate_content
    operation: compose_report

    input_bindings:
      findings:
        from_work_package: WP007-R1
        output_slot: findings

    output_slots:
      final_report:
        artifact_type: investigation_report.v1
        final_candidate: true
```

The harness validates the proposal and activates strategy v2.

The completed service identification remains reusable.

WP007 uses the same registered semantic operation as WP003. Its task-specific behavior is expressed through instructions and input artifacts.

No new operation registration is required.

## A.8 Monitoring Metrics Retrieval

The harness resolves the exact input for WP005.

```json
{
  "service_id": "billing-api",
  "window_minutes": 60,
  "metric_names": [
    "error_rate",
    "request_latency"
  ]
}
```

A deterministic worker retrieves the requested metrics.

Illustrative output:

```yaml
artifact_id: ART002
artifact_type: metrics_snapshot.v1

content:
  service_id: billing-api

  observations:
    - metric: error_rate
      previous_value: 0.01
      observed_value: 0.37
      observed_at: "2026-12-06T14:12:00Z"

    - metric: request_latency
      aggregation: p95
      unit: milliseconds
      previous_value: 120
      observed_value: 1800
      observed_at: "2026-12-06T14:12:00Z"
```

The operation requires no LLM invocation because the parameters are fully resolved.

## A.9 Deployment History Retrieval

The harness resolves the exact input for WP006.

```json
{
  "service_id": "billing-api",
  "window_minutes": 1440
}
```

A deterministic worker retrieves deployment history.

Illustrative output:

```yaml
artifact_id: ART003
artifact_type: deployment_history.v1

content:
  service_id: billing-api

  events:
    - deployment_id: DEP017
      deployed_at: "2026-12-06T14:10:00Z"
      change_category: configuration
```

WP007 becomes ready when both required artifacts are available.

## A.10 Evidence Interpretation

A reasoning worker receives the resolved artifact mapping containing ART002 and ART003, the planner's instructions, and the registered `investigation_findings.v1` output schema.

It identifies the configuration change as a leading candidate explanation.

It does not claim that temporal correlation establishes causation.

```yaml
artifact_id: ART004
artifact_type: investigation_findings.v1

content:
  verified_observations:
    - Error rate increased at 14:12 UTC.
    - Request latency increased at 14:12 UTC.
    - A configuration deployment occurred at 14:10 UTC.

  candidate_explanations:
    - description: >
        The configuration deployment contributed
        to the service failure.

      status: supported_but_unconfirmed

    - description: >
        A concurrent infrastructure or dependency
        failure caused the observed degradation.

      status: unresolved

  unresolved_uncertainties:
    - Exact failure mechanism remains unknown.
    - Diagnostic API evidence was unavailable.
    - Alternative causes have not been conclusively excluded.
```

If the evidence reveals that additional work is necessary, the worker may return a structured request for decomposition or replanning.

Otherwise, WP004-R2 becomes ready.

## A.11 Report Generation

A content-generation worker produces the investigation report.

```yaml
artifact_id: ART005
artifact_type: investigation_report.v1

derived_from:
  - ART004

final_candidate: true
```

The harness detects the final candidate and enqueues objective evaluation.

## A.12 Objective Evaluation

The evaluator operates as a normal workbench worker.

```yaml
revision_id: WP008-R1
type: evaluate_objective
operation: evaluate_acceptance_criteria

typed_input:
  objective_id: OBJ001

input_bindings:
  candidate_report:
    from_artifact: ART005

output_slots:
  evaluation:
    artifact_type: objective_evaluation.v1
```

The absence of a `field` property means the binding resolves to the complete typed report payload.

The evaluator determines whether the report meets the original acceptance criteria.

```yaml
outcome: satisfied_pending_delivery

criteria:
  - criterion_id: C001
    status: satisfied

  - criterion_id: C002
    status: satisfied

  - criterion_id: C003
    status: satisfied

  - criterion_id: C004
    status: pending_delivery

limitations:
  - The exact causal mechanism remains unconfirmed.
```

The objective requires a supported explanation with disclosed uncertainties, not absolute certainty.

The harness verifies that mandatory constraints have been respected, delivers the report, and records successful delivery.

The job then transitions to completed.

## A.13 Illustrative Invocation Budget

| Operation | LLM calls | Domain tool calls |
|---|---:|---:|
| Initial planning | 1 | 0 |
| Incident lookup | 0 | 1 |
| Diagnostic retrieval | 0 | 1 |
| Strategy revision | 1 | 0 |
| Monitoring metrics retrieval | 0 | 1 |
| Deployment history retrieval | 0 | 1 |
| Evidence interpretation | 1 | 0 |
| Report generation | 1 | 0 |
| Objective evaluation | 1 | 0 |
| Total | 5 | 4 |

The zero-LLM operations are possible because each deterministic worker receives fully resolved machine-readable parameters.

The budget assumes:

- Both planner proposals are structurally valid on their first attempt.
- Registered read-only interfaces exist.
- Worker operations require no additional semantic parameter resolution.
- No further validation or strategy revision is necessary.
- Report delivery is performed directly by the harness without an additional LLM invocation.

These are illustrative invocation counts, not measured benchmark results.

Token consumption, financial cost, and wall-clock latency must be collected experimentally.

The equivalent ReAct execution must be measured using the same capabilities and evaluation criteria.

## A.14 Resulting Calibration Data

The execution produces:

- An initial prediction about diagnostic retrieval.
- An observed contradiction.
- Actual tool-call counts.
- A recorded strategy revision.
- Evidence that completed service identification was reusable.
- Observations from alternative information sources.
- A final objective evaluation.
- Total resource consumption.

The system retains both the failed approach and the successful recovery.

The cause of the denied diagnostic request remains unresolved.

The learning plane must not automatically assign blame to the planner, worker, credentials, or external service.

## A.15 Alternative Failure Trace: Runtime Binding Failure

Consider a variation in which WP001 returns a service identity artifact without the `service_id` field.

If the producer's output contract requires that field, its output is rejected during artifact registration.

However, a source artifact may legitimately conform to its own schema while failing a stricter downstream input requirement.

For example, a broader service lookup schema may permit a nullable identifier:

```yaml
artifact_id: ART001
artifact_type: service_lookup_result.v1

content:
  service_id: null
  incident_id: INC042
```

If a downstream operation requires a non-null service identifier, the harness cannot make that work package ready.

It records:

```yaml
work_package_revision: WP002-R1
state: invalid_resolved_input

error:
  input_name: service_id
  source_artifact: ART001
  reason_code: non_nullable_input_required
```

The harness may request a local refinement that introduces a service disambiguation operation.

Alternatively, the planner may revise the strategy to investigate the incident using another available identifier.

The original observation remains in the execution history.

No worker is asked to execute an invalid input, and no fabricated service identifier is introduced.

This alternative trace is separate from the invocation budget in A.13.

---

# Appendix B — Persistence and Entity Model

## B.1 Operational Entities

Use RainBox's existing PostgreSQL connection and Flask-SQLAlchemy models. WBS is a new domain in that database, not a separate persistence stack.

| Entity | Purpose |
|---|---|
| Job | Persistent execution instance |
| Objective revision | Authoritative user outcome and constraints |
| Acceptance criterion | Evaluation condition |
| Strategy version | Immutable overall approach or reserved fast-path version |
| WBS snapshot | Immutable decomposition under a strategy |
| Work package revision | Immutable unit of intended work |
| WBS membership | Associates packages with hierarchical snapshots |
| Operation contract | Code-owned input/output schemas; persist identifier, version, and definition hash used by each attempt |
| Artifact schema | Code-owned artifact validation contract; persist schema version with each artifact |
| Input binding | Defines late-bound package inputs |
| Binding resolution record | Records resolved inputs and binding failures |
| Output publication | Associates output slots with artifacts |
| Assumption | Condition affecting strategy viability |
| Hypothesis | Immutable testable prediction |
| Observation | Recorded execution outcome |
| Semantic signal | Structured worker or validator assertion |
| Environment fact revision | Versioned shared contextual claim |
| Fact verification record | Evidence and procedure supporting fact promotion |
| Artifact | Immutable retrieved or generated material |
| Artifact lineage | Records input, assumption, and output relationships |
| Execution attempt | Individual worker invocation |
| Resolved input snapshot | Exact parameters supplied during execution |
| Validation result | Assessment of output or hypothesis |
| Strategy revision record | Reason and evidence for a strategy change |
| WBS refinement record | Reason and changes for local refinement |
| Resource ledger | Accumulated execution resource consumption |
| Execution event | Historical state transition |
| Suspension record | Outstanding input or resource requirements |

Not every conceptual entity requires a separate database table.

The initial implementation may combine closely related entities using structured JSON columns where appropriate.

In particular, binding failures, verification events, and strategy revision details may initially be represented as typed execution events.

### B.1.1 Minimal Physical Model and Existing Record Links

The following table names are proposed. Phase 1 needs only jobs, leaf package revisions, attempts, artifacts/publications, and events; introduce strategy/WBS tables with planned execution. Objective criteria, bindings, resolved inputs, and structured usage can initially live in versioned JSONB documents rather than one table per conceptual noun.

| Proposed table | Key data and relationships |
|---|---|
| `wbs_job` | UUID, current state/version, objective snapshot, mode, budget reservations/totals; optional room, source message, initiating assistant run, and kanban task references |
| `wbs_package_revision` | UUID, logical package UUID, job UUID, operation/version, immutable specification and bindings |
| `wbs_attempt` | UUID, job/package/worker references, nullable journal UUID until start, state, resolved input snapshot, result checkpoint, timestamps, usage and acceptance marker |
| `wbs_artifact` | UUID, immutable payload or durable content reference, hash, schema version, provenance, producing attempt |
| `wbs_output_publication` | Accepted attempt, package revision and named slot → artifact; preserve historical publications when a later attempt is accepted |
| `wbs_event` | UUID, job UUID, timestamp, event type, actor/attempt references, typed event payload; deterministic ordering independent of UUID value |
| `wbs_strategy` / `wbs_snapshot` | Later: immutable approach and package membership, with a guarded current pointer on the job |

Enforce one active attempt per job for the sequential implementation, unique dispatch/start/accept identities, and valid reference ownership. Use database constraints plus guarded transitions; do not rely solely on validation performed before another transaction can modify state. Events and current-state changes commit together. Registry code remains authoritative: persisted contract snapshots are for reproduction, not dynamically executable registrations.

`Journal` stays the queue lifecycle record; domain tables hold the detailed trace. Existing `AssistantRun`/`AssistantStep`, `KanbanTaskEvent`, `HousekeepingJob`, and `LlmCall` records retain their meanings. Add explicit links instead of duplicating their data or inventing assistant turns for worker calls. Preserve source/attempt history when an optional UI record is removed; define retention and deletion behavior deliberately.

Add new models in `source/db/models.py`, helpers in `source/db/wbs.py`, and facade exports in `source/db/__init__.py`. Follow the existing `init_db` pattern for fresh tables and explicit idempotent schema upgrades; `create_all()` alone cannot alter an existing table. Exercise upgrades and recovery against `rainbox_claude` through the repository test setup, never experimental SQL against `rainbox_production`.

## B.2 Analytical Entities

Learning-plane representations may be implemented as analytical views, materialized views, or dedicated derived tables.

| Analytical entity | Purpose |
|---|---|
| Capability metric | Historical performance by operation and worker |
| Calibration sample | Associates a prediction with an evaluated outcome |
| Calibration aggregate | Summarizes predictive accuracy |
| Strategy outcome record | Associates strategy revisions with subsequent results |
| Failure pattern | Groups recurring observed failure signatures |
| Benchmark run | Records comparative architecture evaluations |
| Causal experiment | Records controlled replay or fault-injection experiments |

These analytical representations are derived from operational history.

They do not directly control active job execution.

Validated empirical priors may be published through a restricted interface for use by planners and schedulers.

Reuse existing `source/benchmarks/` subprocess harnesses, `source/evals/` comparison infrastructure where their case models fit, and `/activity` call data. New WBS objective/fault cases need explicit schemas and scorers; the current chat/memory eval case types do not automatically evaluate job completion. Keep job events and predictions as the source for derived calibration data. Schedule bounded post-job analysis through an explicitly extended housekeeping job type, or a registered analysis role triggered by cron for larger batches; neither exists for WBS yet. A post-turn summary is not a strategy revision or completion verdict.

## B.3 Persistence Principles

- Historical strategy versions are immutable.
- WBS snapshots are immutable.
- Work package revisions are immutable.
- Historical predictions are immutable.
- Execution events are append-only under normal operation.
- Artifact lineage is explicitly recorded.
- Current job state is materialized for efficient access.
- Strategy and WBS activation are transactional.
- Resolved inputs are retained with execution attempts.
- Binding failures are recorded even when no worker executes.
- Environment fact promotions retain verification provenance.
- External operations have durable execution records.
- Fast-path and planned work share the same persistence model.
- Retention and deletion requirements override indefinite historical retention.

The initial implementation does not require a fully generalized event-sourcing framework.

A conventional relational model with an append-only event table should be sufficient.

---

# Appendix C — Hypothesis Tracking and Empirical Learning

## C.1 Plans as Hypotheses

Every strategy contains beliefs about the environment, available capabilities, required effort, and likely outcomes.

Execution tests these beliefs against reality.

Examples include:

- A required resource is available.
- An information source contains relevant evidence.
- A worker can complete a particular operation.
- A proposed implementation satisfies a constraint.
- A task can be completed within a given budget.
- A particular strategy is likely to satisfy the objective.

Important expectations should be recorded before execution.

## C.2 Assumptions Versus Hypotheses

An assumption represents a condition under which a strategy is considered viable.

A hypothesis represents a testable prediction about an outcome.

Not every assumption needs to be expressed probabilistically.

The system should not require an LLM to invent numerical confidence values for every expectation.

When numerical predictions are generated, their source and evaluation criteria must be recorded.

## C.3 Immutable Predictions

A prediction must be recorded before its corresponding outcome becomes known.

```yaml
hypothesis_id: H017
strategy_version: 1
work_package_revision: WP004-R1

prediction:
  expected_outcome: documentation_retrieved
  probability: 0.85
  estimated_tool_calls: 3

prediction_source:
  model: planner-model
  prompt_version: planner-v1
```

Historical predictions must not be rewritten after execution.

A revised prediction is a new record.

This prevents retrospective rationalization from replacing empirical evaluation.

## C.4 Observations

Observations record what actually happened.

```yaml
observation_id: OBS042
hypothesis_id: H017
execution_attempt_id: ATT021

actual_outcome: retrieval_failed
http_status: 403
actual_tool_calls: 1

evidence_ids:
  - E023
```

Observations should distinguish:

- Direct measurements.
- Tool results.
- User feedback.
- Model-generated interpretations.
- Independent validation results.

An unsuccessful outcome does not necessarily establish why the operation failed.

## C.5 Causal Attribution

Causal attribution is itself a hypothesis.

```yaml
attribution:
  observation_id: OBS042
  status: unresolved

  candidate_causes:
    - missing_permissions
    - incorrect_endpoint
    - expired_credentials
    - external_service_failure
```

Possible contributing factors include:

- Incorrect planning.
- Invalid assumptions.
- Poor decomposition.
- Incomplete context.
- Incorrect worker selection.
- Insufficient model capability.
- Tool malfunction.
- Environmental changes.
- Missing permissions.
- Ambiguous acceptance criteria.
- Invalid runtime bindings.
- Unsupported operation contracts.
- Incorrectly promoted environment facts.

RainBox must not automatically interpret a failed work package as evidence that its worker is incompetent.

Speculative attribution must remain distinguishable from independently supported attribution.

## C.6 Two Feedback Loops

RainBox has two independent feedback loops.

**Short-term feedback loop**

```text
Generate strategy
    ↓
Execute work
    ↓
Observe reality
    ↓
Revise strategy
    ↓
Continue execution
```

**Long-term feedback loop**

```text
Record prediction
    ↓
Execute work
    ↓
Record observation
    ↓
Evaluate discrepancy
    ↓
Analyze historical outcomes
    ↓
Improve future predictions
```

The short-term feedback loop improves the current job.

The long-term feedback loop improves future jobs.

## C.7 Calibration Dataset

RainBox should retain both successful and unsuccessful predictions.

Recording only discrepancies would introduce selection bias.

| Prediction | Observation | Potential learning |
|---|---|---|
| Resource is available | Observed availability | Environmental priors |
| Worker can perform task | Validated execution outcome | Capability assessment |
| Task requires three calls | Actual call count | Effort estimation |
| Task requires ten seconds | Actual duration | Duration estimation |
| Artifact satisfies criteria | Validation result | Quality prediction |
| Strategy is sufficient | Objective satisfaction | Planning effectiveness |
| Assumption is unlikely to fail | Observed assumption outcome | Risk estimation |
| Fast-path execution is sufficient | Escalation outcome | Planning-depth selection |
| Required runtime inputs are obtainable | Binding-resolution outcome | Dataflow planning quality |

Unresolved and censored observations must remain distinguishable from confirmed successes and failures.

A cancelled work package does not necessarily establish whether its original prediction was incorrect.

A superseded strategy does not automatically establish that the strategy would have failed under every possible execution.

## C.8 Empirical Capability Registry

RainBox may develop an empirical understanding of its workers and tools.

```yaml
capability: documentation_retrieval
operation: fetch_documentation

worker_version: retrieval-worker-v3
model_version: model-x

execution_environment: restricted_network

attempts: 120
validated_successes: 91
validated_failures: 18
unresolved_outcomes: 11

median_tool_calls: 3
```

These statistics should inform future planning and routing.

However, historical success rates must not be treated as universally applicable.

Performance may vary with:

- Task complexity.
- Input quality.
- Execution environment.
- Available permissions.
- Model version.
- Worker implementation.
- Prompt version.
- Tool availability.

The registry should preserve the conditions under which observations were collected.

Reported success rates should clearly define their denominators and treatment of unresolved outcomes.

## C.9 Credit Assignment Experiments

Ordinary execution logs often cannot establish causal responsibility.

Where practical, controlled experiments may isolate contributing factors:

- Repeat a task with a different worker.
- Provide the same worker with improved context.
- Compare alternative strategies.
- Replace an unreliable tool.
- Inject a known failure.
- Execute equivalent operations using different models.

These experiments must occur in isolated replay or test environments.

They must not automatically repeat production operations or external side effects.

Controlled experiments may provide stronger causal evidence than retrospective LLM interpretations.

## C.10 Data Sparsity and Non-Stationarity

RainBox's components will evolve.

Historical results collected under an old model, prompt, or worker implementation may not accurately describe current behavior.

Calibration records should include:

- Model identifier and version.
- Prompt version.
- Worker version.
- Operation contract version.
- Artifact schema version where relevant.
- Tool version where available.
- Execution environment.
- Observation date.
- Evaluation method.

Initial statistical estimates should favor broad capability categories and conservative uncertainty bounds rather than excessively granular categories with insufficient observations.

More sophisticated models can be introduced when the dataset justifies them.

## C.11 Strategy Revision Dataset

The sequence of strategy versions provides a particularly valuable record.

```text
Objective
Initial strategy
Initial predictions
Executed work packages
Observed outcomes
Contradicted assumptions
Revision trigger
Revised strategy
Local WBS refinements
Final outcome
```

This dataset may support:

- Improved initial planning.
- Recognition of recurring failure patterns.
- Better task decomposition.
- Identification of overlooked prerequisites.
- Improved alternative strategy generation.
- Reuse of successful approaches.
- Avoidance of historically ineffective approaches.

A revised strategy is not automatically better training data.

Its quality must be established through subsequent execution and evaluation.

## C.12 Learning Without Fine-Tuning

RainBox should initially improve through relatively simple mechanisms:

- Empirical priors.
- Historical case retrieval.
- Statistical calibration.
- Capability-based routing.
- Duration estimation.
- Failure-pattern classification.
- Retrieval of previously successful strategies.

Fine-tuning and preference optimization are potential later applications.

The initial objective is to collect reliable data rather than immediately automate learning from every execution.

## C.13 Calibration Data Governance

Execution records may contain sensitive information.

The learning plane should distinguish between:

- Operational execution history.
- Aggregated capability statistics.
- Sanitized calibration examples.
- Training datasets.

Training datasets should exclude credentials, secrets, and unnecessary personal information.

Retention, access control, and deletion policies must be established before historical execution records are reused for model training.

Immutable history means that ordinary execution cannot retrospectively rewrite predictions. It does not imply that sensitive records must be retained indefinitely.

---

# Appendix D — Evaluation Framework and Implementation Roadmap

## D.1 Evaluation Strategy

Benchmarking must begin before substantial architectural changes.

The existing ReAct implementation provides the baseline.

Use `AssistantAgent` and its scripted-decision seam (`source/agents/assistant_fakes.py`) for deterministic integration cases, then the existing benchmark subprocess pattern for real-model comparisons. Preserve the baseline's actual language/criteria/audit/retrieval calls rather than comparing WBS against an imaginary bare decide loop. Record the model-group members, overrides, enabled capabilities, prompts, and policy settings for each run. Separate cold-process/model-loading costs, queue wait, execution, and background work where measurable.

Start with approximately 10–20 representative task scenarios.

Include:

- Trivial requests.
- Straightforward single-operation requests.
- Requests requiring several capabilities.
- Ambiguous requirements.
- Missing prerequisites.
- Incorrect initial assumptions.
- Unexpected tool failures.
- Contradictory evidence.
- Unavailable workers.
- Infeasible objectives.
- Interrupted executions.
- Requests requiring user clarification.

Run comparable scenarios using the same models, tools, permissions, and evaluation criteria wherever possible.

Repeat stochastic evaluations where appropriate.

The initial benchmark is a development instrument, not a statistically comprehensive evaluation.

Each implementation phase should be compared against the Phase 0 ReAct baseline using the relevant benchmark subset.

Where practical, retain a separate held-out task set to reduce the risk of optimizing exclusively for known benchmark scenarios.

## D.2 Execution KPIs

| KPI | Desired direction |
|---|---|
| Independently validated objective satisfaction | Increase |
| Cost per satisfied objective | Decrease |
| Total token consumption | Decrease |
| LLM invocation count | Decrease where appropriate |
| Wall-clock execution time | Decrease |
| Time to first useful action | Decrease |
| Time to first useful result | Decrease |
| Human intervention rate | Decrease where appropriate |
| Recovery after unexpected failures | Increase |
| Crash recovery success | Increase |
| Unauthorized external actions | Zero |

## D.3 Planning KPIs

| KPI | Desired direction |
|---|---|
| Initial strategy viability | Increase |
| Important prerequisites identified | Increase |
| Repeated failed strategies | Decrease |
| Unnecessary work packages | Decrease |
| Valid work reused across revisions | Increase |
| Replanning effectiveness | Increase |
| Invalid planner proposals | Decrease |
| Planner repair invocations | Decrease |
| Premature completion | Decrease |
| Meta-reasoning overhead | Decrease, subject to quality |

The number of strategy revisions and WBS refinements should be treated as diagnostic measurements rather than unconditional optimization targets.

A low revision count may indicate that the system is failing to recognize its mistakes.

## D.4 Compatibility and Dataflow KPIs

| KPI | Desired direction |
|---|---|
| Incorrect worker assignments | Decrease |
| Unexpectedly unassigned packages | Decrease |
| Compatibility matching overhead | Decrease |
| General-purpose fallback activation | Decrease as coverage improves |
| Runtime binding resolution failures | Decrease |
| Invalid artifact bindings | Decrease |
| Unnecessary parameter-resolution LLM calls | Decrease |
| Worker selection success | Increase |
| Unsupported planner-generated operations | Decrease |
| Binding failures correctly classified | Increase |
| Silent deadlocks | Zero |

## D.5 Fast-Path and Escalation KPIs

| KPI | Desired direction |
|---|---|
| Trivial requests requiring planner invocation | Decrease |
| Successful fast-path execution | Increase for suitable tasks |
| Unnecessary escalation | Decrease |
| Correct escalation following unexpected complexity | Increase |
| Previously completed work retained after escalation | Increase |
| Resource accounting discrepancies | Zero |

Escalation frequency alone is not a sufficient optimization target.

A low escalation rate may indicate that the system continues using an inadequate execution mode.

## D.6 Calibration KPIs

| KPI | Desired direction |
|---|---|
| Brier score | Decrease |
| Probability calibration error | Decrease |
| Duration estimation error | Decrease |
| Resource estimation error | Decrease |
| Capability prediction error | Decrease |
| Recurring known failure patterns | Decrease |

Calibration metrics should be evaluated on held-out or subsequently collected outcomes.

Measuring only historical fit would not establish improvement in future execution.

Probability calibration should only be evaluated where meaningful probabilities and sufficiently reliable outcome labels exist.

## D.7 Controlled Fault Injection

Fault injection should be used to evaluate self-correction.

Possible experiments include:

- Make a previously available tool unavailable.
- Change an environment fact during execution.
- Return an unexpected artifact schema.
- Deny access to a required resource.
- Interrupt a running job.
- Contradict an important assumption.
- Reject an apparently completed deliverable.
- Introduce an unsupported operation.
- Introduce an unresolved input binding.
- Return a null value for a required bound input.
- Return an artifact with a missing referenced field.
- Introduce a circular readiness dependency.
- Return a structurally invalid strategy proposal.
- Exhaust a fast-path resource budget before escalation.
- Inject untrusted content attempting to alter the objective.
- Attempt to promote an untrusted claim into a verified environment fact.
- Return an obsolete execution result after a strategy revision.
- Deliver the same attempt and completion envelope twice.
- Crash after dispatch commit, after worker output persistence, and between result routing enqueue and `mark_routed`.
- Restart with an orphaned coordinator invocation or worker journal.
- Stop a worker through `TurnStopped`, or recover a killed worker without `_routing`.
- Cancel a job while its package is queued or its result is arriving.
- Resume after a lost approval notification without executing the approved write twice.
- Disable an adapted capability or change a bound input before execution.
- Attempt to send a locally restricted artifact to a remote fallback model.

These experiments must run in controlled environments without unintended external side effects.

The objective is to evaluate whether RainBox identifies the problem, preserves valid completed work, revises its strategy, and either recovers or terminates appropriately.

## D.8 Implementation Roadmap

Each phase should produce a working experiment and be evaluated against the Phase 0 ReAct baseline.

Progression to subsequent phases depends on measured results.

### Phase 0 — Baseline and Instrumentation

Before changing the architecture:

- Establish a small benchmark suite.
- Reuse `AssistantRun`/`AssistantStep`, `llm_call`, and existing action/embedding timing; add only missing benchmark correlations and measurements.
- Record token consumption.
- Record LLM invocation counts.
- Record tool calls.
- Record wall-clock execution time.
- Record time to first useful action.
- Record objective satisfaction.
- Introduce controlled failure scenarios.
- Audit queue transaction boundaries, routing duplicates, stop behavior, and startup recovery against actual code.
- Capture existing capability policy behavior before extracting shared dispatch.

**Hypothesis:** the existing architecture's limitations can be measured sufficiently to support meaningful comparison.

**Exit criterion:** a reproducible baseline exists, with documented task outcomes and resource consumption.

This phase should begin before further speculative architectural refinement.

### Phase 1 — Minimal Workbench and Typed Operations

Implement:

- Persistent jobs.
- An initially disabled experiment admission path, without changing ordinary chat behavior.
- Registered `wbs_coordinator` and `wbs_worker` child roles using the current supervisor and queue.
- Registered operation contracts.
- A small read-only capability allowlist with shared guarded dispatch and versioned observation schemas.
- Typed leaf work packages.
- A small worker registry.
- Deterministic compatibility checks.
- Sequential scheduling.
- Structured execution results.
- Compatibility diagnostics.
- Explicit blocked and unassigned-work handling.
- Execution history.
- Global resource accounting.
- Harness-synthesized work packages using strategy version `0`.
- Atomic reservation/enqueue, duplicate start/result suppression, stale-result rejection, job stop, and restart reconciliation from section 3.8.
- Journal/activity correlation and a minimal inspectable job trace.

Do not introduce a general-purpose planner, hierarchical WBS, writes, or remote/private-data adapters yet. Existing kanban, assistant, and direct-chat paths remain intact.

The initial workbench can execute manually specified or deterministically synthesized work packages.

**Hypothesis:** compatibility-driven execution reduces orchestration demands without reducing objective satisfaction.

**Exit criterion:** representative bounded tasks execute reliably through the existing process runtime and workbench, including duplicate delivery, worker/coordinator crashes, restart, and cancellation. Capability-policy parity holds. Compare objective satisfaction, token consumption, invocation counts, and latency against the corresponding Phase 0 ReAct baseline.

### Phase 2 — Flat Planned Execution, Runtime Dataflow, and Evaluation

Introduce:

- Explicit structured objectives and acceptance criteria.
- A single planner.
- The registered `wbs_reasoner` role using existing structured model-group helpers, explicit model bindings, and complete attempt accounting.
- Initial strategy generation.
- A flat collection of typed leaf work packages.
- Named output slots.
- Late-bound input references.
- Whole-artifact and field-level bindings.
- Deterministic readiness checks.
- Explicit runtime binding failure states.
- Artifact registration and validation.
- Evaluation work packages.
- Basic planner proposal validation.
- An opt-in assistant admission capability and job inspection links, after the standalone experiment works.

Do not introduce hierarchical composite packages, recursive roll-up semantics, or progressive fast-path escalation in this phase.

A flat collection of planned work packages is sufficient to evaluate whether a planner can generate useful executable work and whether typed dataflow can eliminate unnecessary intermediate LLM invocations.

**Hypothesis:** externalizing strategy and runtime dataflow improves execution coherence and reduces context requirements.

**Exit criterion:** representative multi-step objectives complete through flat planned execution without requiring a planner invocation after every individual operation. Objective satisfaction, total tokens, invocation counts, wall-clock latency, and meta-reasoning overhead are compared against the corresponding Phase 0 ReAct baseline.

### Phase 3 — Adaptive Strategy Revision and Hierarchical WBS

Introduce:

- Immutable strategy versions.
- Immutable WBS snapshots.
- Composite and leaf package semantics.
- Hierarchical decomposition.
- Parent completion and output roll-up.
- Local refinement semantics.
- Assumption tracking.
- Structured semantic signals.
- Replanning triggers.
- Proposal acceptance invariants.
- Bounded planner-output repair.
- Preservation of completed work.
- Basic artifact lineage.
- Shared environment facts.
- Explicit fact verification and promotion.
- Repeated strategy detection.
- Suspension and resumption.
- Explicit clarification-to-job correlation and objective revision on changed user requirements.
- Progressive escalation from strategy version `0` to strategy version `1`.

Within this phase, adaptive strategy revision can first be tested using flat work packages. Hierarchical decomposition and progressive escalation can then be added incrementally.

Security controls required by enabled operations must already be present before those operations are exposed to live external environments. If writes are introduced here, first implement the existing write-intent ownership/notification integration described in section 11.5. Diary and other restricted-data adapters require cross-worker locality enforcement first. Neither is required to demonstrate read-only replanning.

**Hypothesis:** adaptive WBS execution improves recovery from unexpected conditions relative to ReAct.

**Exit criterion:** controlled failure scenarios demonstrate useful structural self-correction, preservation of valid completed work, and correct escalation without excessive coordination overhead. Recovery rate, objective satisfaction, resource consumption, revision effectiveness, and latency are compared against the corresponding Phase 0 ReAct baseline.

### Phase 4 — Hypothesis and Observation Collection

Introduce:

- Immutable pre-execution predictions.
- Structured observations.
- Outcome classifications.
- Prediction provenance.
- Uncertain causal attribution.
- Historical strategy revision datasets.
- Calibration data extraction.

Basic prediction and observation logging may be introduced earlier where inexpensive.

In particular, important predictions should be captured as soon as the relevant planning mechanisms begin producing them, rather than losing early calibration opportunities.

**Hypothesis:** normal operation produces sufficiently reliable data for empirical calibration.

**Exit criterion:** predictions and observations can be evaluated without relying solely on retrospective LLM interpretations.

### Phase 5 — Empirical Calibration

Introduce:

- Capability statistics.
- Resource estimation.
- Empirical priors.
- Historical case retrieval.
- Basic calibration models.
- Evidence-informed worker selection.
- Controlled replay experiments.

**Hypothesis:** historical execution experience improves future execution on held-out tasks.

**Exit criterion:** measurable improvement over uncalibrated planning or routing, with comparison to the Phase 0 baseline where applicable.

### Phase 6 — Advanced Execution

Introduce only where justified:

- Parallel execution within jobs.
- Cross-worker leases and fencing beyond the Phase 1 guarded attempt ownership.
- Coordinated cancellation of several in-flight workers beyond the Phase 1 sequential stop path.
- More sophisticated provenance traversal.
- Advanced scheduling.
- Additional specialist workers.
- Model-specific calibration.
- Automated sandboxed experiment generation.
- Potential fine-tuning datasets.

**Hypothesis:** additional execution complexity provides measurable benefits beyond the sequential architecture.

**Exit criterion:** improvements justify increased operational and implementation complexity.

## D.9 Architectural Decision Gates

Each phase should conclude with an explicit decision.

| Decision | Meaning |
|---|---|
| Continue | Evidence supports the architectural hypothesis |
| Revise | The approach shows promise but requires modification |
| Hold | Evidence is insufficient to justify additional complexity |
| Abandon | The proposed mechanism performs worse than simpler alternatives without compensating benefits |

The evaluation should explicitly reference measured results from the Phase 0 baseline where applicable.

Numerical acceptance thresholds should be established after baseline measurements and before evaluating the relevant proposed mechanism.

RainBox should not accumulate architectural mechanisms merely because they appear theoretically useful.

Each mechanism must earn its place through observed results.

## D.10 Immediate Next Steps

The next implementation activities should be:

1. Select the initial scenarios and capture the existing assistant's configuration, policy behavior, and telemetry.
2. Fill measurement gaps and record a reproducible Phase 0 baseline.
3. Define versioned read-only capability adapters and the shared guarded dispatch boundary.
4. Add minimal WBS tables, coordinator/worker roles, and transactional inbox dispatch with duplicate suppression and recovery.
5. Run Appendix A.0 through the real supervisor and inspect its linked journal, artifacts, and events.
6. Exercise crash/stop/duplicate cases, compare against the baseline, and decide whether to add flat planning.

Further architectural proposals should be informed by the resulting evidence.

---

# Appendix E — Risk Register

| Risk | Mitigation |
|---|---|
| Fragmented reasoning bureaucracy | Consolidate reasoning responsibilities and enforce coordination budgets |
| Excessive planning overhead | Fast-path execution and progressive escalation |
| Duplicate execution engines | Use one workbench for fast-path and planned execution |
| Duplicate RainBox runtime | Keep existing supervisor, inbox/journal transport, role registry, and providers |
| Capability policy drift | Shared guarded dispatch; parity checks before enabling each adapter |
| Lost or repeated queue delivery | Transactional dispatch, idempotent start/accept, and startup reconciliation |
| Stopped or killed attempts never notifying their job | Reconcile journals including stopped rows and recovery results without return addresses |
| Confusing assistant turns, kanban cards, and jobs | Separate domain identities with explicit references |
| Confirmed write executed twice | Consume the existing intent executor's recorded outcome; never redispatch it as a new effect |
| Private artifact escaping through model fallback | Apply data-locality policy to every receiving worker and candidate model |
| Schema rigidity | Small registered vocabulary and bounded general-purpose fallback |
| Operation registry proliferation | Generic semantic operations with task-specific instructions |
| Deterministic workers receiving prose-only instructions | Typed parameters and validated operation contracts |
| Missing runtime inputs | Explicit late-bound input references |
| Missing or nullable bound fields | Explicit runtime binding failure states |
| Invalid resolved inputs | Validate concrete inputs before worker claiming |
| Ambiguous artifact selection | Named output slots and immutable artifact references |
| Circular readiness dependencies | Validate active WBS dependency constraints |
| Silent deadlocks | Explicit blocked, binding-failed, waiting, and unassigned states |
| Excessive strategy version churn | Separate local WBS refinements from strategy revisions |
| Ambiguous composite completion | Explicit child completion and output publication contracts |
| Semantic reasoning leaking into the control plane | Structured worker and validator signals |
| Repeated invalid planner proposals | Hard acceptance invariants and bounded repair attempts |
| Repeated unsuccessful strategies | Strategy fingerprints and failure-aware revision policies |
| Context fragmentation | Shared environment facts and relevant evidence retrieval |
| Untrusted environment fact promotion | Proposed facts, authorized verification, and provenance preservation |
| Invalid artifact reuse | Immutable revisions, provenance, conservative revalidation |
| Obsolete results after stop or revision | Guarded attempt/version checks from Phase 1; additional fencing before parallelism |
| Unreliable confidence estimates | Optional probabilities and empirical calibration |
| Incorrect causal attribution | Separate observations from attribution hypotheses |
| Sparse historical data | Broad initial categories and conservative estimates |
| Changing model behavior | Versioned execution and prediction metadata |
| Prompt injection | Provenance, taint preservation, deterministic authorization |
| Unsafe historical replay | Isolated learning-plane experiments |
| Premature completion | Typed objective evaluation and mandatory completion conditions |
| Resource budget bypass through escalation | Continuous job-level resource accounting |
| Excessive implementation complexity | Benchmark-gated development |
| Overloaded initial implementation phases | Flat work packages before hierarchical WBS |
| Loss of user responsiveness | Incremental planning and observable progress |
| Endless specification refinement | Freeze an implementation baseline and prioritize empirical results |

---

# Appendix F — Revision History

## Version 1

Established the conceptual architecture:

- Compatibility-driven agents.
- Shared workbench.
- Adaptive WBS.
- Versioned strategies.
- Hypothesis-driven execution.
- Empirical calibration.

## Version 2

Strengthened engineering boundaries:

- Deterministic control plane.
- Separate execution and learning planes.
- Typed work package categories.
- Immutable work package revisions.
- Provenance tracking.
- Shared environment facts.
- Progressive escalation.
- Suspension and resumption.
- Security and trust classification.
- Sequential-first implementation.
- Benchmarking from Phase 0.

## Version 3

Resolved implementation-level contract ambiguities:

- Separated natural-language instructions from machine-readable operation parameters.
- Introduced registered operation input and output schemas.
- Defined named output slots and runtime input binding.
- Specified composite and leaf work package semantics.
- Separated strategy versions from local WBS refinements.
- Defined structured execution results and semantic signals.
- Placed artifact validation and objective evaluation on the workbench.
- Specified hard acceptance invariants for proposed revisions.
- Defined bounded repair behavior for invalid planner output.
- Clarified cumulative resource accounting across execution modes.
- Strengthened untrusted evidence handling.
- Restricted calibration experiments to isolated or authorized test environments.
- Separated operational and analytical persistence.
- Updated the worked example with executable parameter contracts.
- Restructured the proposal into a core engineering RFC and supporting appendices.

## Version 3.1

Resolved the remaining implementation-level inconsistencies:

- Consolidated semantic reasoning under generic registered operations with task-specific instructions.
- Defined an explicit operation registry for the worked example.
- Unified fast-path and planned execution through harness-synthesized work packages.
- Reserved strategy version `0` for unplanned execution.
- Defined explicit runtime binding and resolved-input failure semantics.
- Clarified that input binding field selection is optional.
- Distinguished whole-artifact bindings from individual field bindings.
- Introduced environment fact proposals and explicit verification-based promotion.
- Prevented untrusted evidence from silently becoming authoritative shared context.
- Reduced Phase 2 to flat planned execution with typed dataflow and evaluation.
- Deferred composite roll-up and progressive escalation to Phase 3.
- Added explicit comparisons against the Phase 0 ReAct baseline to implementation phase exit criteria.
- Added fault-injection scenarios for binding failures and unauthorized fact promotion.
- Clarified the distinction between deliverable evaluation and successful delivery.
- Established version 3.1 as the conceptual implementation baseline.

## Version 3.2

Aligned the proposal with RainBox's implementation on 2026-12-06:

- Located WBS orchestration above the existing POSIX supervisor and PostgreSQL inbox/journal transport.
- Defined short-lived coordinator/worker roles, trusted dispatch payloads, and typed result acceptance.
- Distinguished domain outcomes from queue completion and recorded actual routing/recovery limitations.
- Required transactional dispatch, duplicate suppression, stale-result checks, cancellation, and restart reconciliation in Phase 1.
- Mapped operation adapters to the current capability registry and preserved write, review, and data-locality boundaries.
- Kept WBS jobs distinct from assistant turns, kanban cards, global memory, and housekeeping jobs.
- Specified existing model-group, telemetry, database, settings, Flask/Jinja, and SSE integration points.
- Added a first integration experiment using the existing workspace-read capability.
- Revised the phased rollout to retain the ReAct baseline and gate new adapters on policy and recovery checks.

Version 3.2 remains an architectural proposal; this revision does not implement a WBS runtime.

Its performance, reliability, and suitability for small local models must be established through implementation and controlled experimentation.

The immediate priority is Phase 0: baseline measurement and instrumentation.

Further architectural revisions should be driven primarily by observed implementation behavior.
