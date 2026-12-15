# Operator Guide

## Start The App

Create and activate the venv, then run:

```bash
python3 main.py
```

The web app runs at:

```text
http://127.0.0.1:5000
```

Postgres must be available as `rainbox_production` unless `DATABASE_URL` is set.
Tests run against a separate `rainbox_claude` database (forced by
`conftest.py` at the `source/` root), so `pytest` never touches production
data — create it once with `createdb rainbox_claude`.
Ollama is the preferred local model provider; run it on
`127.0.0.1:11434`. Jan (`127.0.0.1:1337`) and LM Studio
(`127.0.0.1:1234`) remain supported alternatives for agent model groups.
Ollama must also have `embeddinggemma:300m` available for Q&A and memory
embeddings.

## Pages

Each subsystem has its own page; Flask-Admin (`/admin`) is the raw table-level
fallback.

- `/chat` — rooms, agents, SSE-streamed replies.
- `/prompt` — versioned system prompts (folder tree, clone lineage, diff).
- `/memory` — claim review: lifecycle actions (including scope changes),
  conflicts, tombstones, per-memory recall KPIs.
- `/memory/developer` — retrieval inspector: probe a query through the
  assistant's `memory_query` and the query_filter_router side by side, with
  candidate budgets, a room selector, and the models each stage runs on.
- `/cron` — the scheduler tree (System folder holds the seeded backup and
  memory-sync jobs).
- `/kanban` — boards, folder tree, task execution.
- `/git` — registered local repositories.
- `/commander` — a read-only file browser with two panels, driven by the
  keyboard; a repository on `/git` links to it.
- `/profile` — person profiles (folder tree, structured person fields,
  ordered language competence/preference rows, and per-topic knowledge
  calibration). The profile selected by the
  `profile.current` setting drives the assistant's identity block, its
  formatting defaults (dates, first day of week, times, measurement system,
  temperature, number/currency separators, language), and its knowledge
  calibration; explicit requests in a message always override the defaults.
  The formatting defaults render as comments inside the identity block, and
  both it and the calibration block are in every turn of a selected profile
  — there is no switch. The verification runbook (tests → browser → prompt
  inspection → live evals → gate) is `notes/profile-guidance.md`. Switching
  `profile.current` changes both blocks and posts a one-time notice into
  each room — room history is
  preserved, and the switch is **not** an audience boundary: to hand the
  screen to someone else, use a fresh room and the demo database.
