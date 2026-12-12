# Answer mode: the loop, the plan, or both side by side

The flat-plan screening (`source/notes/proposals/2026-12-06-flat-plan-vs-react.md`)
compared a plan-then-execute arm with a step-by-step loop on a synthetic
world, eleven cases, two samples each. It found the two arms about equally
correct, with different failure modes, and too few samples to separate a
change from run-to-run spread. It cannot say how the plan does on real
requests over real memory, diary and kanban data.

This feature puts the plan arm in production, next to the loop, so the
operator can judge it on their own requests: run either one, or both on the
same request and choose the better answer without knowing which is which.
Every plan run is a run on `/assistant`, with the plan, each read, each
binding and every model call as its own row.

## The setting

**Answer mode** is a per-room setting on the assistant's membership row
(`chatroom_member.answer_mode`), shown in the chat's right-hand Settings
panel under the persona:
- **Loop** (the default): the production ReAct loop, unchanged.
- **Plan**: the plan mode answers instead of the loop.
- **Both (A/B)**: the loop answers, then the plan mode answers the same
  request, and the chat shows the two answers as Response A and Response B.

It applies from the room's next turn. A wake-up turn (Continue) always runs
the loop: it has no request of its own to plan for.

API: `GET /chat/api/rooms/<room>/answer-mode` returns
`{"mode", "modes", "tally"}`; `PUT` with `{"mode"}` stores it and returns the
same.

## Both: how a turn runs

1. The loop runs exactly as in Loop mode and posts its reply as a
   `kind="message"` row. Its run's metadata records `answer_mode: "loop"`.
2. The plan mode then runs as a second `AssistantRun` in the same process,
   with `answer_mode: "plan"` and `paired_run: <the loop's run>` in its
   metadata. It posts its answer as a `kind="alternative"` row whose meta
   holds `alternative_of` (the loop reply's uuid), `assistant_run_uuid` and
   `run_stats`. A plan run that fails still posts an alternative, saying what
   failed, so the pair always completes.
3. The two run one after the other, never in parallel: the M1 takes 10–15
   generative calls in a row before it needs a rest, and a plan run makes at
   most 7.

`alternative` is a terminal kind (it reaps the working bubble), and it is not
conversation: the prompt history keeps only `kind="message"` rows, so the
next turn sees the loop's answer whichever the operator preferred. This
keeps the loop's behaviour in Both identical to Loop mode, which is what
makes the comparison fair. `get_run_final_reply` accepts both kinds, so the
plan run's verdict row on `/assistant` finds its answer.

In Plan mode the plan's answer is an ordinary `kind="message"` reply and is
part of the conversation.

## The A/B pair in the chat

When an alternative arrives, the chat folds it and the message it names
into one block: **Response A** and **Response B**, side by side on a wide
screen and stacked on a narrow one. Which is A is decided per pair from the
loop reply's uuid, so it is stable across reloads but not always the loop.
The arms are not named until the operator chooses.

While the loop reply waits for its alternative (the plan run takes a few
more seconds), it is shown as usual. That gives away which answer came first;
hiding it until the pair is complete would make every Both turn slower to
read, and the operator asked for hands-on use, not a blind trial.

Under the pair: **A is better**, **B is better**, **Tie**, **Both bad**.
Choosing stores a preference and reveals which answer was the loop and which
the plan, each with a link to its run on `/assistant`. **Reveal** shows the
labels without choosing. A later choice replaces the shown one; every choice
is stored.

Preferences are append-only rows in `answer_preference`: room, the two
message uuids, the two run uuids, which arm was shown as A, the choice
(stored by arm: `loop`, `plan`, `tie`, `both_bad`), and when. The latest row
per pair is the current choice. The Settings panel shows the room's tally
(loop better, plan better, tie, both bad).

## The plan mode

`agents/plan_mode.py` is the engine: pure code, no database, the
screening's seventh configuration (the best measured) ported to production
reads.
- **One rewrite call** comes first (`rewrite_prompt`). It reads the
  request as written, with the conversation, and returns
  `{"retry_score", "clarity_score", "about_user", "about_assistant",
  "about_other", "cleaned_prompt"}`, the five scores before the prompt.
  `retry_score` is 1 (no sign of redoing anything) to 5 (something done
  before has to be done again); `clarity_score` is 1 (vague, unclear what
  the request is about) to 5 (clear what it is about). `about_user`,
  `about_assistant` and `about_other` say who the request is about, each
  on its own: 1 (not about the user / the assistant / someone else), 3
  (maybe), 5 (it is). All five are integer enums. `cleaned_prompt`
  is the request as one unambiguous prompt that stands on its own: it names
  the subject the request leaves to the conversation, and where the request
  asks for a redo it describes the task to carry out instead of saying so.
  Every later call gets `cleaned_prompt` as the request: it takes the place
  of the user's words as the final message (the acknowledgement and the
  exchange before it stay), and the system prompt says the request is
  restated. The scores are recorded on the row and decide nothing.
  Measured on stored calls of gemma4:e4b-mlx: `about_assistant` came back 5
  for a request about the assistant and 1 otherwise; `about_user` 4 for a
  request about the user's own things; `about_other` 1 in 15 of 16
  requests, among them requests about a relative and about a person from
  history, also when reworded and when the key was renamed. That is why
  nothing is gated on it. A code
  check reports a rewrite with a score outside 1 to 5 or an empty
  `cleaned_prompt`; the run then answers the request as written. In
  `single_turn` with the loop's head the request is a section already
  rendered into the head, and the rewrite call is not made.
  Measured on stored calls of gemma4:e4b-mlx: after a "try again", the
  answer call with the request as written refused to redo a table it had
  just made (3 of 3), with `cleaned_prompt` added as a section of the
  context it still refused (3 of 3), and with `cleaned_prompt` as the final
  message it made the table (3 of 3).
