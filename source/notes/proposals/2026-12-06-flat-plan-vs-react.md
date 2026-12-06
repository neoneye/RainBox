# Flat plan against ReAct: a screening experiment

**Status:** Parked. Built (`benchmarks/flat_plan.py`) and run once, on
2026-12-06 on gemma4:e4b-mlx. The run failed:
- the plan arm answered 2 of 14 runs correctly, and the loop arm 6 of 14;
- the outcome was **Drop this configuration**;
- defects in the benchmark itself dragged both arms down.

See "Result" below.
**Date:** 2026-12-06
**Related:**
- `2026-12-06-adaptive-wbs-execution.md`: the adaptive WBS RFC. Its runtime
  work is blocked on this screening, and this screening is parked. Nothing in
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
- **An inconclusive result** repeats only the cases it couldn't judge.

## Result

One run on 2026-12-06, on gemma4:e4b-mlx with Ollama 0.40.18: 7 cases × 2 arms
× 2 samples. All 28 answers were reviewed against the rubric. The outcome is
**Drop this configuration**. Initial plans stayed invalid after their repair
in 5 of the 7 cases (1, 2, 4a, 4b and 4c), and in case 3 both revisions were
invalid. Drop follows from validity alone; the review doesn't change it.

| Case | Loop arm: correct | Plan arm: correct |
|---|---|---|
| 1 | 0/2: reported no entries for the date | 0/2: invalid plan |
| 2 | 2/2 | 0/2: invalid plan |
| 3 | 0/2: found the pointer, never read the task | 0/2: found the pointer; revisions invalid |
| 4a | 2/2 | 0/2: one invalid plan; one never planned the dependent read |
| 4b | 0/2: answered about the wrong day, or found no date | 0/2: invalid plan |
| 4c | 0/2: reported no entries, or gave no answer | 0/2: one invalid plan; one said nothing was written that day |
| 5 | 2/2 | 2/2 |
| **All** | **6/14** | **2/14** |

The loop arm replied in all 14 runs, but only 6 of those replies are correct.

**Why the plans failed.** All eight invalid initial plans misread `bind` the
same way: as a name for a step's own result, not as the source of an
argument. Steps bind from their own id under a new name, such as
`"bind": {"date": {"step": <its own id>, "field": "date"}}`. Where a later
step needs the value, the model wrote it in one of three ways:
- a gap in the text (`"query": "diary entries for "`);
- a literal variable name (`"date_from": "date_of_planting"`);
- a reference object inside `args`.

One plan's later step did bind from an earlier step, but under the wrong
argument name. The repair note listed the symptoms without explaining what
a binding is, and the model renamed the variables and repeated the mistake.
Case 3's revisions failed differently: `kanban_query`'s `query` was written as
a list, and on repair a completed step's id was reused.

**Misreadings both arms share.** The loop arm made 18 invalid decisions. Each
went back as a note and cost a call.
- **Kanban query as a list (11 times).** The description says `kanban_query`
  matches "every word of its argument query", which invites a list of words.
  This spent most of the loop's budget in cases 3 and 4b.
- **Diary calls with no mode or an invalid query (7 times).**
- **The date as search text.** Both arms searched the diary with a date as the
  search text. That matches nothing, because the fixture's search reads entry
  text, not dates. This is how the loop failed cases 1 and 4c. Only the loop,
  in case 4a, ran a timeline read; plan repairs proposed timeline mode, but
  none of those plans ran.
- **Reads used as computation.** Plans included memory searches meant to
  extract a date or work out "the day after".

**Defects in the benchmark.** The benchmark is part of why both arms failed.
- **The `kanban_query` description invites a list.** It says the read
  matches "every word of its argument query", and the loop sent a list of
  words 11 times. Each one was rejected and cost a call.
- **The diary search ignores dates.** The fixture's search matches entry text
  only, so searching for a date finds nothing, even on a day with entries.
- **The plan prompt never explained what a binding is.** The repair note
  listed symptoms only. Every plan misread `bind` the same way.