- `/assistant` — assistant run inspector (traces, steps, write intents, and
  each step's collapsed debug log: active profile + block switch states).
  Every run starts with an `acceptance_criteria` step stating what you
  want and what the reply owes you, before any work. Inspect its
  `interaction_mode` to see how your message was taken, and its
  `uncertainties` to spot something the reply should not have treated as
  known. The call never sees the room's persona. It does not choose the
  reply language either: the separate classifier step decides; see
  `notes/assistant-design.md` §Acceptance criteria.

  Reading a run: the **Model calls** card is where the time went — one bar per
  model call, placed on the run's wall-clock span, so the gaps between bars are
  the time no model was working. It counts calls that have no step row of their
  own (the second opinion), which is why the LLM-calls figure can exceed the
  step count. Rows badged `warm-up` or `follow-up` are
  calls the loop made itself and cost none of the step budget; one badged
  `skipped` is a call that could not run at all (usually no model group bound —
  check `/agentmodel`). The page live-refreshes while a run works and keeps
  whatever you expanded open, so a long run can be read as it happens.
- In `/chat`, a working run shows one progress row — the step it is on, what it
  is doing, and what it has cost so far — and every assistant message carries
  `Inspect ↗` in its kebab, linking to the run behind it.
- In `/chat`, an assistant reply that rests on reads carries a **sources** pill
  ("3 sources") at the end of its action row, shown and hidden with the rest
  of the row. The pill opens the right sidebar's **Sources** panel on that
  reply; clicking it again closes it. The panel is a numbered list. Each item
  shows its name, linked to its page in a new tab when it has one: a stored
  fact, a Q&A entry, a board, a task, a web page. Under the name it shows the
  item's kind and its link (a uuid, URL or path) to copy. Picked from the
  sidebar select instead, Sources shows the newest reply in view that has
  any.

  The assistant names a reply's sources itself, and code keeps only links that
  occur in what that turn read. Anything else is dropped, and the drop is
  listed on the reply's row in `/assistant`. The next turn sees the earlier
  reply's sources beside it in its conversation history, as places to look
  again, not as facts. That covers the room's last 30 messages and the
  assistant only: other responders and the Discord/Telegram bridges relay the
  reply text without its sources.
- `/find` — paste a uuid (or a fragment, even typo'd) to learn what it is
  and jump to it; also searches mentions in chats/logs and the Q&A registry.
- `/memory/qa?id=<uuid>` — one Q&A registry entry, read-only: its path, kind,
  questions, answer or handler, and the jsonl file it came from. Where Find's
  Open link and a reply source naming a Q&A entry land. A shield-locked entry
  reads as not found.
- `/user` — identity card for a chat participant (`?id=<uuid>`).
- `/model`, `/modelgroup`, `/agentmodel` — model configs, fallback
  groups, agent bindings.
- `/activity` — every LLM call, its cost and its cache behaviour. Each row in
  Recent calls has an `inspect` link to the call in full: the messages that
  were sent, by role, and what came back. Prompt text is kept for 14 days;
  the metrics for 90.
- `/config` — typed operator settings (DB → env → default) with provenance.
- `/doctor` — environment health checks.

## Basic Chat Workflow

1. Open `/chat`.
2. Create or select a room.
3. Add agents to the room.
4. Make sure LLM-backed agents are bound to model groups on `/agentmodel`.
   The assistant binds per call, not as a whole: bind `assistant.default` and
   every one of its calls is configured, then bind an individual
   `assistant.<call>` row to move just that call to another group.
5. Post a human message.
6. Watch replies stream over SSE.
7. Hover an assistant reply for its actions; a reply that rests on reads has
   a sources pill there, opening the Sources panel.
8. To let the assistant carry on by itself, open the sidebar's Settings panel
   and press Continue. Continue count (1 to 3) is how many times it is woken;
   the first wake-up is immediate, and Sleep duration (30 s, 1 m, 2 m) is
   the pause after each reply before the next one, so the machine cools.
   Writing a message yourself ends the series, as does Cancel (the turn in
   progress still finishes). Each wake-up shows in the chat as a `wake` row.

Useful responder agents:

- `chat_structured`: structured chat reply with memory retrieval.
- `chat_unstructured`: plain-text chat reply with memory retrieval.
- `assistant`: bounded ReAct-style assistant with trace, read actions, skills,
  and controlled memory/kanban writes.
- `router`: structured triage reply.
- `query`: no-LLM Q&A retriever.
- `query_router`: Q&A hint plus router LLM.
- `query_filter_router`: Q&A retrieval, LLM relevance filter, router reply.
- `workspace_shell`: deterministic workspace-confined command runner.
- `kanban_worker`: LLM worker that executes assigned kanban cards.
- `edit_document_v1`…`v6`: the document-patching agent family.
- `tool_demo`: FunctionAgent demo with a multiply tool.
- `mcp`: FunctionAgent backed by MCP tools.

(`followup`, `housekeeping` and `assistant.run_summarizer` also exist but run as internal
helpers, and `direct_chat` backs one-to-one direct rooms — none of them are
room responders you add.)

## Long Rooms: The Room's Background

A turn reads a room's last 30 messages. What came before them reaches it as
the room's background: the topics the room keeps coming back to, and what
was wanted and how it went in the stretches before the window, with what
you explained there in your own words. It is written by rule from summaries
a local model makes of every 10 messages.

1. Bind `assistant.room_summarizer` on `/agentmodel` and turn on
   `housekeeping.room_summaries` in Settings. Chunks are then summarized
   after each turn, giving way to a new message.
2. For a room that already has history, open its page,
   `/assistant/housekeeping/room/<room uuid>` (linked from the room's Context
   panel in `/chat` and from its jobs on `/assistant/housekeeping`), and press
   **Summarize the rest**.
3. Read **as in the prompt** on that page: it is the text a turn would be
   given. Topics that are the same thing under two names are merged with
   **Look for topics that are one**.
4. Turn on `assistant.room_background` in Settings. Nothing changes on the
   room's page; the next turn in the room is given the text.
5. To see what a turn was given, open its run (`/assistant?id=<run>`): the
   **Before the turn** card says how many chunks, the sizes, and what gave
   way to the limit or why nothing was sent. The text itself is in the
   run's decide call.

A change to the summarizer's prompt starts a new series of chunks; the room
is then summarized again the same way. How it works, and the numbers:
"A room's background" in `housekeeping-design.md`.

## Memory Operations

Memory commands are sent as normal chat messages to a room with `query` (or
`query_filter_router` — both short-circuit them before any Q&A retrieval).

Examples:

```text
remember that I prefer concise technical answers
what do you remember?
what do you remember about technical answers?
why do you remember concise technical answers?
correct that I prefer long answers -> I prefer concise answers
forget concise technical answers
which memories did you use?
```

`correct` and `forget` tombstone the old/rejected value so the model cannot
silently re-learn it; a `correct` whose new value conflicts with a different
same-scope active claim is refused. Curate claims, resolve conflicts, and review
suppressed re-assertions on the `/memory` page (see `notes/memory-commands.md`).

When a memory doesn't surface where you expect it, check its **scope badge**
first (a room-scoped claim is recallable only inside its own chatroom — widen
it via the Scope… action), then its **Recall KPIs** (which queries pulled it
in, and whether the recall filter judged it relevant), then probe the exact
query on `/memory/developer`. The recall filter's scorer model is the
`assistant.memory_filter` slot on `/agentmodel` (else `assistant.default`);
the KPI retention window is the `memory.recall_fifo_capacity` setting.

### Declaring a relation, and checking it works

A **relation** turns a path prefix into one entry that answers "who are all my
X". Without it, a question with an N-entry answer set only ever reaches the
handful of entries the retrieval budget allows. See `notes/qa-system.md`,
"Derived rosters", for the schema.

**1. Declare it.** Create `relations.json` next to `question_answer.jsonl` in
your `customize.dir`:

```json
{
  "relations": [
    {
      "prefix": "human.<subject>.friend",
      "title": "friends",
      "complete": false,
      "shield": null,
      "questions": ["who are my friends", "my friends", "list my friends"]
    }
  ]
}
```

`prefix` must match the paths you already file those entries under, minus the
person segment. `shield` is required — `null` unless every entry under the
prefix carries the same shield name, in which case use that name.

**2. Repopulate.** Press **Repopulate Q&A memory** on `/config`. A
validation error names the offending declaration and changes nothing; fix and
press again.

**3. Check the roster before asking anything.** On `/memory/developer`, run one
of your authored questions verbatim. You get an **exact** hit — whose reply is
the rendered roster — provided no other visible entry claims that same
question. If one does, the alias is ambiguous and exact matching declines by
design; the roster then shows up among the candidates instead, which is equally
good for this check. Either way you are looking at the rendered roster:

```text
recorded friends (6):
- Alpha  [<qa_id>]
- Bravo  [<qa_id>]
...
```

Read the count first. `(6)` when you expect six means membership is right.
`(0)` means the declaration is valid but nothing matches `prefix` — almost
always a typo in it.

If the roster is *missing* after a successful repopulate, check the
declaration's `shield` before anything else: a shielded roster is hidden until
that shield is unlocked on `/config`, which looks exactly like absence. Only
once it is unlocked (or `null`) does a missing roster mean the members are not
shield-uniform — see the troubleshooting entry below.

**4. Test an unauthored phrasing.** Still on `/memory/developer`, try one you
did *not* author — "who do I hang out with". Whether the roster surfaces is a
property of the embedding model, not a guarantee of this design, so treat this
as something to test rather than expect: look for the roster among the
candidates carrying a `semantic` signal. It is worth testing because it is the
one thing authored aliases alone cannot do, and because a phrasing that fails
here is a phrasing worth adding to `questions`.

**5. Ask the assistant.** In a chatroom, ask your question normally. The reply
should draw on the whole roster rather than two or three members. A roster that
fits its character budget lists everyone; a longer one ends in an explicit
`… N additional recorded members omitted` line, so check for that marker before
reading a short list as a failure. If you want to see the retrieval behind it,
the run's `memory_query` step shows the candidates it was given.

**Names in the list.** A roster prints each member's `label`, falling back to
the raw final path segment when there is none — so a member filed under a
squashed slug shows up as that slug. Add `"label": "Albert Einstein"` to the entry to
control what is printed. It is display only: it is not indexed, so it does
**not** make that person findable by name. Reachability is what `questions` is
for.

Take the name from the entry's own `questions` or `answer`, not from the slug:
the slug has lost its word boundaries, and reconstructing them guesses. A
two-word given name squashed into a slug reads convincingly as a different
one-word name, and the roster would then print somebody's name wrong. See
`notes/qa-system.md`, "`label`, and why there are no tags", for how to choose
one.

**6. Confirm membership stays derived.** Add a new entry under the prefix,
repopulate, and ask again — the new person appears with **no edit to
`relations.json`**. That is the whole point: you maintain the entries, not the
list.

To undo, remove that declaration from `relations.json` and repopulate; its rows
are deleted and nothing else changes. Delete the whole file only when you want
every roster gone.

**Reading a member in full.** Each roster line carries the member's `qa_id`.
The assistant can pull that entry's whole text with `memory_query` by uuid, so
a roster is an index into your entries rather than a replacement for them.

Memory tables are inspectable in Flask-Admin under the Memory category:

- `MemoryClaim`
- `MemoryEvidence`
- `MemoryEmbedding`
- `MemoryRejectedValue`

## Feedback

Agent messages in `/chat` have feedback buttons.

- Upvotes and downvotes create `FeedbackEvent` rows.
- Downvotes can create `RetrievalEvent(stage='downvoted')` rows for same-turn
  memory/Q&A diagnostic context.
- Feedback rows can be promoted into eval cases from Python/admin workflows.

Inspect feedback in Flask-Admin:

- `FeedbackEvent`
- `EvalCase`
- `EvalRun`
- `EvalResult`

## Running Evals

Run active eval cases:

```bash
venv/bin/python -m evals.runner --active
```

Run a split:

```bash
venv/bin/python -m evals.runner --active --split regression
```

Run a specific case:

```bash
venv/bin/python -m evals.runner --case <eval-case-uuid>
```

Compare two runs:

```bash
venv/bin/python -m evals.compare \
  --baseline <baseline-run-uuid> \
  --candidate <candidate-run-uuid>
```

Sample recent production chat:

```bash
venv/bin/python -m evals.monitor --recent-chat --limit 50
```

## Database Backup

Back up the Postgres database as compressed, **public-key-encrypted** parts plus
a timestamped `.manifest.age`, on demand or on a schedule; tables that didn't
change since an earlier backup aren't stored again. rainbox holds only the
public key, so a compromised host can write backups but never decrypt them.

```bash
age-keygen -o backup-identity.txt          # one-time, offline; note the age1… public key
venv/bin/python -m backup.dump /path/to/backup-repo -r age1ql3z7h9...
```

To also push each backup off-machine, make the backup-repo a git repo with a
remote and set `RAINBOX_BACKUP_GIT_PUSH=1` (the encrypted file is committed and
pushed).

A disabled daily "Database backup" cron job is seeded under the **System**
folder on `/cron`; set the recipient + destination and enable it to run nightly.
Restore with `age -d -i identity | zstd -dc | psql`. Full usage, key setup, and
restore instructions: `notes/backup.md`.

**Where the scheduled backup reads its config:** the cron job resolves the
backup settings (`backup.repo`, `backup.age_recipient`, `backup.git_push`) from
Postgres `app_setting` first, then the matching env var, then the default — so
you can edit them on the **`/config`** page and they take effect without a
restart (also visible read-only in Flask-Admin under **Config**). The standalone
`python -m backup.dump` CLI is **flags/env
only by design** — it builds no app context and does not read DB settings, so a
manual run ignores values edited in the UI. See `notes/backup.md`.

## Inspecting Telemetry

Use Flask-Admin or direct SQL against `retrieval_event`.

Useful filters:

- `target_type="memory_claim"`, `"qa_entry"`, or `"skill"`
- `stage="retrieved"`, `"used"`, `"downvoted"`, `"considered"`, `"injected"`
- `source="chat_memory_retrieval"` (chat memory block)
- `source="memory.hybrid"` (assistant `memory_query`)
- `source="query_filter_router"` (Q&A filter/route decisions)
- `source="user_profile.retrieval"` (the assistant's always-on profile block)
- `source="skills.retrieval"` (skill injection)
- `source="chat_feedback"` (downvote linkage)

Interpret telemetry as evidence for inspection. Do not automatically delete or
demote memories from counters alone.

## Common Troubleshooting

### Agent Does Not Reply

Check:

- room membership includes the agent.
- the agent has a model group if it needs one.
- the relevant local provider is running for LLM-backed agents.
- the supervisor process is running.
- Flask-Admin `Inbox` and `Journal` rows for failures.

For the ReAct `assistant`, also open the linked `/assistant?id=<run-uuid>` run.
A handled model error or interrupted worker should produce all of the following:

- the run is terminal (`failed` or `killed`), not indefinitely `running`;
- the failed timeline step shows the exact system prompt, user prompt, model,
  error, and configured timeout when available;
- the run has an immediate fallback summary even if the summarizer model fails;
- `/chat` shows an operational “I stopped before completing this request”
  notice linking to the run, and the working bubble with its climbing
  “Worked for …” line is gone.

The supervisor performs this cleanup when it reaps a worker and at startup for
runs abandoned by a previous supervisor. If the process was running older code,
restart RainBox once so startup recovery can close those orphaned runs. Failure
notices are `kind="notice"`, so they are visible but are not fed back into the
assistant's conversation prompt.

### Seed-memory / QueryAgent retrieval fails

The curated Q&A pairs live in the `data_seed_memory` pgvector table, embedded from
`question_answer.jsonl`. If retrieval is empty or errors:

- pgvector extension is installed.
- Ollama is running and has `embeddinggemma:300m` available.
- Click **Repopulate Q&A memory** on `/config` to re-embed after editing the
  JSONL (or set `QUERY_AGENT_REBUILD_KB=1`). This (re)creates `data_seed_memory`.

### A declared relation produces no roster

Rosters come from `relations.json` in your `customize.dir`, beside
`question_answer.jsonl`. Two failure modes look different:

- **Repopulate fails with an error naming the declaration** — the file is
  malformed. Every field is validated: `prefix` (no empty segments, no
  newline), `title`, `questions` (non-empty, none collapsing to the same alias
  as another in the same declaration), `complete` (a boolean), and `shield`
  (**required** — `null` for unshielded, or a shield name). The registry is
  left exactly as it was; fix the file and press again.
- **Repopulate succeeds but the roster is missing** — the members are not
  shield-uniform. Every member under the prefix must carry the same shield as
  the declaration, with *unshielded* counting as its own class: one unshielded
  member beside a shielded one suppresses the roster. This is deliberate and
  silent, so that shielding a person never takes the knowledge base down. Check
  the `shield` on each entry under the prefix against the declaration's.

A roster reading `(0)` is not a failure — it means the declaration is valid and
nothing matches its prefix yet. It is also how a mistyped `prefix` shows up, so
check the spelling against the paths you meant.

### An exact question suddenly gives a different answer

The exact-alias table maps a normalized question to **every** entry claiming
it, and answers only when exactly one is visible. If two entries carry the same
question text, that alias is now ambiguous: exact matching declines and the
query falls through to normal retrieval, which may answer differently — or
better — than the arbitrary pick it used to get.

To find such an alias, run it on `/memory/developer`: an ambiguous one shows no
**exact** hit but several candidates whose `matched_question` is the same
string. Give each entry its own distinct phrasing to make the question exact
again. (Several near-identical phrasings on *one* entry are fine; those are one
claimant, not several.)

### Tests Cannot Connect To Postgres

In sandboxed runs, localhost Postgres can be blocked. Rerun tests with the
normal approval/escalation path so the process can connect to `localhost:5432`.

## Operational Principle

Prefer inspectable state over hidden automation. The useful path is:

```text
observe -> inspect -> promote to eval -> verify -> tune
```
