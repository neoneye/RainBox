# Postgres layer

The tables at a glance, and the queue helpers in `db/`. Every table and column is described in
[data-model.md](data-model.md).

Tables in the `rainbox` database (created on demand via `db.create_all()`). The supervisor/pipeline uses two:

```
inbox(id, agent_uuid uuid, enqueued_at timestamptz, payload text)
journal(id, inbox_id int, agent_uuid uuid, enqueued_at timestamptz, started_at timestamptz,
        updated_at timestamptz, state text, payload text, result text, routed_at timestamptz)
```

The model-tooling layer adds five more (native `uuid` keys, `jsonb` blobs, `timestamptz`):

```
model_config(id, uuid, model_name, arguments jsonb, available bool, size_bytes bigint, created_at, updated_at)
model_config_override(id, uuid, display_name, model_config_uuid -> model_config.uuid, overrides jsonb, created_at, updated_at)
model_group(id, uuid, name, requires_function_calling bool, created_at, updated_at)
model_group_member(id, group_uuid -> model_group.uuid, position, member_uuid)
agent_model_binding(id, agent_uuid unique, model_group_uuid -> model_group.uuid, created_at, updated_at)
```

`model_config` rows are synced from providers on startup but never deleted when a model disappears (only the `available` flag flips), so a past run's exact parameters stay recoverable by uuid. The sync refreshes the observational `size_bytes` and sets `is_function_calling_model` (from native capability metadata when available) on **new** rows; an existing row's `arguments` blob is otherwise left immutable, except via the explicit `python3 main.py --force-model-sync` which opts in to refreshing the capability flag on existing rows too. A `model_group_member.member_uuid` references either a `model_config` or a `model_config_override`, resolved override-first.

`agent_model_binding` links a code-defined agent (its `uuid` from `agents/config.py`) to the `model_group` it should run — the prioritized fallback list, e.g. a fast/low-quality vs a slow/high-quality strategy. Agents and their pipeline topology stay in code; only this model-to-agent assignment lives in the database, editable at runtime via `/agentmodel`. `init_db` seeds one unassigned row per code agent; `model_group_uuid` is nullable, with `ON DELETE SET NULL` so deleting a group just unassigns the agents that used it. `model_group.requires_function_calling` is a membership constraint: when set, only function-calling models/overrides may join, and `/agentmodel` only offers such groups to agents that declare `requires_function_calling`.

The group-chat feature adds five more:

```
chat_user(id, uuid, name, user_type text CHECK IN ('human','agent'), created_at)
chatroom(id, uuid, name, created_by uuid, created_at)
chatroom_member(id, room_uuid -> chatroom.uuid, user_uuid -> chat_user.uuid)  -- unique(room_uuid, user_uuid)
chat_message(id, uuid, room_uuid -> chatroom.uuid, sender_uuid uuid, text,
             content_type text, kind text, created_at)
workspace_shell_state(room_uuid -> chatroom.uuid, cwd text, env jsonb, updated_at)
```

