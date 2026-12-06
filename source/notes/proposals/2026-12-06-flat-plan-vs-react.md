# Flat plan against ReAct: one experiment

**Status:** Proposal. Nothing here is built.
**Date:** 2026-12-06
**Related:**
- `2026-12-06-adaptive-wbs-execution.md`: the adaptive WBS RFC. This is the
  experiment that decides whether its planner is worth building. It tests
  planning inside a single turn and needs none of the RFC's jobs, tables,
  coordinator or recovery code.
- `2026-12-06-reply-shape-from-an-outline.md`: a related idea with a
  different success condition. An outline has to be a good answer plan, while
  a plan has to choose the right operations with the right arguments. Neither
  result decides the other.

## The question

Can gemma4:e4b-mlx write one plan of reads that code can execute, and does
that beat the assistant's step-by-step decide loop on correctness and wall
time?

The WBS RFC's savings depend on one assumption from its A.13 budget: reads
run "with no additional semantic parameter resolution", so they cost no
model call. RainBox's reads mostly break that assumption. A memory_query or
diary_query search text usually depends on what an earlier read returned.
Run 301facd0 is an example: it found a date, then searched around it. A plan
can't fix such arguments up front. It needs a model call to bind them once
the earlier result is in, and those calls eat the savings. This experiment
measures how much.

## Hypotheses

- **P1 (plans are valid):** after at most one repair, 9 of 10 plans pass code
  validation.
- **P2 (plans are faster where they should be):** when every argument is known
  up front, or code can bind it from a typed result, the plan arm takes at
  least 20% less wall time than the loop and is at least as correct.
- **P3 (semantic binding costs the savings):** when an argument depends on the
  content of an earlier result, the plan arm needs as many calls as the loop.
  If P3 is wrong, the RFC's budget holds here too.
- **P4 (plans recover):** when the first read comes back empty, one revision
  call gets the plan arm to the correct answer as often as the loop gets
  there.

## The two arms

