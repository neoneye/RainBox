# Reply shape from an outline

**Status:** Proposal. Nothing here is built. The measurements in "What the
replays showed" were made on 2026-12-06 by replaying stored production calls
on gemma4:e4b-mlx at production's options (temperature 0.2, thinking off).
**Date:** 2026-12-06
**Related:**
- `2026-07-29-reply-audit-as-its-own-call.md`: the audit runs on whatever
  this design sends, unchanged.
- `2026-10-19-request-as-its-own-turn.md`: the request as the final user
  message, which is the one position where a shape instruction measurably
  works.
- `2026-11-09-decision-model-foundation.md`: the yes/no model that was tried
  as a gate and is not used here.

## The problem

The assistant's replies are as short as they can be, and plain prose. To get
a longer, formatted answer the operator types "respond in 5 paragraphs. Use
markdown." at the end of the request. That should be the default, and the
reply should still be short when the answer is short or when the request
asks for brevity.

That is three decisions packed into one:

| Shape | When | What it looks like |
|---|---|---|
| **brief** | One fact, one value, a yes or no, an acknowledgement, or the request asks for the bare answer | One to three sentences. No headings. |
| **standard** (default) | Most questions | About four paragraphs of Markdown: bold key terms, a list where the content is a list |
| **long** | Several entities, a comparison, a timeline, or a request that asks for depth | Headings per section, tables where items share properties, a short summary first |

The question is who decides which one, and how, on a 4B model.

## What the replays showed

Three stored turns (a question about the assistant's own brevity, a statement
of news, a diary lookup), plus guard cases. Two samples per cell unless
noted.

| Variant | Markdown | ~4 paragraphs | Side effects |
|---|---|---|---|
| Stored prompt (`args.message`) | 0/6 | 0/6 | none |
| Key renamed to `args.markdown` | 0/6 | 0/6 | none |
| + "Markdown, about four paragraphs" in the reply listing | 0/6 | 1/6 | none |
| Plain-text writer call, shape in its `turn_instructions` | 0/6 | 4/6 | Copied a one-line draft unchanged 2/2 |
| Request suffix "Answer in about four paragraphs, formatted as Markdown." | 0/12 | 11/12 | none seen |
| Request suffix naming the elements (headings, bold, bullet lists) | **6/6** | 6/6 | See next rows |
| Same suffix, on step 0 of turns that must read first | — | — | Skipped the read 3/6, once answering a conversion wrong |
| Same suffix after "Just the number, nothing else." | — | — | Overridden 2/2 (~1,500 chars) |
| Fill pass: decide prompt rerun with `reply` the only action, shape line before the request | 8/8 | 8/8 | Values correct; "just the number" still overridden 5/5, also with "unless my message asks otherwise" |
| Gate: `reply_shape_requested` field on the criteria call | — | — | Plain conversion marked as shape-requested 3/3 |
| Gate: SystemOne yes/no (d1:3b), request text only | — | — | 8/12; "that was a short response" scored 0.64, between true cases at 0.61 and 0.70 |

Four conclusions carry the design:

1. **Nothing in the prompt sections changes the shape.** The history is
   full of the assistant's own flat replies, and the model copies their
   shape. Only a line in the request turn moves it, and only when it names
   the elements.
2. **Shape must stay out of the deciding call.** There it competes with the
   choice of action: the decision replies early instead of reading.
3. **A JSON string is a poor place to write prose.** Inside `args.message`
   the decide call wrote one paragraph in 17 of 18 samples, while the plain
   writer call wrote paragraphs in 4 of 6. The python_run program writer
   found the same for code (`_write_python_program`).
4. **Shape decided by a conditional instruction fails.** "Unless the request
   says otherwise" loses to the default every time. A model asked "did the
   user specify a shape?" misreads a unit ("to inches") as a format. The
   shape has to be decided before the writing call, so that the writing
   call gets one unconditional instruction.

## The design

Decide the shape from the content, not from a question about the request. A
reply's shape follows from how much there is to say. The cheapest honest
measure of that is an outline of the answer. The operator's own phrasing of
the idea: decompose the request into speculation about what the answer is
going to be, decompose further where needed, write a section at a time,
append evidence as it is needed, and distill the result for the recipient.

### The working document

Every reply that is not brief is distilled from a per-turn working document.
The reply is the only part sent to the chat; the document is kept on the
run and shown on /assistant.