- **Whose facts a memory read returns** is decided in that same rewrite
  call. A person is a subtree `human.<name>` of the Q&A file that holds an
  identity card at `human.<name>.identity`; the subtree's path is the
  person's id. A subtree without a card (a household, a person nobody wrote
  a card for) belongs to nobody. When the file has people, the rewrite
  call's user prompt ends with a `people` section, one line per person (the
  id, then the card's answer; a card behind a locked shield is left out),
  and its object ends with one more key, `about_people`: the ids of the
  people the request asks about, chosen from that list. It comes after
  `cleaned_prompt`: placed before it, the prompt picked up remarks about
  the request ("this is a repeat request") and in one replay never ended.
  An id outside the list makes the rewrite unusable. The user's own id is
  the profile's `qa_person` field. Every `memory_query` of the run is then
  scoped (`seed_memory.PersonScope`): seed candidates under the user's
  subtree, under the subtree of anyone in `about_people`, and under
  nobody's stay; those under another person's subtree leave before the
  scorer runs. Kept facts of the people in `about_people` lead the result.
  Remembered claims are not scoped. With no `qa_person` and an empty
  `about_people` nothing is scoped. The recall filter's trace has a "whose
  facts" block: the user, the people, and the candidates that left. The
  user's own subtree is in scope by code, not by the model's choice: a
  plain "my …" request never put the user on the list. Measured on
  gemma4:e4b-mlx, a relation to the user was resolved to the right person
  in most replays but not all (one picked a sibling for a parent, two
  picked nobody for a sibling).
- **One areas call** scores every offered area (memory, diary, kanban,
  python: an area is offered when one of its operations is) from 1 to 5 for how relevant it
  is to the request, 1 a strong negative (irrelevant) to 5 a strong
  positive (relevant): `{"reasoning", "areas": {area:
  score}}`, every offered area a required key with an integer enum. It sees
  one line per area and no reads, and the same framed request as the plan
  call. A code check reports an object without a score from 1 to 5 for
  every area.
- **One draft call** returns `{"actions", "expected"}`, each a string of
  prose: the reads to take and in what order (no arguments), and what they
  should return. It is shown the reads of the areas scored above 1 only;
  when the scores can't be used, or every area is scored 1, it is shown
  every offered read. A code check reports a draft that is not an object or
  has an empty key; the plan is then made from the request alone.
- **One plan call** turns the draft into steps: the draft is a section of
  its user prompt, and its system prompt says so. It
  returns `{"steps": [...]}`. Each step has `id`, `action`,
  `args` and `expect`. An argument whose value comes from an earlier step is
  written in its own place as `{"from": <step id>, "field": <result field>}`
  (field left out when it has to be worked out). Per-operation `anyOf`
  schemas; a task, board or diary citation can only be a reference; dates
  match `YYYY-MM-DD`. The validator's problems buy **one repair**.
- **Execution** fills each reference: code copies from a step with exactly
  one result; a step with several results, or a value to work out, costs one
  **resolve** call for the whole step.
- **One revision** when a binding fails, a read fails, or the answer says
  something is missing; it has its own repair. The check refuses a revision
  step whose arguments are all written and match a read that already ran:
  its results are already in.
- **The answer call** returns `{"status": "answered"|"missing", "text"}`.
  A code check sends it back once (**answer_again**) when it leaves out a
  result of a read aimed at an earlier result.
- **Budget:** 5 reads, 10 model calls.

Reads offered, and their result fields (what a reference can name):