- **The `bind` schema accepts any key.** Structured output did nothing to stop
  wrong argument names.
- **The loop arm is not the production assistant.** Its prompt is a minimal
  one, so 6 of 14 says nothing about how the production assistant does.

The first two defects cost the loop runs in cases 1, 3 and 4b, and one sample
of 4c. The diary search also sank the plan arm's case 4a revision and its
case 4c answer.

**What this shows.** Planning up front with this binding format does not work
on gemma4:e4b-mlx: unusable plans or revisions in 6 of 7 cases, and 2 of 14
answers correct. The run can't say whether a better-explained format would
work, because the prompt, the schema, the repair note and the operation
descriptions all shaped the failure. It can't say how good the loop is either,
because the benchmark's own defects caused most of the loop's failures. P3,
the cost of filling arguments from earlier results, was never measured,
because no plan binding ran.

**Parked.** No second setup is scheduled, and the WBS runtime work stays
blocked. Fixing the two benchmark defects and running again would take about
100 calls. It would mostly measure the loop, and it would not touch the plan
arm's binding misreading. Anyone restarting this work should:
- fix the kanban description and the diary search first;
- not reuse the `bind` format as written;
- treat named step outputs placed into argument text as a hypothesis only.
  That format leaves the query types, the timeline choice and the unplanned
  reads unsolved.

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
| **choose** | is a typed field of one of several items an earlier read returned | a resolution call picks the item; code copies its fields |
| **derive** | must be worked out from an earlier result's prose | a resolution call writes the value |

Run 301facd0 had this shape: it found a date, then searched around it. That
can be a copy, a choice or a derivation, depending on what the first read
returns. The cases below cover all three.

## Hypotheses

- **P1 (plans are executable):** in every case, every sample's plan passes the
  validator after at most one repair. Resolved arguments then pass the same
  argument checks at execution.
- **P2 (plans are faster when bindings are copies):** the plan arm is clearly
  faster (see "Deciding") on case 1 and case 4a, and no less correct.
- **P3 (the binding cost):** the run reports the calls each resolution kind
  actually took, per case. The RFC's zero-LLM read budget holds for a read
  only if all its bindings are copies. Seven cases can't say how often real
  requests need choose or derive. They only show what each kind costs once it
  happens.
- **P4 (plans recover):** in case 3, the plan arm's recovery rate (correct
  among exercised samples) is at least the loop arm's.

## The two arms

