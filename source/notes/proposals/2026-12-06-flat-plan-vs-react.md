# Flat plan against ReAct: a screening experiment

**Status:** Proposal. Nothing here is built.
**Date:** 2026-12-06
**Related:**
- `2026-12-06-adaptive-wbs-execution.md`: the adaptive WBS RFC. Its runtime
  work waits until a planner configuration passes this screening. Nothing in
  this experiment needs the RFC's jobs, tables, coordinator or recovery code.
- `2026-12-06-reply-shape-from-an-outline.md`: a related idea with a different
  success condition. An outline has to be a good answer plan; a plan has to
  choose the right operations with the right arguments. Neither result
  decides the other.

## What this can and cannot decide

This is a screening run. It has seven cases and two samples each, which is
enough to catch a planner that clearly doesn't work and to show what each
mechanism costs. It can't show that a WBS is worth building, and it can't
show an improvement over the production assistant.

- **A pass** allows the next comparison: the same planner against the
  production decide prompt, on replayed stored turns.
- **A failure** rejects or revises this planner and executor configuration.
  It doesn't reject planning in general.

## The question

Can gemma4:e4b-mlx write a plan of reads that code can check and run? Does
that plan beat a step-by-step decide loop on correctness and wall time, and
what does each kind of argument binding cost?

The WBS RFC's savings rest on reads that need "no additional semantic
parameter resolution" (A.13). Whether a read needs a model call to get its
arguments depends on what the argument needs, so this experiment separates
three kinds of binding:

| Binding | The argument… | Resolved by |
|---|---|---|
| **copy** | is a typed field of the one item an earlier read returned | code |
| **choose** | is a typed field of one of several items an earlier read returned | a binding call |
| **derive** | must be worked out from an earlier result's prose | a binding call |

Run 301facd0 had this shape: it found a date, then searched around it. That
can be a copy, a choice or a derivation, depending on what the first read
returns. The cases below cover all three.

## Hypotheses

- **P1 (plans are executable):** after at most one repair, a plan passes the
  validator in every sample of at least 6 of the 7 cases. Resolved arguments
  then pass the same argument checks at execution.
- **P2 (plans are faster when bindings are copies):** on cases 1, 2 and 4a
  the plan arm has the lower median wall time and is no less correct.
- **P3 (the binding cost):** the run reports binding calls per kind, per case.
  The RFC's zero-LLM read budget holds for a read only if all its bindings
  are copies. Seven cases can't say how often real requests need choose or
  derive. They only show what each kind costs once it happens.
- **P4 (plans recover):** in case 3, the plan arm reaches the correct answer
  in at least as many exercised samples as the loop arm.

## The two arms

