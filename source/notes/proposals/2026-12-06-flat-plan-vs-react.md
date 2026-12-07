# Flat plan against ReAct: a screening experiment

**Status:** Eight configurations run; none passed. Built
(`benchmarks/flat_plan.py`) and run eight times on 2026-12-06 and
2026-12-07, on gemma4:e4b-mlx. The code holds the seventh configuration; the
eighth was reverted. The plan arm has stopped improving: the fifth and
seventh both reached 12 of 14, against the loop's 14, with different
failures. The eighth fell to 7 of 22 against the loop's 15.
- **The first configuration failed:** the plan arm was correct in 2 of 14
  runs and the loop arm in 6 of 14. The outcome was **Drop this
  configuration**. Defects in the benchmark itself dragged both arms down.
- **The second configuration** came after fixing those defects. The plan arm
  was correct in 9 of 14 runs and the loop arm in 13 of 14. The outcome was
  **Revise**: the plan arm loses on correctness, and it fails on any argument
  that has to be worked out from an earlier result.
- **The third configuration** rejects a search text that names an earlier
  step's id. The plan arm was again correct in 9 of 14 runs; the loop arm in
  14 of 14. The outcome was **Revise**. The rejection fired, but the repairs
  repeated the same plan, so it turned wrong answers into invalid plans.
- **The fourth configuration** constrains the schema: in a plan a uuid
  argument can only be a reference, and a date must be `YYYY-MM-DD` or a
  reference. The plan arm was correct in 10 of 14 runs; the loop arm in 14 of
  14. The outcome was **Revise**. Every uuid dependency now works. Every date
  dependency still fails: cases 4b and 4c are 0 of 2 in all four runs.
- **The fifth configuration** adds a diary read that takes an entry's
  citation, which a plan can only write as a reference, and a day offset.
  The plan arm was correct in 12 of 14 runs; the loop arm in 14 of 14. The
  outcome was **Revise**, on correctness alone. Every plan and revision was
  valid, and every binding resolved to the right value, including the first
  choice bindings. Both failures are the answer call leaving out one of two
  entries it had read.
- **The sixth configuration** made the answer call mark every result use or
  skip before its text. The plan arm was correct in 9 of 14 runs; the loop
  arm in 14 of 14. The outcome was **Revise**. Case 4c was fixed, but in five
  runs the required keys ran to the output cap as whitespace. The change was
  reverted.
- **The seventh configuration** is the fifth plus a check in code: an
  answer that leaves out a result of a read aimed at an earlier result is
  sent back once. The plan arm was correct in 12 of 14 runs; the loop arm in
  14 of 14. The outcome was **Revise**. Case 4c was fixed, but the check sent
  back a correct 4a answer, which came back wrong, and one case 1 plan
  failed.

See "Result" below.
**Date:** 2026-12-06
**Related:**
- `2026-12-06-adaptive-wbs-execution.md`: the adaptive WBS RFC. Its runtime
  work is blocked on this screening, which has not passed. Nothing in this
  experiment needs the RFC's jobs, tables, coordinator or recovery code.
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

All seven runs used gemma4:e4b-mlx on Ollama 0.40.18: 7 cases × 2 arms × 2
samples. All 28 answers of each run were reviewed against the rubric. Each
configuration has its own output directory, because `--decide` refuses mixed
fingerprints.

| Case | Run 1 loop | Run 1 plan | Run 2 loop | Run 2 plan | Run 3 loop | Run 3 plan | Run 4 loop | Run 4 plan | Run 5 loop | Run 5 plan | Run 6 loop | Run 6 plan | Run 7 loop | Run 7 plan |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 0/2 | 0/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 0/2 | 2/2 | 1/2 |
| 2 | 2/2 | 0/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 |
| 3 | 0/2 | 0/2 | 2/2 | 1/2 | 2/2 | 0/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 |
| 4a | 2/2 | 0/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 1/2 | 2/2 | 1/2 |
| 4b | 0/2 | 0/2 | 2/2 | 0/2 | 2/2 | 1/2 | 2/2 | 0/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 |
| 4c | 0/2 | 0/2 | 1/2 | 0/2 | 2/2 | 0/2 | 2/2 | 0/2 | 2/2 | 0/2 | 2/2 | 2/2 | 2/2 | 2/2 |
| 5 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 0/2 | 2/2 | 2/2 |
| **All** | **6/14** | **2/14** | **13/14** | **9/14** | **14/14** | **9/14** | **14/14** | **10/14** | **14/14** | **12/14** | **14/14** | **9/14** | **14/14** | **12/14** |