`init_db` seeds exactly one `human` operator plus one `agent` `chat_user` per `agents/config` entry (reusing each agent's uuid), and a starter `general` room if none exist. Rooms have explicit membership (`chatroom_member`); a message's `content_type` is `markdown` or `json` — agent messages carry the agent's declared `reply_format`, human messages are auto-classified (valid JSON → `json`, else `markdown`). `chat_message.id` doubles as the incremental-fetch cursor (clients ask for messages `after` their last id). Posting a message runs `pg_notify('chat_events', {room_uuid, message_id})` in the same transaction, which the `/chat/stream` SSE endpoint forwards to connected browsers.

`chat_message.kind` separates user-facing messages from operator/debug rows. Normal chat rows use `kind='message'`; diagnostics such as `debug-memory`, `debug-query`, `debug-router`, `progress`, and `thinking` stay in the room for inspection but are filtered out of `StructuredChatAgent` prompts and folded in the UI. (`debug-router` is no longer written by anything; the rows an earlier triage agent left are still in their rooms, so the kind stays valid.)

The memory layer adds two provenance-oriented tables:

```
memory_claim(id, uuid, agent_uuid, scope, room_uuid, kind, subject, predicate,
             object, text, confidence, status, sensitivity, supersedes_uuid,
             created_at, updated_at, expires_at)
memory_evidence(id, uuid, memory_uuid -> memory_claim.uuid, provenance,
                source_type, source_id, excerpt, created_by_uuid, created_at)
```

`memory_claim` is the canonical remembered belief. `memory_evidence` is the audit trail; multiple evidence rows can attach to one claim, so a model-inferred candidate can later gain user-confirmed evidence without losing the original provenance. Retrieval only considers active, non-expired claims and excludes `secret` sensitivity unless explicitly allowed.

The feedback, telemetry, and eval loop add five more:

```
feedback_event(id, uuid, room_uuid, message_uuid, agent_uuid, rating, comment,
               created_by_uuid, created_at, metadata jsonb)
retrieval_event(id, uuid, target_type, target_id, stage, query, room_uuid,
                agent_uuid, journal_id, source, retrieval_rank,
                retrieval_score, filter_label, metadata jsonb, created_at)
eval_case(id, uuid, source_feedback_uuid, name, case_type, split, input jsonb,
          expected jsonb, rubric jsonb, status, created_at, updated_at)
eval_run(id, uuid, name, agent_role, config jsonb, started_at, finished_at,
         summary jsonb, is_baseline)
eval_result(id, uuid, eval_run_uuid -> eval_run.uuid,
            eval_case_uuid -> eval_case.uuid, score, passed, details jsonb,
            created_at)
```

`feedback_event` captures up/down feedback on user-facing agent replies and snapshots enough same-turn context to promote the feedback into an eval case later. `retrieval_event` is an event log for Q&A and memory retrieval decisions (`retrieved`, `accepted`, `rejected`, `used`, `downvoted`); counters are derived from it, not stored as mutable fields. `eval_case` / `eval_run` / `eval_result` are the deterministic benchmark loop used by `evals/runner.py`, `evals/compare.py`, and `evals/optimizer.py`.

- `agent_uuid` uses the native Postgres `uuid` type (16-byte). Python side uses `uuid.UUID`.
- All timestamps are `timestamp with time zone` (`timestamptz`). Python stores tz-aware `datetime.now(UTC)`.
- `inbox.enqueued_at` has a column-level default (`datetime.now(UTC)`); other timestamps are set explicitly by the helpers.
- `payload` and `result` are JSON-encoded strings in `text` columns (not `jsonb`).
- `state` is constrained to `processing`, `completed`, `failed`, `stopped` via a `CHECK` constraint (`journal_state_check`). The Python side uses `Literal["processing","completed","failed","stopped"]`.
- Indexes: `inbox(agent_uuid, id)`, `journal(agent_uuid, id)`, and `journal(state, routed_at)` for the routing query.

Helpers in `db/` (all use `db.session` under a pushed Flask app context — no connection argument):

- `init_db(app)` — `db.create_all()` inside an app context.
- `reset_demo_data()` — wipe both tables (used by the `/demo` button).
- `enqueue(agent_uuid, payload)` — append to an agent's inbox.
- `take_item(agent_uuid)` — atomic pop from inbox + insert into journal as `processing`. Returns `(journal_id, payload)` or `None`.
- `journal_update(journal_id, state, result=None)` — transition a journal row to `completed` / `failed` / `stopped`, optionally attaching a JSON result.
- `fetch_unrouted_completed()` — list journal rows that completed but haven't been routed yet (the supervisor's routing-pass query).
- `mark_routed(journal_id)` — set `routed_at = now`, used after enqueueing to the next agent or to skip terminal rows.
- `agent_uuids_with_work()` — set of agent UUIDs whose inbox is non-empty (used by the supervisor's wake-up pass).

`processing → completed` is the normal path; an exception in `handle()` journals `failed`. `stopped` is the Stop button's outcome on a direct-chat turn: the API stamps `journal.stop_requested_at` (`cancel_room_turns`), the worker's `StopWatch` (`agents/turn_stop.py`) polls it and cuts the model call — a blocked read included, via a `SIGUSR1` handler that raises — and `Agent.run` journals the item `stopped` with the partial reply (`notes/direct-chat.md`, "Stopping a turn").