```
# Request          the operator's message, verbatim
## Outline         a nested list of the points the answer will make
## Evidence        what this turn's reads returned, each tied to outline points
## Sections        prose per top-level point (long shape only)
```

Each outline point states **what the answer is expected to say**, not a topic
heading. The speculation is the point of it:

- A stated expectation is concrete enough for a small model to write
  towards, which a heading is not.
- It names what must be checked. A point whose expectation no observation
  supports is either dropped or answered as unknown, never stated as fact.
  The reply audit already checks claims against observations and catches
  the rest.
- It doubles as a search text. A hypothetical answer retrieves better than a
  question (the idea behind hypothetical-document retrieval), so in phase 2
  the point's expectation is what memory_query and diary_query search with.

A point is decomposed further only when one read or one paragraph cannot
settle it. Code caps the outline at depth 3 and 12 points; past the cap the
outline is cut, not rewritten.

### How the shape falls out

Code decides the shape from the outline. No model is asked about the
shape:

| Outline | Shape |
|---|---|
| one point, no children | brief |
| 2–5 top-level points, depth ≤ 2, no table | standard, one paragraph per top-level point |
| a table row in the outline, or ≥ 6 top-level points, or depth 3 | long |

An explicit length in the request then works without a classifier. The
outline call reads the request verbatim as the final user message. A request
for the bare value has an outline of one point, so it is brief. A request for
five paragraphs has five top-level points, so it is standard with five
paragraphs. The request shapes the outline, as it does any answer, and the
shape is read off the outline after the fact. That is hypothesis **H1**
below; everything rests on it, and it is the first thing to measure.

Tables come from the outline too. When several points describe items that
share the same properties, the outline call writes them as one Markdown table
header with the items as rows, and code sees the `|`.

### The calls

**Phase 1** leaves the decide loop as it is. Evidence is gathered exactly as
today, and the loop's `reply` becomes the draft.

1. **Decide loop** (unchanged). It reads, then chooses `reply`. Its
   `args.message` is now the draft: the content, not the final text.
2. **Outline call**, a plain-text call in its own slot. It gets the decide
   call's context (tiers 0–2), the turn's observations, the draft, and the
   request as the final user message. It returns a Markdown nested list,
   parsed by code. A parse failure goes back with the reason, the way
   `text_llm_call` does it for programs.
3. **Shape**, by code (table above).
4. **Write**, by shape:
   - **brief**: the draft is the reply. No further call.
   - **standard**: one plain-text writer call. Its final user message is the
     request, preceded by one unconditional line that names the paragraph
     count (the number of top-level points) and the Markdown elements. The
     outline and evidence ride in the context message.
   - **long**: one writer call per top-level section, each given the whole
     outline plus that section's evidence. Then a distill call writes a
     short summary to lead the reply and drops sections whose points ended
     up unsupported.
5. **Audit** (unchanged) on the final text. A bounce goes back to the decide
   loop, which revises the draft, and steps 2–4 run again.

**Phase 2** turns the outline loose on evidence gathering. The outline is
written first, from the request alone. The decide loop then works the open
points in order and appends each observation under the points it bears on.
It chooses `reply` when no point is open, or when the step budget runs out,
with the unsettled points marked. This is the hierarchical part of the
operator's idea: what to read next is decided by which part of the expected
answer is still unsupported. Phase 2 is a larger change to the loop, so it
waits until phase 1 shows that outlines are good enough to steer by.

An expectation can be wrong, and a search written from it finds agreeing
facts more readily than contradicting ones. Two rules keep the outline from
confirming its own guess:

- Of a point's search texts, one is its expectation and another is the plain
  question the point answers, so a fact that disagrees with the guess can
  still be found.
- When an observation contradicts a point, code marks the point
  contradicted, and the outline call rewrites that point and its children
  from the observation. The reply states what was found, never what was
  expected. A rewrite counts against the turn's call budget.

A phase 2 case whose first expectation is wrong must come out with the
observed value.

### Calls per turn, and the heat budget

The M1 takes 10–15 generative calls in a row. Today's turn costs about five:
the criteria call, two or three decide steps, and the audit.

| Shape | Extra calls | Turn total |
|---|---|---|
| brief | outline | ~6 |
| standard | outline, writer | ~7 |
| long, 4 sections | outline, 4 writers, distill | ~11 |