The loop arm changed only through the fixes both arms share: the operation
descriptions, the per-operation schemas and the fixture's diary search. Its
columns show how much of run 1 was the benchmark's fault.

### Run 1: Drop this configuration

Initial plans stayed invalid after their repair in 5 of the 7 cases (1, 2,
4a, 4b and 4c), and in case 3 both revisions were invalid. Drop follows from
validity alone; the review doesn't change it. The loop arm replied in all 14
runs, but only 6 of those replies are correct.

**Why the plans failed.** The plan format had a separate `bind` object that
maps an argument to `{"step", "field"}`. All eight invalid initial plans
misread it the same way: as a name for a step's own result, not as the
source of an argument. Where a later step needed the value, the model wrote
a gap in the text, a literal variable name, or a reference object inside
`args`.

**Defects in the benchmark.** They are part of why both arms failed:
- the `kanban_query` description said it matches "every word of its argument
  query", and the loop sent a list of words 11 times, each rejected and each
  costing a call;
- the fixture's diary search matched entry text only, so searching for a
  date found nothing, even on a day with entries;
- the plan prompt never explained what a binding is, and the repair note
  listed symptoms only;
- the `bind` schema accepted any key, so structured output did nothing to
  stop wrong argument names.

### What changed for run 2

- **References in the argument's own place.** An argument taken from an
  earlier step is written where the argument goes, as
  `{"from": <step id>, "field": <result field>}`. Without `field`, the value
  has to be worked out (derive). Code moves these into bindings before
  validation and execution. The plan prompt and the repair note both say this
  in a sentence.
- **Per-operation schemas.** Structured output for both arms is an `anyOf`
  with one variant per operation (and per diary mode). Each variant names
  exactly that operation's arguments with their types, and allows a
  reference wherever a value may come from an earlier step. Wrong argument
  names and a list for `query` can no longer be written.
- **Descriptions.** `kanban_query` matches "all the words of its argument
  query, one search text". The diary search finds entries "whose text or
  date matches it".
- **The fixture's diary search matches dates.**

A check run of cases 1, 2 and 4a (12 runs) came first: all 12 correct.

### Run 2: Revise

Every initial plan was valid after at most one repair. Revisions stayed
invalid in cases 3 and 4c. The plan arm was correct in 9 runs, the loop in
13, which fails the "no more than one fewer correct" rule. In case 3 it
recovered in 1 of 2 exercised samples, against the loop's 2 of 2.