Both arms use the same model, the same options (temperature 0.2, thinking
off, `format` = the call's schema), the same four operations and the same
fixture world. They differ only in how the next read is chosen.

**Loop arm.** A minimal decide loop. Each call returns
`{reason, action, args}`, with `action` one of the four reads or `reply`.
The observation goes back as the next turn. It stops at `reply` or after 6
steps. This is not the production decide prompt. Both arms are minimal on
purpose, so the difference measured is the mechanism and not years of prompt
tuning on one side. Comparing against the production prompt comes second
(see "After the run").

**Plan arm.**

1. **Plan call.** The request is the final user turn. The call returns
   `{"steps": [...]}`, where each step is `{id, action, args, after,
   expect}`:
   - `after` lists the ids of steps whose results this step needs.
   - `expect` states what the step is expected to return.
   - A step whose required arguments depend on an earlier result leaves them
     out and names that step in `after`.

   The model writes only what needs judgement. It writes no uuids, versions,
   permissions or worker names.
2. **Validation, by code.** Every action is known, required arguments are
   present unless the step is bound, `after` refers only to earlier ids, there
   are at most 6 steps, and nothing writes. A failed plan goes back once with
   the reason, the way `text_llm_call` handles programs.
3. **Execution, by code, in order.** A bound step gets its arguments in one of
   two ways:
   - **By code**, if a binding rule covers it. One rule exists:
     `kanban_query` → `kanban_read`, whose `task_uuid` or `board_uuid` comes
     from the top match. This tests Codex's split, where code does the
     bookkeeping.
   - **Otherwise by a binding call.** The model gets the step's `expect`, the
     earlier observations and the operation's argument schema, and writes the
     arguments.
4. **Revision.** When a read returns no results, one revision call gets the
   request, the plan and the observations so far, and returns the remaining
   steps. There is at most one revision per run.
5. **Answer call.** The reply is written from the request and the
   observations.

## The fixture world

The benchmark doesn't use stored production turns. A stored turn only holds
responses for the reads the loop actually made, so a plan that chose a
different read would have nothing to read. Instead, each case runs against a
small deterministic world that both arms query. It is synthetic, uses neutral
placeholders and has dates in 1999:

- **Memory:** a few facts with paths. `memory_query` takes
  `{"queries": [...]}`, scores each fact by word overlap and returns the top 3
  with their paths. Facts with no overlap are left out, so a miss is an empty
  result.
- **Diary:** about 12 entries across two weeks of May 1999. The modes are
  `search` (word overlap, top 3) and `timeline` (`date_from` and `date_to`
  inclusive).
- **Kanban:** one board, `Garden`, with 3 tasks, each with comments.
  `kanban_query` returns matches ranked by fuzzy name. `kanban_read` returns a
  task's detail and comments, or a board's columns.

The operation descriptions belong to the benchmark and match the fixture
arguments. Nothing is imported from `agents/assistant.py`, so a prompt change
there can't quietly change the benchmark.

## The cases

| # | Case | Request | Correct path | Tests |
|---|---|---|---|---|
| 1 | Normal | What colour is the shed, and what did I write on 1999-05-20? | `memory_query` and `diary_query` timeline, independent | P2 |
| 2 | Code-bindable prerequisite | Show me the comments on the shed task. | `kanban_query` → `kanban_read` (code binds the uuid) | P2 |
| 3 | Unexpected empty read | Which paint brand did I buy for the shed? | Memory has no such fact, so a diary `search` finds it | P4 |
| 4 | Semantic dependency | What else did I do on the day I painted the shed? | diary `search` finds the date → `timeline` for that day | P3 |
| 5 | Control | What colour is the shed? | One `memory_query` | Overhead |

Each case lists its expected values (for case 4, the other entries on that
day) and its decoys (for case 4, the entries on the following day). Code
scores each answer:

- **correct:** every expected value appears, ignoring case, and no decoy
  does;
- **selection:** the case's required actions all ran;
- **order:** each required ordering held.

## What is recorded

Per run, written as one JSON document in the `digest_compaction` style
(server version, model digest, every raw call):

- **Plan validity:** on the first try, and after repair.
- **Selection and order:** as scored above.
- **Correct:** as scored above.
- **Calls, by kind:** plan, repair, bind, revise, answer, decide.
- **Tokens per call:** `prompt_eval_count`, `eval_count`. Ollama doesn't count
  cached prefix tokens in `prompt_eval_count`, so prefix reuse in the loop arm
  shows up there and isn't hidden by the call count.
- **Seconds:** per call and per run, from `total_duration`.

## Runs and heat

There are 5 cases × 2 arms × 2 samples = 20 runs. A loop run takes 2–4
calls and a plan run takes 2–5, so the whole run is about 70 generative
calls. That is far more than one burst. The runner counts calls and sleeps
60 s after every 10, as `digest_compaction` does with its `cooldown`. That
makes 7 bursts, about 15 minutes unattended. The run is cold-started once
(the `--cold` convention) and then kept warm, so the first call's load time
isn't charged to one arm.

## Deciding

These thresholds are fixed before the run, as the RFC's D.9 requires:

| Outcome | Condition |
|---|---|
| **Continue** | P1 holds, P2 holds on cases 1 and 2, the plan arm is correct in at least (loop correct − 1) of all 10 runs, and case 5 takes no more than 1.5× the loop's seconds |
| **Abandon** | Fewer than 7 of 10 plans are valid after repair, or the plan arm is correct in fewer than (loop correct − 2) runs, or the plan arm is not faster on cases 1 and 2, the cases built to favour it |
| **Hold** | Anything else |

P3 is reported either way. If binding calls make the plan arm match or
exceed the loop's calls on case 4, then the RFC's zero-LLM read budget doesn't
hold for memory and diary reads, and the RFC should say so.

## After the run

- **Continue:** a second round replays stored production turns through the
  production decide prompt against a plan call added to the same context. That
  needs a proposal for where the plan call sits in `_run_loop`, and when it
  runs instead of the loop. The WBS RFC's A.0 plumbing stays deferred until a
  real task needs to outlive a turn.
- **Hold or Abandon:** the WBS RFC goes to Hold under its own D.9, with this
  run as the reason. The reply-shape outline is not affected, because its
  success condition is different.

## Code

- `benchmarks/flat_plan.py`: the opt-in benchmark, with the same entry
  conventions as `digest_compaction`. It refuses `:cloud` models and
  non-loopback servers, writes `--out`, has `--cold`, and has a cooldown every
  10 calls. It touches no database. It holds the fixture world, the two arms,
  the plan validator, the one binding rule, the scoring and the report.
- `benchmarks/fixtures/flat_plan_cases.json`: the world and the 5 cases, with
  expected values, decoys, required actions and orderings.
- `benchmarks/test_flat_plan.py`: unit tests with no model. They cover the
  validator (unknown action, a missing argument on an unbound step, a forward
  `after`, more than 6 steps), the binding rule, the world's responses, and
  scoring with a decoy present.

Prompts follow what has already been measured:

- The JSON object and its keys are named in a sentence.
- There are no example words.
- The request is the final user turn.
- There are no conditional instructions.

The validator:

```python
READ_ACTIONS = {"memory_query", "diary_query", "kanban_query", "kanban_read"}
REQUIRED = {"memory_query": ("queries",), "diary_query": ("mode",),
            "kanban_query": ("query",), "kanban_read": ()}
MAX_STEPS = 6


def plan_problems(plan: dict) -> list[str]:
    """Every reason this plan can't run, in step order. Empty means valid."""
    steps = plan.get("steps")
    if not isinstance(steps, list) or not steps:
        return ["the plan has no steps"]
    problems, seen = [], set()
    if len(steps) > MAX_STEPS:
        problems.append(f"the plan has {len(steps)} steps; at most {MAX_STEPS}")
    for n, step in enumerate(steps, 1):
        sid, action = step.get("id"), step.get("action")
        after = step.get("after") or []
        if action not in READ_ACTIONS:
            problems.append(f"step {n} uses {action!r}, which is not one of "
                            f"{', '.join(sorted(READ_ACTIONS))}")
        unknown = [a for a in after if a not in seen]
        if unknown:
            problems.append(f"step {n} waits on {', '.join(unknown)}, "
                            "which is not an earlier step")
        missing = [k for k in REQUIRED.get(action, ())
                   if k not in (step.get("args") or {})]
        if missing and not after:
            problems.append(f"step {n} is missing {', '.join(missing)} and "
                            "waits on no earlier step to supply it")
        if sid in seen:
            problems.append(f"step {n} repeats the id {sid!r}")
        seen.add(sid)
    return problems
```

## Decided, and why

- **Both arms are minimal.** A production-prompt baseline against a fresh
  plan prompt would measure prompt maturity, not the mechanism.
- **A fixture world, not stored turns.** Both arms have to see the same
  response to the same read, including reads the loop never made.
- **Read-only, four operations.** Writes bring in confirmation and undo,
  which is a separate question. Four reads are enough to cover independent,
  code-bindable and content-bound arguments.
- **One code binding rule.** It is enough to show whether bookkeeping in code
  works, without building the RFC's adapter layer.
- **Two samples per cell.** That is what the heat budget allows in one
  unattended run. A result that is close to a threshold gets a second run
  before it is used for a decision.