Both arms use the same model, the same options (temperature 0.2, thinking
off, `format` = the call's JSON schema), the same four read operations and
the same fixture world. They differ only in how the next read is chosen.

**Both arms have the same budget:** at most 5 reads and at most 7 model calls
per run, counted the same way in both:

- **Reads.** A read counts when it is dispatched, whatever it returns. An
  operation error is an observation: it stays in the run's observations, and
  the revision sees it, even though the revision drops its step. A binding
  failure happens before dispatch and costs no read.
- **Model calls.** Every call counts. In the plan arm that is plan, repair,
  resolution, revision and answer calls; in the loop arm, every decide call.
- **The check comes before dispatch.** A read or call that would exceed the
  budget is not made, and the run ends as "budget exhausted".
- **An invalid loop decision** is one that is unparseable, names an unknown
  action, or fails the argument check. It counts as a call, costs no read,
  and goes back as the next turn with every reason. Each invalid decision
  gets its note, until the call budget runs out, while a plan gets one
  repair. That gives the loop more chances to fix a malformed answer; the
  shared call budget is what bounds them.
- **Timeouts.** Every call has a 120 s timeout and a cap of 1,024 output
  tokens, against whitespace runaway. A call that times out counts as a call,
  stays in the record with its error, and ends the run as "timeout".

A run that ends as "budget exhausted" or "timeout" is scored as a failure.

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

   The operation descriptions list each operation's arguments and its result
   fields, so the model has fields to name. It writes no uuids, versions or
   permissions.
2. **Validation, by code** (below). A failed plan goes back once with every
   reason, the way `text_llm_call` handles programs.
3. **Execution, by code, in order.** Before each step runs, its bindings are
   resolved together, grouped by source step:
   - **A source that returned exactly one item:** code copies every field
     bound from it.
   - **Anything left over** is settled by one resolution call for the whole
     step, never one per argument:
     - for each source that returned several items, the call returns the
       number of the chosen item, once, and code copies every field bound
       from that source out of that item. A timeline's `date_from` and
       `date_to` can't end up coming from different events;
     - for each argument bound with no field, the call writes the value.

     Code builds the call's schema for that step. It gets the request, the
     whole plan, the consuming step's `expect`, the source results and the
     argument descriptions. The request says which item it wants (the
     painting day or the purchase day); `expect` alone only describes the
     output.
   - **A binding failure** is a source that returned nothing, an item number
     out of range, or a value that fails the argument check.

   The resolved arguments then go through the same argument checks as the
   plan before the read runs.
4. **Answer call.** It returns `{"status": "answered" | "missing", "text"}`.
5. **Revision.** One revision call is allowed per run, triggered by a binding
   failure, an operation error, or `missing` from the answer call. It gets the
   request, the plan, the observations so far and the trigger. It returns the
   steps that replace everything not yet run: the failed step and the rest of
   the plan are discarded, and the steps that already ran stay as they are.
   - The new steps may bind from completed steps.
   - They may not reuse a completed step's id.
   - They have to fit in the reads that are left.

   The validator checks all of this (`completed`, `reads_left` below). An empty
   result on a step that nothing binds from is not a failure: it is an
   observation, and the answer call judges it.

## The fixture world

Each case runs against a small, synthetic, deterministic world that both arms
query. It uses neutral placeholders and dates in 1999. A stored production
turn wouldn't work, because it only holds responses for the reads the loop
made, and a plan that chose a different read would get nothing back.

| Operation | Arguments | Result items |
|---|---|---|
| `memory_query` | `queries`: non-empty list of texts | `{path, text}`, top 3 by word overlap; no overlap, no item |
| `diary_query` | `mode` search + `query`, or `mode` timeline + `date_from` ≤ `date_to` | `{date, citation, text}`; search ranks by word overlap, top 3; timeline is inclusive |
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
| 1 | What colour is the shed, and what did I write on 1999-05-10? | Two independent reads, arguments known up front | P2 |
| 2 | Show me the comments on the shed painting task. | `kanban_query`, then `kanban_read` with that task's uuid: copy if the query matches one task, choose if it matches two | P3; timing diagnostic only |
| 3 | Which paint brand did I buy for the shed? | Memory and diary both say the brand is noted on the "Order paint" task, so whichever is read first, a read nobody planned is needed | P4 |
| 4a | What else did I do on the day I planted tomatoes? | A diary search for the planting returns one entry; its `date` is copied into a timeline | P2, P3 |
| 4b | What else did I do on the day I bought the shed paint? | A search returns both shed-paint entries; choosing the purchase day needs reasoning | P3 |
| 4c | What did I write the day after the shed was painted? | Memory holds the painting date only in prose ("finished the shed on the Saturday before 1999-05-17"); the timeline dates have to be derived | P3 |
| 5 | What colour is the shed? | One `memory_query` | Overhead |

### What each run records about its mechanism

A case's design doesn't guarantee its mechanism runs, so each run records
what actually happened:

- **Every bound argument:** whether it was copied, chosen or derived, and in
  which resolution call.
- **Case 3:**
  - whether the pointer to "Order paint" was received;
  - whether a read of that task was already planned when the pointer
    arrived;
  - whether a revision introduced it;
  - how many completed reads the revision repeated.

**Case 3 is exercised** in a plan run when the pointer arrived and no read of
"Order paint" was planned yet. In a loop run, it is exercised when the
pointer arrived before any read of that task. Recovery is compared as a rate
per arm, correct among exercised, with both counts shown. If either arm has
no exercised samples, P4 is inconclusive.

**Case 2's timing is diagnostic.** Whether a run copies or chooses depends on
the query the plan wrote, so its samples can mix mechanisms. Its times are
reported per mechanism and never judged. Speed is judged on cases 1 and 4a.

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
- **The cache may carry over, and the run can't prevent it.** Ollama keeps
  several prefixes warm at once; `llm/activity_metrics.py` records a probe
  that watched prefix A stay warm across a call on prefix B. So a case's
  second sample may reuse its first sample's prefix, in either arm. This is a
  comparison of balanced runs under a possibly warm cache, not of cold runs.
  Alternating the order reduces order bias. It doesn't make the cache or
  thermal conditions equal between arms.
- **Cached tokens are a diagnostic only.** `prompt_eval_count` is blind to the
  cache; a warm 4,032-token prompt reports the same count as a cold one. Each
  call records `prompt_eval_count`, `prompt_eval_duration`, `eval_count`,
  `eval_duration` and `load_duration`, and cached tokens are estimated with
  `activity_metrics.cached_tokens_estimate` from the calibrated cold rate. The
  estimate explains where time went; it never decides which arm wins.
- **Wall time:** the runner times each run with `time.monotonic()`, from the
  first call to the end of the answer. Server durations are recorded
  alongside, not used in place of it.
- **Order:** for each case, sample 1 runs loop then plan, and sample 2 runs
  plan then loop.
- **Heat:** the runner only rests between runs, never inside one, and rests
  are not timed. Before each run, if calls since the last rest plus 7 (the
  run's worst case) would exceed 10, it sleeps 60 s first. The run is 7 cases
  × 2 arms × 2 samples = 28 runs, about 100 calls. With a rest before most
  runs, it takes about 35 minutes unattended.
- **Output:** one JSON document in the `digest_compaction` style (server
  version, model digest, every raw call, every mechanism record) and the
  review file.

## Deciding

**Timing verdict per case,** for cases 1 and 4a, fixed before the run. It
uses every sample of the case: two, or four after a repeat, since repeated
samples join the original ones rather than replace them.
- **faster:** every plan sample is faster than every loop sample, and the
  ratio of medians is ≤ 0.85;
- **slower:** the same with the arms swapped, at ≥ 1.15;
- **no clear difference:** anything else, including a case where either arm
  has fewer than two timed samples. Only a run that ended with an answer
  (answered or missing) has a time.

With two samples the median is the mean, so a difference smaller than this is
treated as no result, not as a small win.

**A mechanism failure** is any of these:
- a plan or a revision that is still invalid after repair, in any sample;
- a binding resolved to a wrong value, in any run;
- a recovery rate below the loop's, with both arms exercised;
- the plan arm correct in fewer than (loop correct runs − 1) runs;
- a "slower" verdict on case 1 or 4a;
- case 5's ratio of medians above 1.5.

The outcome is the first row that holds:

| Outcome | Condition | Next |
|---|---|---|
| **Drop this configuration** | Plans stay invalid after repair in 3 or more cases, or cases 1 and 4a are both "slower" | The WBS RFC's runtime work keeps waiting for a planner that passes |
| **Revise** | Any mechanism failure | Fix the failing mechanisms, then rerun only the cases they affect |
| **Pass** | No mechanism failure, cases 1 and 4a "faster", and P4 judged | Compare against the production decide prompt on replayed stored turns. That needs a proposal for where the plan call sits in `_run_loop` |
| **Inconclusive** | No mechanism failure, but a Pass condition couldn't be judged: "no clear difference" on case 1 or 4a, or P4 unexercised | Repeat only those cases with 2 more samples each, once. If a timing verdict is still "no clear difference", this screening did not show a useful speed advantage for this configuration: report that and stop |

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
  mechanism records, the measurement protocol and the review file.
  - Each run file records a fingerprint of the configuration: the model,
    prompts, schemas and limits. `--decide` refuses a directory that mixes
    fingerprints, so a second configuration gets its own directory.
  - `--decide` settles Drop from validity and timing before asking for any
    verdict. Every other outcome needs every run reviewed.
- `benchmarks/fixtures/flat_plan_cases.json`: the world and the 7 cases, with
  facts, decoys and genuine dependencies.
- `benchmarks/test_flat_plan.py`: unit tests with no model. They cover:
  - the validator, with every malformed plan listed below;
  - binding resolution: one item is copied; several items lead to one
    resolution call per step whose chosen item feeds every field bound from
    that source; no items is a binding failure;
  - revision: the discarded suffix, completed ids and reads left;
  - budget accounting: a failed dispatched read counts and its error stays
    observed; a binding failure costs no read; every model call counts; the
    limit is checked before dispatch; an invalid loop decision counts as a
    call; a timeout counts and ends the run;
  - the case 3 "exercised" rule;
  - the timing verdict;
  - the outcome table;
  - the world's responses and the run budget.

Prompts follow what has already been measured: the JSON object and its keys
are named in a sentence, there are no example words, the request is the final
user turn, and there are no conditional instructions.

The validator checks the envelope, each step's shape, the operation's
arguments (per diary mode, including dates in order), unknown argument names
whether written or bound, and every binding's source and field. It checks a
first plan and a revision alike. The same argument check runs again on the
resolved arguments before each read:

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
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _text(v):
    return isinstance(v, str) and v.strip() != ""


def _iso_date(v):
    """Exactly YYYY-MM-DD, so that comparing two of them as strings
    compares them as dates."""
    if not isinstance(v, str) or not _DATE.match(v):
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


def arg_spec(action, args, names):
    """{argument: check} for this step's operation, or None when a diary step
    has no valid mode. `names` holds every argument the step writes or binds."""
    if action == "memory_query":
        return {"queries": _queries}
    if action == "kanban_query":
        return {"query": _text}
    if action == "kanban_read":
        if "board_uuid" in names and "task_uuid" not in names:
            return {"board_uuid": _uuid}
        return {"task_uuid": _uuid}
    mode = args.get("mode")
    if mode == "search":
        return {"mode": _text, "query": _text}
    if mode == "timeline":
        return {"mode": _text, "date_from": _iso_date, "date_to": _iso_date}
    return None


def argument_problems(where, action, args, bound=frozenset()):
    """What is wrong with one operation's arguments. `bound` names the
    arguments a binding will supply; at execution it is empty, because every
    binding has resolved into `args`."""
    spec = arg_spec(action, args, set(args) | set(bound))
    if spec is None:
        return [f"{where} needs mode search or timeline, written in args"]
    problems = []
    for name, ok in spec.items():
        if name in args and name in bound:
            problems.append(f"{where} both writes and binds {name}")
        elif name in args and not ok(args[name]):
            problems.append(f"{where} has an invalid {name}")
        elif name not in args and name not in bound:
            problems.append(f"{where} is missing {name}")
    unknown = sorted((set(args) | set(bound)) - set(spec))
    if unknown:
        problems.append(f"{where} has unknown arguments {', '.join(unknown)}")
    start, end = args.get("date_from"), args.get("date_to")
    if _iso_date(start) and _iso_date(end) and start > end:
        problems.append(f"{where} ends before it starts")
    return problems


def plan_problems(plan, completed=None, reads_left=MAX_READS):
    """Every reason this plan can't run, in step order. Empty means valid.

    For a first plan `completed` is empty. For a revision it maps the ids of
    the steps that already ran to their actions: new steps may bind from
    them, may not reuse their ids, and must fit in the reads left."""
    if not isinstance(plan, dict) or not isinstance(plan.get("steps"), list):
        return ["the answer is not an object with a steps list"]
    steps = plan["steps"]
    if not steps:
        return ["the plan has no steps"]
    problems = []
    if len(steps) > reads_left:
        problems.append(f"the plan has {len(steps)} steps; {reads_left} reads are left")
    actions = dict(completed or {})  # id -> action, of every step before this one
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
            problems.append(f"{where} reuses the id {sid}")
        if not isinstance(args, dict) or not isinstance(bind, dict):
            problems.append(f"{where} has args or bind that is not an object")
            continue
        if action not in READS:
            problems.append(f"{where} uses {action!r}, which is not one of "
                            f"{', '.join(READS)}")
            continue
        for name, src in bind.items():
            source = src.get("step") if isinstance(src, dict) else None
            field = src.get("field") if isinstance(src, dict) else None
            if not isinstance(source, str) or source not in actions:
                problems.append(f"{where} binds {name} from something that "
                                "is not an earlier step")
            elif field is not None and (not isinstance(field, str)
                                        or field not in RESULT_FIELDS[actions[source]]):
                problems.append(f"{where} binds {name} from a field that "
                                f"{actions[source]} results do not have")
        problems += argument_problems(where, action, args, set(bind))
        if _text(sid) and sid not in actions:
            actions[sid] = action
    return problems
```

These are each rejected with a reason, and they become the validator's unit
tests. Malformed plans:
- **Envelope and shape:** a top level that is not an object; a string where a
  step should be; a step without an id; a duplicate id; a write operation.
- **Arguments:** a timeline without dates; a timeline that ends before it
  starts; a null query; an invalid date; a compact date such as `19990501`; an unknown argument, whether written
  or bound; a `mode` on a non-diary operation; a diary mode that is missing
  or bound; an argument that is both written and bound.
- **Bindings:** a binding from a later step; a binding from a field the source
  doesn't have; a non-string source step or field.

Malformed revisions:
- a revision that reuses a completed step's id;
- a revision that goes over the reads left.

Valid copy and derive bindings pass, and so does a revision that binds from a
completed step. At execution, a resolution call that returns `null` for a
date fails the same argument check.

## Decided, and why

- **Binding is explicit: argument, source step, field.** An ordering list
  can't say which output fills which argument once a step has two
  predecessors.
- **Code resolves only a unique item.** Picking the top of a ranked list is a
  selection policy that can be wrong. Several items go to a resolution call,
  and the fixture's two shed tasks make that happen.
- **The resolution call reads the request.** A choice between two dates is a
  choice about what the user asked; without the request a failure would
  measure missing context, not the ability to choose.
- **Budget accounting is defined before the run.** A read is spent when it is
  dispatched and a call when it is made, in both arms, so "the same budget"
  holds in the code and not only in the text.
- **Case 2 is diagnostic for speed.** Filtering its samples by mechanism would
  leave too few to judge.
- **One resolution call per step, and a choice is an item, not a value.**
  Arguments bound from the same source share one choice, so two dates can't
  come from two events, and the run doesn't measure the same reasoning done
  twice.
- **Copy, choose and derive are separate cases, and each run records which
  one happened.** A case's design doesn't guarantee its mechanism.
- **A revision replaces what hasn't run.** Appending would leave a failed
  step in the plan. Completed steps are kept, so useful work isn't repeated.
- **Revision has three triggers: a binding failure, an operation error, or
  the answer call reporting something missing.** An empty read is an
  observation, and sometimes it is the answer.
- **Rubric review, not substring scoring.** Substrings pass "the shed is not
  green" and fail an answer that names a decoy in order to reject it.
- **Timing needs a margin and agreement between samples.** Two samples can't
  resolve a small difference, so a small difference is inconclusive.
- **The cache is left as it is, and said to be.** The backend keeps several
  prefixes warm, so no unscored call can promise a cold start. Balanced order
  is what keeps the comparison fair.
- **Both arms are minimal and share a budget.** A production-prompt baseline
  against a fresh plan prompt would measure prompt maturity. Unequal caps
  would measure the caps.
- **A fixture world, not stored turns.** Both arms have to see the same
  response to the same read, including reads the loop never made.
- **Read-only, four operations.** Writes bring in confirmation and undo,
  which is a separate question.