**What worked.** Copying a uuid from a search into a read: five copy
bindings ran (case 2 twice, case 3 once, case 4a twice), all to the right
value. In case 2 the first plans wrote `task_uuid` as prose, the validator
rejected them, and the repair wrote the reference. The plan arm was faster in
case 1 (3.8–3.9 s against 5.1–5.2 s) and in the overhead case 5 (0.59× the
loop's time). Case 4a showed no clear difference.

**What failed.** No choose or derive binding ever ran, so P3 still has no
measurement for them. Wherever an argument had to be worked out from an
earlier result, the plan did not write a reference. It did one of these:
- wrote the dependency as prose inside a free-text query, such as
  `"query": "date from find_purchase_day"`, which the schema allows because a
  query is any string;
- used a memory search as computation, such as
  `"queries": ["the day after the date found in search_shed_painting"]`;
- left the dependent read out of the plan.

That is how both case 4b plans and both case 4c plans failed:
- **4b:** neither plan read the purchase day's other entries. Both answers
  restated the purchase, and the answer call reported them as answered.
- **4c:** neither run produced an answer. One revision repeated an earlier
  search; the other went over the reads left, twice.
- **Case 3, R13:** the revision wrote `task_uuid` as text, and its repair
  reused a completed step's id.

The loop's one failure (case 4c) read "Saturday before 1999-05-17" as the
wrong day and reported no entries for it.

**What run 2 showed.** On gemma4:e4b-mlx, with this format, a flat plan works
when every dependent argument is a field to copy, and is faster there. It
fails when an argument has to be worked out (a date, "the day after"). That
is the case the RFC's zero-LLM read budget doesn't cover anyway. The loop,
fixed by the same defect fixes, went from 6 to 13 of 14. Most of its first
run's failures were the benchmark's.

### What changed for run 3

- **A search text that names an earlier step's id is rejected**
  (`named_step_problems`), with a reason that says to write a reference in
  that argument's place. Only ids that can't be ordinary words (with an
  underscore, a hyphen or a digit) are looked for.
- **The plan prompt says a search text holds only the words to look for,**
  and that a value depending on an earlier step's results is always a
  reference. The memory read's description says it works nothing out; the
  loop arm sees that description too.

### Run 3: Revise

Plans were invalid after repair in case 4c, and revisions in cases 3 and 4c.
The plan arm was correct in 9 runs and the loop in 14. In case 3 the plan arm
recovered in 0 of 2 exercised samples, against the loop's 2 of 2. Case 1
stayed faster for the plan arm (3.5–4.2 s against 5.7–6.1 s), and case 5 took
0.78× the loop's time. Only case 2's two copy bindings ran.

**The rejection fired and the repair did not help.** In case 4c one plan put
step ids inside two memory queries and a search text. The repair moved the
wording around and kept the ids, so the plan stayed invalid. In run 2 that
case had ended "missing"; here it ends "invalid plan". Both are failures.

**Repairs repeat the plan.** Both case 3 revisions wrote the uuid as a string
shaped like a reference: `"from_kanban_query.uuid"` and `"from:step2.uuid"`.
Both repairs returned the same string unchanged. The schema allows any string
in `task_uuid`, so structured output didn't stop it. Case 3 went from 1 of 2
to 0 of 2.

**Case 4b's one success was not planned.** The plan searched the diary for
"on the day", found nothing, and the revision wrote the date it had seen as a
literal timeline. The other sample searched once and restated the purchase.

**The loop got 14 of 14.** Its one failure in run 2 (the painting day in 4c)
did not recur.

### Replayed after run 3

Both case 3 revision calls were replayed with one change: `task_uuid` and
`board_uuid` accept only a reference, not a string. A plan can't know a uuid
it hasn't read, and a revision can refer to the step that read it.
- R01's revision wrote `{"from": "kanban_query", "field": "uuid"}`, a valid
  copy reference where it had written a string.
- R24's revision was valid but planned only the kanban search, not the read.

That is one of two fixed, from one replayed call each. It is not a run.

**What run 3 showed.** Three configurations on gemma4:e4b-mlx. The loop went
6 → 13 → 14 of 14 as the benchmark's defects were fixed. The plan arm went
2 → 9 → 9.
- **Copies work** when the plan writes them, and the plan is faster where it
  works.
- **The model doesn't write a reference for a value it has to work out.** No
  choose or derive binding ran in any run, so P3 is measured only for copies.
- **Prompt sentences and validator rejections didn't change that.** A repair
  mostly repeats the rejected plan.
- **Constrained decoding is the one lever that changed a reply.** That is the
  uuid replay, one call.

### What changed for run 4

Only the schema. The prompts are those of run 3.
- **In a plan, `task_uuid` and `board_uuid` accept only a reference.** A plan
  can't know a uuid it hasn't read.
- **Dates are `YYYY-MM-DD` by pattern, or a reference.** The loop arm's dates
  and uuids are constrained to their shape too. A check call first confirmed
  that Ollama enforces `pattern`. It also showed the risk: told to write
  prose into a date, the model wrote an invented date instead.

### Run 4: Revise

Every initial plan was valid on its first call. Revisions stayed invalid in
case 4c. The plan arm was correct in 10 runs and the loop in 14. In case 3
both arms recovered in 2 of 2 exercised samples. Timing:
- case 1 faster for the plan arm (2.3–3.3 s against 4.2–4.7 s);
- case 2 faster too (2.5–2.6 s against 3.8–4.1 s), with no repair;
- case 4a slower (5.5–6.5 s against 3.9–4.8 s), because of a revision;
- case 5 at 0.67× the loop's time.

**Uuid dependencies work.** All four copy bindings (cases 2 and 3, both
samples) ran to the right uuid, on the first plan or the first revision.
Case 3, 0 of 2 in run 3, is 2 of 2.

**Date dependencies don't.** No plan wrote a reference for a date in any of
the four runs:
- **4a, R11:** the plan's timeline used an invented date, `2023-06-15`. That
  is the risk the check call showed: the pattern forced a date where the plan
  had none. The read found nothing, and the revision wrote the date it had
  seen. The answer is correct, through a wasted read and a revision.
- **4b:** both plans searched the diary for text like "on the same day",
  found nothing useful, and restated the purchase.
- **4c:** both plans used memory searches as date arithmetic. One named
  `step_shed` where the id was `search_shed`, so the step-id check missed
  it. Both revisions went over the reads left.

**What run 4 showed.** Four configurations on gemma4:e4b-mlx. The plan arm went
2 → 9 → 9 → 10 of 14; the loop 6 → 13 → 14 → 14.
- **A reference is written when it is the only thing the schema allows.**
  That is how every uuid dependency came to work.
- **Where a literal is also allowed, the model writes a literal.** It writes
  prose where any string is allowed, and an invented date where the pattern
  allows only a date. Prompt sentences, validator rejections and repairs
  didn't change that.
- **The date cases are the RFC's real dependent reads.** A day found by one
  read and used by the next is what A.13's zero-LLM budget is meant to cover.
  They fail in every configuration.
- **No choose or derive binding ran in any run.** P3 is measured only for
  copies.

### What changed for run 5

- **A diary day read.** `diary_query` with mode `day` takes `citation`, an
  entry's citation, and `offset_days`, a whole number of days. It lists every
  entry on that entry's date plus the offset; 0 is the entry's own day. "The
  same day" and "the day after" become a reference to the entry that was
  found, plus a number.
- **In a plan, `citation` accepts only a reference, and `offset_days` only a
  written integer.** The loop arm gets the same read, with the citation
  written as a literal of its shape.
- **The timeline read is unchanged,** so a plan can still write dates.

A check call on case 4b before the run wrote
`{"from": "find_purchase_day", "field": "citation"}` with offset 0. It was
the first reference for a date dependency in any configuration.

### Run 5: Revise

Every initial plan and every revision was valid after at most one repair.
The plan arm was correct in 12 runs and the loop in 14. That misses the "no
more than one fewer correct" rule by one, and it is the only failure `--decide`
reports. In case 3 both arms recovered in 2 of 2 exercised samples. Timing
showed no clear difference in cases 1 and 4a; case 5 took 0.95× the loop's
time. The loop arm also used the day read, and got shorter with it: three
calls in cases 4a, 4b and 4c.

**Every binding resolved to the right value:**
- **7 copies:** case 2's and case 3's uuids, and case 4a's citations.
- **4 choices,** the first in any run: cases 4b and 4c, where the search
  returned three entries. One resolution call per step picked the purchase
  entry and the painting entry.
- **No derive binding ran.** P3 has costs for copy (no call) and choose (one
  call per step), and none for derive.

**The two failures are in the answer call, not the plan.** In case 4c both
plan runs searched, chose the painting entry, and read the day after, which
returned both 1999-05-16 entries. The answer call then quoted the first
entry and left out the lake walk, in both samples. The loop's reply, written
by its decide call from the same results, named both.

**One wasted read.** In case 4a, R15's plan read offset 1 where the request
meant the same day. The answer call reported it missing, and the revision
read offset 0 by reference. The answer is correct.

**What run 5 showed.** Five configurations on gemma4:e4b-mlx. The plan arm went
2 → 9 → 9 → 10 → 12 of 14; the loop 6 → 13 → 14 → 14 → 14.
- **The planner writes executable plans once every dependent argument has a
  reference-only shape.** This held in all seven cases, for copies and
  choices.
- **That took an operation change, not a prompt.** Date dependencies became
  executable only when the read took a citation instead of a date.
- **The plan arm's remaining gap is answer completeness.** It is not
  planning.
- **No speed advantage remains in this run.** The loop's day read made it as
  short as the plan in the dependent cases.

### What changed for run 6

Only the plan arm's answer call. Before its text, it wrote a `results` object
with one required key per result (step id, `#`, result number), each `use` or
`skip`. The text had to cover every result marked `use`. The schema put
`status` first, then `results`, then `text`.

Replays of the stored answer calls chose this wording over two others, one
call per case:
- **"asked" / "not asked":** all four calls marked every result "not asked"
  and replied missing;
- **a list of the results used:** case 4c still left out the lake walk;
- **use / skip:** case 4c named both entries, and case 4b answered the
  plumber.

### Run 6: Revise

Every plan and revision was valid. The plan arm was correct in 9 runs and the
loop in 14.
- **Case 4c was fixed:** 2 of 2, both 1999-05-16 entries named.
- **Five runs ended "invalid answer":** both samples of cases 1 and 5, and
  one of 4a. In each, the model judged some of the results and then wanted to
  close the object. The required keys didn't allow it, so it wrote whitespace
  until the 1,024-token cap. The runaway happened where the remaining results
  were irrelevant memory hits, after a `use`.
- **Case 4a, R16:** the plan also read offsets 1 and -1, the wrong days. The
  citation binding was right; the offsets were the plan's literal numbers.

### Replayed after run 6

The four failing answer calls (cases 1, 4a, 4c and 5) were replayed with
three variants:

| Variant | Ran to the cap | Case 4c complete |
|---|---|---|
| The same keys, none required | 0 of 5 | no: the lake walk left out again |
| An array of use/skip of exactly the result count | 3 of 4 | no: ran to the cap |
| Required keys named by each result's citation, path or uuid | 3 of 4 | yes |

**What run 6 showed.** On gemma4:e4b-mlx under Ollama's structured output,
a required judgement for every result keeps the answer complete, but the
model writes whitespace to the cap whenever it wants to stop before the last
key. Optional judgements never run away and never force coverage. No variant
did both, so the answer call is back to run 5's.

### What changed for run 7

Run 5's configuration, plus a check in code after the answer call
(`uncovered_results`):
- It looks at the reads aimed at an earlier result, the steps with a
  binding.
- A result counts as covered when at least half of its words appear in the
  answer.
- If any result is left out, one more answer call (`answer_again`) lists them
  and says to cover each one the request asks about, and leave out the rest.
  It counts against the call budget.

Replays of run 5's stored answers chose that wording. A looser one ("covers
each of them, or says why it does not answer the request") fixed 4c, but in
4a it added a true but unrequested fact from the wrong-day read.

### Run 7: Revise

Every plan and revision was valid after at most one repair. The plan arm was
correct in 12 runs and the loop in 14. Case 1 was slower: one plan run took
25 s. Case 5 took 0.68× the loop's time.
- **Case 4c was fixed:** 2 of 2. In one sample the check fired and the second
  answer named both entries; in the other the first answer already did.
- **The check fired on every 4a and 4b run** that read the anchor day. There
  the answer rightly leaves out the entry the question starts from. In 4b
  both second answers stayed correct.
- **4a, R28: the check broke a correct answer.** After a revision the answer
  named the latch. The check listed the anchor entry and the wrong-day read
  as left out, and the second answer said the results were missing.
- **Case 1, R07: a planning failure.** The first plan was cut off partway
  through a day read; it tried to use the citation read for a date. The
  repair dropped the memory read for a kanban search, and the answer said
  the shed's colour was not in the results.
- **Bindings:** 7 copies and 5 choices, all to the right value. Case 1's
  revision made a choice among two kanban tasks, which wasn't needed. No
  derive ran.

### What seven runs show

| | Run 1 | Run 2 | Run 3 | Run 4 | Run 5 | Run 6 | Run 7 |
|---|---|---|---|---|---|---|---|
| Loop | 6 | 13 | 14 | 14 | 14 | 14 | 14 |
| Plan | 2 | 9 | 9 | 10 | 12 | 9 | 12 |

- **The loop arm is at ceiling on this benchmark.** It has answered all 14
  in five straight runs, since the benchmark's own defects were fixed.
- **The plan arm reaches 12 and stops there.** Every fix since run 5 moved a
  failure rather than removing it. The answer check fixed 4c and broke a 4a.
  The citation read fixed the date cases, and in run 7 it tempted a case 1
  plan into a read it couldn't write.
- **Planning works only on reference-only arguments.** gemma4 writes a
  reference only where the schema allows nothing else. Prompt sentences,
  validator rejections and repairs didn't change that. Reads have to take
  ids (a uuid, a citation), not values (a date).
- **The speed advantage didn't survive.** Once the loop had the same reads,
  the plan arm was not clearly faster on the timed cases. Only case 5, a
  single read, stayed faster: 0.68× in run 7.
- **P3:** a copy costs no call, and a choice costs one resolution call per
  step. Derive never ran in seven runs, so its cost is unmeasured.

### Four more cases, run on their own

Run 7's failures came from mechanisms added to the benchmark (the
reference-only citation, the answer check), and the loop arm never met them.
Four cases were added to test whether the loop's 14 of 14 holds on requests
aimed at those mechanisms. They ran alone, on run 7's configuration, two
samples per arm, on 2026-12-07 (`~/flat-plan-runs-9`).