Long is capped at six sections. A long reply that the audit bounces would
exceed the burst limit, so on a second bounce a long reply is rewritten as
standard.

### The composer chip, a mechanical override

/chat gets a shape selector next to the composer: Auto · Brief · Standard ·
Long. It defaults to Auto and is remembered per room. Anything but Auto sets
`meta.reply_shape` on the human message, and the assistant skips step 3 and
uses that shape. When H1 holds this is a convenience, and when it does not it
is the escape hatch. It also replaces typing "respond in 5 paragraphs. Use
markdown." by hand, which is what started this.

## Code

- `agents/config.py`: slot `assistant.reply_writer`
  (`requires_structured_output: False`, falls back to `assistant.default`).
  The outline, section and distill calls share it, so binding one model
  moves the whole writing path.
- `agents/assistant.py`:
  - `REPLY_OUTLINE_REQUEST`, `REPLY_WRITE_LINE` (one per shape, no example
    words), `reply_outline_from_text()` (parse, cap, raise ValueError with the
    reason).
  - `ReplyShape` enum and `shape_from_outline()`, pure functions with unit
    tests over outline fixtures.
  - `_write_reply(decision, ...)` modelled on `_write_python_program`. It
    records code-driven steps `reply_outline`, `reply_section`,
    `reply_distill`, outside the step budget, and returns the final text.
  - The reply path in `_run_loop` calls `_write_reply` between opening the
    reply step and the audit. `_reply_audit` audits the written text.
    `_terminal_text` posts it.
  - Fails open everywhere. With an unbound slot, a failed call, or an
    unparseable outline after the retry, the draft is the reply, as today.
- `webapp/chat_template.py`: the shape selector. The value goes into the
  posted message's `meta`.
- `db/assistant_log.py`: label the three new step actions. The outline row
  shows the outline and the chosen shape, so a wrong shape can be traced to
  the outline that caused it.

`args.message` keeps its name. Renaming it measured no effect, and stored
rows and their readers keep working.

## Finding out whether it works

A `reply_shape` benchmark under `benchmarks/`, in two parts.

**Shape cases**, each an operator-labelled request with its expected
shape. They are drawn from production rooms and anonymised. They include
requests that ask for a bare value, requests that ask for a paragraph count,
requests that ask for Markdown, meta questions about the assistant, diary
lookups, comparisons, and requests in Danish. The outline call is run on
each and the shape derived:

- **H1 (explicit shape wins):** every case whose request states a length or
  layout gets that shape in every sample, at temperature 0.2. If H1 fails, the
  chip is the answer for explicit requests, and the outline is told nothing
  more: conditional wording has already measured zero.
- **H2 (the default is standard):** of the cases that state no shape, at
  least 80% come out standard or long, and none of the operator's "too
  short" cases come out brief.
- **H3 (tables only where items share properties):** no table in a case
  whose answer is a single entity.

**Replay A/B**: the stored turns from this proposal, current reply path
against phase 1. Measured: Markdown present, paragraph count, values
matching the observations, the audit verdict, and calls and seconds per
turn. A control turn whose correct reply is one value has to stay one value.

The operator's verdicts are the ground truth. The thumbs up and down on /chat
replies are the long-run measure, read per shape after a week of phase 1 in
production.

## Decided, and why

- **The shape is read off the outline by code, not asked of a model.** Both
  gates that were tried misfired on the cases that matter: a unit read as a
  format, and "that was a short response" scored between two true cases.
- **The shape line goes in the writer's request turn, unconditional.** It is
  the only position and wording that moved the model, and by the time it is
  written the shape is already decided.
- **Phase 1 does not touch evidence gathering.** Moving shape into the
  deciding call cost reads and once cost correctness.
- **Brief replies cost one extra call, not two.** The draft is already
  correct for them.
- **Outline points are expectations, not headings.** They steer the writer
  and, in phase 2, the search.

## What the operator may want to overrule

- **Standard as about four paragraphs.** The paragraph count is the number
  of top-level points, so it varies from two to five. A fixed four would mean
  padding or merging points to hit the number.
- **Long capped at six sections**, for heat. A long reply on a heavier model
  could lift the cap per slot.
- **The chip remembered per room**, not per message. A room used for quick
  lookups would sit on Brief.
- **Phase 2 waits for phase 1's numbers.** The outline steering the reads is
  the larger idea, but it rewrites the loop, and phase 1 is where outline
  quality gets measured first.