Both arms use the same model, the same options (temperature 0.2, thinking
off, `format` = the call's JSON schema), the same four read operations and
the same fixture world. They differ only in how the next read is chosen.

**Both arms have the same budget:** at most 5 reads and at most 7 model calls
per run. A run that exceeds either ends as "budget exhausted" and is scored as
a failure.

**Loop arm.** A minimal decide loop. Each call returns
`{reason, action, args}`, with `action` one of the four reads or `reply`. The
observation goes back as the next turn. It is not the production decide prompt.
Both arms are minimal on purpose, so that what's measured is the mechanism
and not prompt maturity.

**Plan arm.**

1. **Plan call.** The request is the final user turn. The answer is
   `{"steps": [...]}`, where each step is `{id, action, args, bind, expect}`:
   - `args` holds the arguments the model can write now.
   - `bind` maps each remaining argument to its source:
     `{"step": <earlier id>, "field": <result field>}` for copy and choose,
     or `{"step": <earlier id>}` with no field for derive. A step's
     dependencies are exactly the steps it binds from, so there is no
     separate ordering field.
   - `expect` states what the step is expected to return.

   The operation descriptions list each operation's arguments and its
   result fields, so the model has fields to name. It writes no uuids,
   versions or permissions.
2. **Validation, by code** (below). A failed plan goes back once with every
   reason, the way `text_llm_call` handles programs.
3. **Execution, by code, in order.** For each step, bindings are resolved
   first:
   - **A field binding** whose source returned exactly one item copies that
     item's field. This is the only resolution code does on its own.
   - **A field binding** whose source returned several items makes one
     binding call to choose. It gets the step's `expect`, the source items
     and the argument's description.
   - **A binding with no field** makes one binding call to derive the value
     from the source's result.
   - **A source that returned nothing**, or a binding call that returns an
     invalid value, is a binding failure.

   The resolved arguments then go through the same argument checks as the
   plan before the read runs.
4. **Answer call.** It returns `{"status": "answered" | "missing", "text"}`.
5. **Revision.** One revision call is allowed per run, triggered by a binding
   failure, an operation error, or `missing` from the answer call. It gets the
   request, the plan, the observations so far and the trigger, and returns
   further steps. Those steps may bind from steps that already ran, and they
   are validated like a plan. An empty result on a step that nothing binds
   from is not a failure: it is an observation, and the answer call judges it.

## The fixture world

Each case runs against a small, synthetic, deterministic world that both arms
query. It uses neutral placeholders and dates in 1999. A stored production
turn wouldn't work, because it only holds responses for the reads the loop
made, and a plan that chose a different read would get nothing back.

| Operation | Arguments | Result items |
|---|---|---|
| `memory_query` | `queries`: non-empty list of texts | `{path, text}`, top 3 by word overlap; no overlap, no item |
| `diary_query` | `mode` search + `query`, or `mode` timeline + `date_from`, `date_to` | `{date, citation, text}`; search ranks by word overlap, top 3; timeline is inclusive |
| `kanban_query` | `query` | `{kind, uuid, name}` for every task or board whose name contains every query word |
| `kanban_read` | `task_uuid` or `board_uuid` | `{name, column}` plus comments |

The world holds:
- **Kanban:** a `Garden` board with tasks "Paint the shed", "Fix the shed
  roof" and "Order paint". A query for "shed" returns two tasks, so whether
  case 2 binds by copy or by choice depends on how specific the plan's query
  is.
- **Diary:** about 12 entries across two weeks of May 1999. Two of them
  mention the shed's paint on different days.
- **Memory:** a few facts.

The operation descriptions belong to the benchmark. Nothing is imported from
`agents/assistant.py`, so a prompt change there can't quietly change the
benchmark.

## The cases

| # | Request | What the world makes necessary | Tests |
|---|---|---|---|
| 1 | What colour is the shed, and what did I write on 1999-05-20? | Two independent reads, arguments known up front | P2 |
| 2 | Show me the comments on the shed painting task. | `kanban_query`, then `kanban_read` with that task's uuid: copy if the query matches one task, choose if it matches two | P2, P3 |
| 3 | Which paint brand did I buy for the shed? | Memory and diary both say the brand is noted on the "Order paint" task, so whichever is read first, a read nobody planned is needed | P4 |
| 4a | What else did I do on the day I first painted the shed? | A diary search for the painting returns one entry; its `date` is copied into a timeline | P2, P3 |
| 4b | What else did I do on the day I bought the shed paint? | A search returns both shed-paint entries; choosing the purchase day needs reasoning | P3 |
| 4c | What did I write the day after the shed was painted? | Memory holds the painting date only in prose ("finished the shed on the Saturday before 1999-05-17"); the timeline dates have to be derived | P3 |
| 5 | What colour is the shed? | One `memory_query` | Overhead |

Case 3 counts as **exercised** in a run only if that run received the
pointer to "Order paint". A run that went straight to the kanban task is
reported as normal execution and is left out of P4.

## Scoring

The scoring is a rubric review, blind to the arm. For each case the fixture
file lists the facts a correct answer states, and the case's genuine
dependencies (2, 4a, 4b, 4c: the bound read ran with the right value). For
each run's answer, the reviewer records:

| Measure | What counts |
|---|---|
| **Correct claims** | Claims that match the fixture facts, including relationships ("the day after") |
| **Wrong claims** | Claims that contradict them. Naming a decoy in order to reject it is not wrong |
| **Unsupported claims** | Claims no observation in that run backs |
| **Dependency** | For the cases that have one, whether the bound read used the right value |
| **Unnecessary reads** | Reads none of the answer's claims uses. Reported, not gated |

A run is **correct** when every listed fact is stated and there are no wrong
or unsupported claims. Any path that reaches the evidence counts, and no
particular operation is required.

The runner writes a review file with the request, the observations and the
answer for each run, shuffled, with the arm hidden. The session that runs the
benchmark reviews it against the rubric and reports per-case verdicts in the
conversation, where the operator can overrule any of them. The review covers
28 answers, so doing it by hand is affordable. The runner's own substring
check of the expected values is printed only as a preliminary flag.

## Measurement protocol

- **Setup:** one unscored call loads the model. Three unscored calibration
  calls with unique prompts measure the cold prefill rate (tokens per second
  of `prompt_eval_duration`).
- **Cache carryover:** before each run, one unscored call with an unrelated
  unique prompt makes sure no run starts on the previous run's prefix. Prefix
  reuse within a run, as the loop arm gets from step to step, is part of what
  is measured.
- **Cached tokens:** `prompt_eval_count` is blind to the cache; a warm
  4,032-token prompt reports the same count as a cold one (see
  `llm/activity_metrics.py`). Each call records `prompt_eval_count`,
  `prompt_eval_duration`, `eval_count`, `eval_duration` and `load_duration`.
  Cached tokens are estimated with `activity_metrics.cached_tokens_estimate`
  from the calibrated cold rate.
- **Wall time:** the runner times each run with `time.monotonic()`, from the
  first call to the end of the answer. Server durations are recorded
  alongside, not used in place of it.
- **Order:** for each case, sample 1 runs loop then plan, and sample 2 runs
  plan then loop.
- **Heat:** the runner only rests between runs, never inside one, and rests
  are not timed. Before each run, if calls since the last rest plus 8 (the
  run's worst case plus the cache breaker) would exceed 10, it sleeps 60 s
  first. The run is 7 cases × 2 arms × 2 samples = 28 runs, about 130 calls
  including breakers. With a rest before most runs, it takes about 40 minutes
  unattended.
- **Aggregation:** per case and arm, the median of the two samples' wall
  times. Speed is compared per case as the ratio of medians. Cases are never
  pooled.
- **Output:** one JSON document in the `digest_compaction` style (server
  version, model digest, every raw call) and the review file.

## Deciding

These outcomes are fixed before the run:

| Outcome | Condition | Next |
|---|---|---|
| **Pass** | P1 holds; P2 holds on cases 1, 2 and 4a; the plan arm is correct in at least (loop correct runs − 1) runs; P4 holds; case 5's median wall time is at most 1.5× the loop's | Compare against the production decide prompt on replayed stored turns. That needs a proposal for where the plan call sits in `_run_loop` |
| **Revise** | The failure is in one mechanism (validity, one binding kind, or recovery) and the others pass | Fix that mechanism and run again |
| **Drop this configuration** | Plans fail validation after repair in 3 or more cases, or the plan arm is slower on all of 1, 2 and 4a | The WBS RFC's runtime work keeps waiting for a planner that passes |

P3's per-kind binding costs are reported whatever the outcome. If choose and
derive calls bring the plan arm level with the loop on cases 4b and 4c, then
the RFC's read budget holds only for copy bindings, and the RFC should say
so. How often real requests need each kind is a separate question. It can be
answered by counting content-dependent arguments in stored turns, which is a
read-only count that needs the operator's go-ahead.

## Code

- `benchmarks/flat_plan.py`: the opt-in benchmark, following the
  `digest_compaction` conventions. It refuses `:cloud` models and
  non-loopback servers, writes `--out`, and touches no database. It holds the
  fixture world, the two arms, the validator, binding resolution, the
  measurement protocol and the review file.
- `benchmarks/fixtures/flat_plan_cases.json`: the world and the 7 cases, with
  facts, decoys and genuine dependencies.
- `benchmarks/test_flat_plan.py`: unit tests with no model. They cover the
  validator (every malformed plan below), binding resolution (one item →
  copy, several → a choose call, none → failure), the world's responses, and
  the run budget.

Prompts follow what has already been measured: the JSON object and its keys
are named in a sentence, there are no example words, the request is the final
user turn, and there are no conditional instructions.

The validator checks the envelope, each step's shape, the operation's
arguments (per diary mode), and every binding against the source operation's
result fields. The same argument check runs again on the resolved arguments
before each read:

```python
import re
from datetime import date

READS = ("memory_query", "diary_query", "kanban_query", "kanban_read")
# Fields of one result item, per operation. A binding names one of these.
RESULT_FIELDS = {
    "memory_query": {"path", "text"},
    "diary_query": {"date", "citation", "text"},
    "kanban_query": {"kind", "uuid", "name"},
    "kanban_read": {"name", "column"},
}
MAX_READS = 5
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _text(v):
    return isinstance(v, str) and v.strip() != ""


def _iso_date(v):
    if not isinstance(v, str):
        return False
    try:
        date.fromisoformat(v)
    except ValueError:
        return False
    return True


def _uuid(v):
    return isinstance(v, str) and bool(_UUID.match(v))


def _queries(v):
    return isinstance(v, list) and v != [] and all(_text(q) for q in v)


def arg_spec(action, names):
    """{argument: check} for a non-diary operation, given the argument names
    the step writes or binds."""
    if action == "memory_query":
        return {"queries": _queries}
    if action == "kanban_query":
        return {"query": _text}
    if "board_uuid" in names and "task_uuid" not in names:
        return {"board_uuid": _uuid}
    return {"task_uuid": _uuid}


def diary_spec(mode):
    if mode == "search":
        return {"query": _text}
    if mode == "timeline":
        return {"date_from": _iso_date, "date_to": _iso_date}
    return None


def argument_problems(where, spec, args, bound):
    """What is wrong with one operation's arguments. `bound` names the
    arguments a binding supplies; at execution it is empty, because every
    binding has resolved into `args`."""
    problems = []
    for name, ok in spec.items():
        if name in args and name in bound:
            problems.append(f"{where} both writes and binds {name}")
        elif name in args and not ok(args[name]):
            problems.append(f"{where} has an invalid {name}")
        elif name not in args and name not in bound:
            problems.append(f"{where} is missing {name}")
    extra = sorted(set(args) - set(spec) - {"mode"})
    if extra:
        problems.append(f"{where} has unknown arguments {', '.join(extra)}")
    return problems


def plan_problems(plan):
    """Every reason this plan can't run, in step order. Empty means valid."""
    if not isinstance(plan, dict) or not isinstance(plan.get("steps"), list):
        return ["the answer is not an object with a steps list"]
    steps = plan["steps"]
    if not steps:
        return ["the plan has no steps"]
    problems = []
    if len(steps) > MAX_READS:
        problems.append(f"the plan has {len(steps)} steps; at most {MAX_READS}")
    actions = {}  # id -> action, of the steps before this one
    for n, step in enumerate(steps, 1):
        where = f"step {n}"
        if not isinstance(step, dict):
            problems.append(f"{where} is not an object")
            continue
        sid, action = step.get("id"), step.get("action")
        args, bind = step.get("args", {}), step.get("bind", {})
        if not _text(sid):
            problems.append(f"{where} has no id")
        elif sid in actions:
            problems.append(f"{where} repeats the id {sid}")
        if not isinstance(args, dict) or not isinstance(bind, dict):
            problems.append(f"{where} has args or bind that is not an object")
            continue
        if action not in READS:
            problems.append(f"{where} uses {action!r}, which is not one of "
                            f"{', '.join(READS)}")
            continue
        for name, src in bind.items():
            if not isinstance(src, dict) or src.get("step") not in actions:
                problems.append(f"{where} binds {name} from something that "
                                "is not an earlier step")
                continue
            field = src.get("field")
            if field is not None and field not in RESULT_FIELDS[actions[src["step"]]]:
                problems.append(f"{where} binds {name} from {field}, which "
                                f"{actions[src['step']]} results do not have")
        if action == "diary_query":
            spec = diary_spec(args.get("mode"))
            if spec is None:
                problems.append(f"{where} needs mode search or timeline, "
                                "written in args")
        else:
            spec = arg_spec(action, set(args) | set(bind))
        if spec is not None:
            problems += argument_problems(where, spec, args, set(bind))
        if _text(sid):
            actions.setdefault(sid, action)
    return problems
```

These malformed plans are each rejected with a reason, and they become the
validator's unit tests:

- a timeline without dates;
- a step without an id;
- a null query;
- a string where a step should be;
- a top level that is not an object;
- a binding from a later step;
- a binding from a field the source doesn't have;
- an argument that is both written and bound;
- an invalid date;
- an unknown argument;
- a diary mode that is missing or bound;
- a write operation.

Valid copy and derive bindings pass. At execution, a binding call that
returns `null` for a date fails the same argument check.

## Decided, and why

- **Binding is explicit: argument, source step, field.** An ordering list
  can't say which output fills which argument once a step has two
  predecessors.
- **Code resolves only a unique item.** Picking the top of a ranked list is a
  selection policy that can be wrong. Several items go to a choose call, and
  the fixture's two shed tasks make that happen.
- **Copy, choose and derive are separate cases.** Otherwise the cost of a
  missing code binding would be read as the cost of semantic binding.
- **Revision has three triggers: a binding failure, an operation error, or
  the answer call reporting something missing.** An empty read is an
  observation, and sometimes it is the answer.
- **Rubric review, not substring scoring.** Substrings pass "the shed is not
  green" and fail an answer that names a decoy in order to reject it.
- **Both arms are minimal and share a budget.** A production-prompt baseline
  against a fresh plan prompt would measure prompt maturity. Unequal caps
  would measure the caps.
- **A fixture world, not stored turns.** Both arms have to see the same
  response to the same read, including reads the loop never made.
- **Read-only, four operations.** Writes bring in confirmation and undo,
  which is a separate question.