| Case | Request | Loop | Plan |
|---|---|---|---|
| 6a | What did I write on 1999-05-16? | 2/2 | 2/2 |
| 6b | What did I write the day before I swept the shed floor? | 2/2 | 2/2 |
| 6c | Which column is the shed roof task in, and what did I write on the day I painted the shed? | 0/2 | 2/2 |
| 6d | What did I write the day after I returned the library books? | 2/2 | 2/2 |
| **All** | | **6/8** | **8/8** |

- **6a, the bare date.** Both plan runs hit the same trap as run 7's R07.
  The first plan chose the day read, whose citation can only be a reference,
  with nothing to refer to. It wrote whitespace to the output cap, about
  17 s. The repair searched the date and the answers were correct, at 20 s
  against the loop's 3.5 s. The loop's 2 of 2 is partly luck: both runs wrote
  `diary:1999-05-16#1`, a citation they had never read, guessed from the
  format, and it happened to exist.
- **6b, a negative offset.** Both arms searched, took the sweeping entry, and
  read offset -1. In the plan arm a choice binding picked the entry, and the
  answer check sent each answer back once; both came back complete.
- **6c, two chains in one request.** The plan arm ran both: the kanban search
  and read (a copy), and the diary search and day read (a choice). Its
  answers named the roof task's column and both 1999-05-15 entries. The loop
  read the task, then answered the diary half from the search alone, so it
  never read the painting day and left out the leek soup, in both samples.