| Read | Arguments | Result fields |
|---|---|---|
| `memory_query` | `queries` | `uuid`, `text` |
| `diary_query` search | `mode`, `query` | `date`, `citation`, `text` |
| `diary_query` timeline | `mode`, `date_from`, `date_to` | same |
| `diary_query` day | `mode`, `citation`, `offset_days` | same |
| `kanban_query` | `query` | `kind`, `uuid`, `name` |
| `kanban_read` | `task_uuid` or `board_uuid` | `name`, `column`, `board`, `description` / `columns`, `tasks` |
| `python_run` | `description` | `output` |

Only the reads the room allows are offered: the same capability set, room
switches and diary availability the loop gets. The diary's `day` mode does
not exist in production; the plan mode runs it as a one-day timeline on the
cited entry's date plus the offset, and the entry's date comes from the
results this run has already read.

`python_run` is the python area's one operation, offered under the loop's
own capability. Its `description` is written, or a reference whose value
is worked out from an earlier step's results by the resolve call. The
binding runs it as the loop does: the loop's program writer
(`_write_python_program`, the `python_program` slot) writes the program
from the request and the description on a row of its own, then the
sandbox runs it. That writer call is outside the engine's 10-call budget.
The loop's independent review of the program before it runs is skipped,
as the plan mode skips the loop's other audits. The step's one result is
`{"output": <what the program printed>}`; a program that fails is a failed
step, which triggers the revision.

`agents/assistant_plan.py` binds the engine to `AssistantAgent`:
- Reads go through the loop's own dispatcher (`_dispatch_action`), so they
  hit the same code, caps and telemetry. Each read is an action row on
  `/assistant` with the production arguments it ran with; its reason names
  the plan step and how each argument was filled (written, copied, chosen,
  worked out).
- Model calls go through `_structured_completion` on the decide slot's
  models, with the engine's JSON schema sent as Ollama's `format` exactly.
  Each is a code-driven row: `rewrite_prompt`, `plan_identify_areas`, `plan_create_draft`, `plan_from_draft`, `plan_repair`, `plan_resolve`,
  `plan_revise`, `plan_revise_repair`, `plan_answer`, `plan_answer_again`,
  with prompts, response, tokens and timing.
- Every engine call's user prompt starts with the same XML head, built
  once per run by the loop's own `AssistantPromptBuilder` with the identity
  and calibration blocks: `room_background_note`, `room_topics` and
  `room_earlier` when the room background loads for the turn,
  `conversation_history_xml` (the loop's 30-message window and age caps),
  `user_settings_yaml`, `user_expertise_yaml`. The call's own material
  follows as XML sections of its own: `plan_draft`, `plan`, `read_results`,
  `why_the_rest_is_replaced`, `next_step`, `results_it_takes_arguments_from`.
  The user's local date, weekday and time end each call's system prompt.
- The request reaches every engine call the way the prompt layout sends it
  to the loop's decide call. In `single_turn` it is `current_user_request`,
  the head's first section. In `request_turn` and `exchange_turns` it is
  not in the user prompt at all: the user prompt is the context, the
  loop's fixed assistant acknowledgement follows it, and the request is the
  final user message, verbatim. In `exchange_turns` the user's previous
  message and this agent's reply to it stand between the acknowledgement
  and the request as turns of their own, when those are the two messages
  before the request. The turns come from the builder's `followup_turns`,
  so the plan's and the loop's are the same messages, and they are stored
  on each row's `followup_turns`. Each system prompt says where the request
  is (`REQUEST_TURN_LINE`, and `EXCHANGE_LINE` when the exchange is sent).
  A repair or a second answer continues after the request message.
  A plan reads the request through this context: on a replayed plan call
  whose request named no source, the plans with it searched the source the
  loop used (5 of 5) and the plans without it another (5 of 5). The plan
  instructions are the screening's: a sentence asking for a read of every
  source that could hold a part changed no plan on that replay. The answer call also gets the room's
  persona.
- The run's first row is the loop's own response-language classifier
  (`response_language_classifier`, with its detection gate when
  `assistant.response_language_gate` is on), on the same prompt and model
  slot as in the loop. Its highest-scored tag goes to the answer call, which
  is told to write in that language whatever language the results are in:
  results stored in one language pulled answers to a request in another into
  the results' language. When the classifier decides nothing (no model bound,
  a failed call) the answer is told to use the request's language.
- What the plan mode leaves out of the loop's turn: acceptance criteria,
  skills, the profile blocks in its own calls, the reply audit and source
  pills, writes, and stop/redirect controls. It is a read-only answerer;
  that is what the screening measured.

## /assistant

The new code-driven actions get descriptions. The run header shows the
answer mode and links a paired run (plan → its loop run, and loop → its
plan run when one exists).

## What this does not decide

The tally is the operator's reading, not a benchmark: requests chosen as
they come, one sample each. It says where to look, and the runs say why.
The WBS runtime work stays blocked on the screening's gate.