- **6d, an empty day.** Both arms read the day after the library entry and
  found nothing. Both answered that nothing was written that day. The plan
  arm's answer call marked that "missing", which spent a revision on a
  repeated read. The text the user gets is correct.

Together with run 7 on the original seven cases, both arms are at 20 of 22.
They fail on different things:
- **The plan arm fails on traps the harness set:** a reference-only argument
  with nothing to refer to, and the answer check.
- **The loop fails on answering early:** a multi-part request where the
  first results look sufficient.

### Run 8: Drop this configuration

The eighth configuration removes the trap 6a found. The diary day read also
takes a literal `date` in place of the citation, so a plan has a valid way to
write a bare date. All eleven cases ran, two samples per arm, on 2026-12-07
(`~/flat-plan-runs-10`). The operation description changed for both arms,
because they share it.

| Case | Plan | Loop |
|---|---|---|
| 1 | 0/2 | 2/2 |
| 2 | 2/2 | 2/2 |
| 3 | 0/2 | 2/2 |
| 4a | 0/2 | 2/2 |
| 4b | 0/2 | 0/2 |
| 4c | 1/2 | 2/2 |
| 5 | 2/2 | 2/2 |
| 6a | 2/2 | 1/2 |
| 6b | 0/2 | 2/2 |
| 6c | 0/2 | 0/2 |
| 6d | 0/2 | 0/2 |
| **All** | **7/22** | **15/22** |

- **The literal date fixed 6a and broke everything that depends on a date.**
  Both 6a plans read the day by date and answered correctly in one read. But
  given a literal option, six plans wrote an invented date for a day that
  depends on an earlier search: `2024-01-01` five times, `2023-10-27` once.
  This is the failure run 4 removed by making the citation reference-only. In
  4c the revision recovered with the right date twice. In 6b and 6d it did
  not: two answers say the day before has no entries.
- **The whitespace runaway came back.** Five plans (4a twice, 4b, 6c twice)
  stopped at `"citation":` and wrote whitespace to the output cap; four
  repairs did the same. The day read's schema is now an `anyOf` of a
  reference-only citation and a literal date, and gemma4 stalls inside it.
- **The plan arm also got worse on cases without a date.** Case 1 planned a
  day read and no memory read twice, so the shed colour was never looked up.
  Case 3 stopped at the search both times, once at the wrong task.
- **The loop fell from 20 of 22 to 15 of 22 on the same cases.** 4b and 6d
  went from 2/2 to 0/2. In 6d both runs searched memory only, then said the
  books were never returned. In 4b both answered from the search without
  reading the day. Its prompt changed only in the day read's description.
  So two samples per case do not separate a configuration's effect from
  run-to-run spread, for either arm.

The configuration is reverted. On gemma4, a reference-only argument gets
written as a reference; offering a literal next to it gets an invented
literal. The bare-date trap stays, and the fix is not in the schema.

**Next.** No configuration passed the gate. On gemma4:e4b-mlx the plan
arm's best (configuration 7) is about as correct as the loop overall, with
different failure modes, and not clearly faster except where nothing depends
on an earlier read. Run 8 also shows that two samples per case are too few:
the loop moved 5 runs between two configurations that differ in one
sentence of its prompt. The WBS runtime work stays blocked on the gate. What
would move it:
- **Hands-on evidence on real requests.** The chat's answer-mode setting runs
  the production loop and a production port of the plan arm on the same
  request, and asks which answer is better. Every plan run is on the
  `/assistant` page: the plan, each read, each binding, the answer call.
  See `docs/superpowers/specs/2026-12-07-answer-mode-ab-design.md`.
- **A bare-date fallback outside the schema.** For example, the executor
  could turn a search whose text is a date into a day read, so the plan
  never has to choose.
- **A larger case set,** with more samples, so that 2 runs either way don't
  decide it.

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
   `{"steps": [...]}`, where each step is `{id, action, args, expect}`:
   - `args` holds every argument. One the model can write now is written as
     its value. One that comes from an earlier step is written in its own
     place as a reference: `{"from": <earlier id>, "field": <result field>}`
     for copy and choose, or `{"from": <earlier id>}` with no field for
     derive. Code moves references into the step's bindings
     (`normalize_step`). A step's dependencies are exactly the steps it
     refers to, so there is no separate ordering field.
   - `expect` states what the step is expected to return.

   The schema is an `anyOf` with one variant per operation and diary mode,
   naming that operation's arguments, so argument names and types are
   enforced by structured output. Dates must match `YYYY-MM-DD`, and a uuid
   argument accepts only a reference, since a plan can't know a uuid it
   hasn't read. The operation descriptions list each
   operation's arguments and its result fields, so the model has fields to
   name. It writes no uuids, versions or permissions.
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
whether written or referred, every reference's shape, and every
binding's source and field. It checks a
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
_CITATION = re.compile(r"^diary:\d{4}-\d{2}-\d{2}#\d+$")


def _text(v: Any) -> bool:
    return isinstance(v, str) and v.strip() != ""


def _iso_date(v: Any) -> bool:
    """Exactly YYYY-MM-DD, so that comparing two of them as strings
    compares them as dates."""
    if not isinstance(v, str) or not _DATE.match(v):
        return False
    try:
        date.fromisoformat(v)
    except ValueError:
        return False
    return True


def _uuid(v: Any) -> bool:
    return isinstance(v, str) and bool(_UUID.match(v))


def _citation(v: Any) -> bool:
    return isinstance(v, str) and bool(_CITATION.match(v))


def _offset(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _queries(v: Any) -> bool:
    return isinstance(v, list) and v != [] and all(_text(q) for q in v)


def arg_spec(action: str, args: dict, names: set[str]) -> dict[str, Callable] | None:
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
    if mode == "day":
        return {"mode": _text, "citation": _citation, "offset_days": _offset}
    return None


def argument_problems(where: str, action: str, args: dict,
                      bound: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """What is wrong with one operation's arguments. `bound` names the
    arguments a binding will supply; at execution it is empty, because every
    binding has resolved into `args`."""
    spec = arg_spec(action, args, set(args) | set(bound))
    if spec is None:
        return [f"{where} needs mode search, timeline or day, written in args"]
    problems = []
    for name, ok in spec.items():
        if name in args and name in bound:
            problems.append(f"{where} both writes {name} and takes it from a step")
        elif name in args and not ok(args[name]):
            problems.append(f"{where} has an invalid {name}")
        elif name not in args and name not in bound:
            problems.append(f"{where} is missing {name}")
    unknown = sorted((set(args) | set(bound)) - set(spec))
    if unknown:
        problems.append(f"{where} has unknown arguments {', '.join(unknown)}")
    start, end = args.get("date_from"), args.get("date_to")
    if isinstance(start, str) and isinstance(end, str) and _iso_date(start) \
            and _iso_date(end) and start > end:
        problems.append(f"{where} ends before it starts")
    return problems


def normalize_step(step: dict) -> dict:
    """The step as the executor reads it: each argument written as a
    reference to an earlier step ({"from": <id>, "field": <result field>},
    field optional) moves from `args` into `bind` as {"step", "field"}."""
    args = step.get("args", {})
    if not isinstance(args, dict):
        return step
    literal, bind = {}, {}
    for name, v in args.items():
        if isinstance(v, dict) and "from" in v:
            bind[name] = {"step": v["from"], **({"field": v["field"]} if "field" in v else {})}
        else:
            literal[name] = v
    return {**step, "args": literal, "bind": bind}


def reference_problems(where: str, args: Any) -> list[str]:
    """Arguments written as objects that are not a valid reference."""
    if not isinstance(args, dict):
        return []
    problems = []
    for name, v in args.items():
        if not isinstance(v, dict):
            continue
        if "from" not in v:
            problems.append(f"{where} writes {name} as an object without from")
        elif set(v) - {"from", "field"}:
            problems.append(f"{where} refers to an earlier step for {name} with keys "
                            "other than from and field")
    return problems


_IDENTIFIER = re.compile(r"[_\-0-9]")


def named_step_problems(where: str, args: dict, earlier: Iterable[str]) -> list[str]:
    """Search texts that name an earlier step's id: a dependency written as
    prose, which no read can resolve. Only ids that can't be ordinary words
    (with an underscore, a hyphen or a digit) are looked for, so a search
    text that happens to share a plain word with an id passes."""
    ids = [i for i in earlier if isinstance(i, str) and _IDENTIFIER.search(i)]
    problems = []
    for name, value in args.items():
        texts = value if isinstance(value, list) else [value]
        for i in ids:
            pattern = re.compile(rf"(?<![\w-]){re.escape(i)}(?![\w-])")
            if any(isinstance(t, str) and pattern.search(t) for t in texts):
                problems.append(f"{where} names the step {i} inside {name}; a value "
                                "from an earlier step is a reference with from and "
                                "field, in that argument's own place")
                break
    return problems


def plan_problems(plan: Any, completed: dict[str, str] | None = None,
                  reads_left: int = MAX_READS) -> list[str]:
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
        problems += reference_problems(where, step.get("args", {}))
        step = normalize_step(step)
        sid, action = step.get("id"), step.get("action")
        args, bind = step.get("args", {}), step.get("bind", {})
        if not _text(sid):
            problems.append(f"{where} has no id")
        elif sid in actions:
            problems.append(f"{where} reuses the id {sid}")
        if not isinstance(args, dict) or not isinstance(bind, dict):
            problems.append(f"{where} has args that is not an object")
            continue
        if action not in READS:
            problems.append(f"{where} uses {action!r}, which is not one of "
                            f"{', '.join(READS)}")
            continue
        for name, src in bind.items():
            source = src.get("step") if isinstance(src, dict) else None
            fld = src.get("field") if isinstance(src, dict) else None
            if not isinstance(source, str) or source not in actions:
                problems.append(f"{where} takes {name} from something that "
                                "is not an earlier step")
            elif fld is not None and (not isinstance(fld, str)
                                      or fld not in RESULT_FIELDS[actions[source]]):
                problems.append(f"{where} takes {name} from a field that "
                                f"{actions[source]} results do not have")
        problems += argument_problems(where, action, args, set(bind))
        problems += named_step_problems(where, args, actions)
        if isinstance(sid, str) and _text(sid) and sid not in actions:
            actions[sid] = str(action)
    return problems
```

These are each rejected with a reason, and they become the validator's unit
tests. Malformed plans:
- **Envelope and shape:** a top level that is not an object; a string where a
  step should be; a step without an id; a duplicate id; a write operation.
- **Arguments:** a timeline without dates; a timeline that ends before it
  starts; a null query; a query written as a list; an invalid date; a compact
  date such as `19990501`; an unknown argument, whether written or referred;
  a `mode` on a non-diary operation; a diary mode that is missing or referred.
- **References:** an argument object without `from`; a reference with keys
  other than `from` and `field`; a reference to a later step; a reference to
  a field the source doesn't have; a non-string source step or field.
- **Prose dependencies:** a search text or memory query that names an earlier
  step's id.

Malformed revisions:
- a revision that reuses a completed step's id;
- a revision that goes over the reads left.

Valid copy and derive references pass, and so does a revision that refers to
a completed step. At execution, a resolution call that returns `null` for a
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
