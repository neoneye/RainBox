"""Database facade.

This package's submodules are db.models, db.queue, db.model_config, db.chat,
db.assistant, db.memory, db.feedback, db.eval, db.cron,
db.kanban, db.settings. This `__init__` is the facade that re-exports their
public names
so callers can simply `import db`; it also owns the app/db lifecycle
(make_app, init_db).
"""
import logging
import os
from pathlib import Path

import sqlalchemy as sa
from flask import Flask

from providers import PREFERRED_PROVIDER_ID

from db.models import *  # noqa: F401,F403  re-export db, models, constants, label helpers, psycopg_dsn
from db.queue import *  # noqa: F401,F403  re-export queue ops (enqueue, take_item, ...)
from db.model_config import *  # noqa: F401,F403  re-export model config/overrides/groups/bindings
from db.chat import *  # noqa: F401,F403  re-export chat rooms/users/messages/NOTIFY/seed helpers
from db.chat import _chat_event_payload  # noqa: F401  db/test_chat_streaming.py imports this private helper
from db.assistant import *  # noqa: F401,F403  re-export assistant trace ops (start_assistant_run, append_assistant_step, finish_run, ...)
from db.memory import *  # noqa: F401,F403  re-export memory claim/evidence ops
from db.feedback import *  # noqa: F401,F403  re-export feedback + retrieval-telemetry ops
from db.eval import *  # noqa: F401,F403  re-export eval case/run/result + promotion ops
from db.cron import *  # noqa: F401,F403  re-export cron tree/scheduler/firing ops
from db.kanban import *  # noqa: F401,F403  re-export kanban board/task/agent ops
from db.git import *  # noqa: F401,F403  re-export git tree ops + repo inspection
from db.bridges import *  # noqa: F401,F403  re-export chat-bridge connector/folder/binding ops
from db.prompt import *  # noqa: F401,F403  re-export system-prompt tree + version-lineage ops
from db.persona import *  # noqa: F401,F403  re-export persona tree + revision ops
from db.profile import *  # noqa: F401,F403  re-export person-profile tree + data ops
from db.profile_calibration import *  # noqa: F401,F403  re-export knowledge-calibration subtree ops
from db.profile_languages import *  # noqa: F401,F403  re-export multilingual profile subtree ops
from db.settings import *  # noqa: F401,F403  re-export app_setting registry/accessors
from db.find_uuid import *  # noqa: F401,F403  re-export the cross-table fuzzy uuid lookup
from db.activity import *  # noqa: F401,F403  re-export llm_call recording + /activity aggregation
from db.benchmark import *  # noqa: F401,F403  re-export benchmark_result recording + retention
from db.benchmark_vision import *  # noqa: F401,F403  re-export /benchmark_vision trial recording + retention
from db.assistant_log import *  # noqa: F401,F403  re-export the assistant run read model
from db.housekeeping import *  # noqa: F401,F403  re-export the after-the-turn job queue and its record
from db.decisions import *  # noqa: F401,F403  re-export the decision models' call record
from db.room_topics import *  # noqa: F401,F403  re-export a room's recurring topics and their members
from db.diary import *  # noqa: F401,F403  re-export diary source/publication/retention ops

#: The SQLAlchemy session, re-exported so a caller who has `import db`
#: writes `db.session` rather than `db.session` — the second `db` being
#: the extension object this facade re-exports from db.models. Binding the
#: scoped_session itself is safe: it is a registry proxy that resolves to
#: the current app context on each attribute access, not a live session.
session = db.session  # noqa: F405  `db` comes from the db.models re-export

logger = logging.getLogger(__name__)


def make_app() -> Flask:
    """Build a Flask app wired to the Postgres database.

    Used by webapp.py directly and by core.py/agent.py to obtain an
    app context they can push for db.session access."""
    _root = Path(__file__).parent.parent  # source/
    # Flask(__name__) inside a package resolves root_path to db/, so the
    # static folder must be anchored explicitly to the source root.
    app = Flask(__name__, static_folder=str(_root / "static"))
    app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get(
        "DATABASE_URL", DEFAULT_DATABASE_URL
    )
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    # Flask-Admin uses flashed messages (and thus the session), which require a
    # secret key. This is a local single-user demo, so a fixed dev default is
    # fine; override with SECRET_KEY for anything exposed beyond localhost.
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "rainbox-dev")
    db.init_app(app)
    return app


def _migrate_ollama_native_args() -> None:
    """Rewrite legacy OpenAI-compat-shaped Ollama config arguments to the native
    `Ollama(...)` shape: api_base→base_url (stripping /v1), timeout→
    request_timeout, drop api_key/is_chat_model. Runs in init_db; idempotent (a
    row already in native shape produces no change)."""
    changed = False
    for cfg in db.session.query(ModelConfig).filter(ModelConfig.provider == "ollama"):
        a = dict(cfg.arguments or {})
        before = dict(a)
        if "api_base" in a:
            base = str(a.pop("api_base") or "")
            if base.endswith("/v1"):
                base = base[: -len("/v1")]
            a["base_url"] = base.rstrip("/") or "http://127.0.0.1:11434"
        if "timeout" in a:
            a["request_timeout"] = a.pop("timeout")
        a.pop("api_key", None)
        a.pop("is_chat_model", None)
        if a != before:
            cfg.arguments = a
            changed = True
    if changed:
        db.session.commit()


def _migrate_cron_message_targets() -> None:
    """Convert legacy message-job targets (a chatroom NAME, optionally '#'-prefixed)
    to the chatroom uuid, so renaming a room can't break a cron job. Idempotent:
    a value that is already a uuid (or empty) is left alone; a name with no
    matching room is cleared (firing then falls back to the cron room)."""
    from uuid import UUID

    changed = False
    for job in db.session.query(CronJob).filter(CronJob.action_type == "message"):
        tgt = (job.target or "").strip()
        if not tgt:
            continue
        try:
            UUID(tgt)
            continue  # already a uuid
        except (ValueError, TypeError):
            pass
        room = db.session.query(Chatroom).filter_by(name=tgt.lstrip("#")).first()
        job.target = str(room.uuid) if room else ""
        changed = True
    if changed:
        db.session.commit()


def _migrate_profile_preferred_name() -> None:
    """Rename the profile data key `preferred_name` to `given_name`: the old
    key was a name posing as an addressing policy; the policy is now the
    `address_as` enum and the name is `given_name`. Idempotent — a row
    without the old key is untouched; a row that already has `given_name`
    keeps it and drops the old key. Nothing else is written: the addressing
    policy is the operator's to set on /profile."""
    changed = False
    for row in db.session.query(Profile):
        data = dict(row.data or {})
        if "preferred_name" not in data:
            continue
        old = data.pop("preferred_name")
        if not str(data.get("given_name") or "").strip() and str(old or "").strip():
            data["given_name"] = old
        row.data = data
        changed = True
    if changed:
        db.session.commit()


def _column_exists(table: str, column: str) -> bool:
    return db.session.execute(
        sa.text(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name=:t AND column_name=:c"
        ),
        {"t": table, "c": column},
    ).first() is not None


def _column_default(table: str, column: str) -> str | None:
    return db.session.execute(
        sa.text(
            "SELECT column_default FROM information_schema.columns "
            "WHERE table_name=:t AND column_name=:c"
        ),
        {"t": table, "c": column},
    ).scalar()


def _add_column_if_missing(table: str, column: str, ddl: str) -> None:
    """ALTER TABLE only when the column is genuinely absent. A plain
    `ADD COLUMN IF NOT EXISTS` is logically idempotent but still takes an
    ACCESS EXCLUSIVE lock on EVERY startup — and init_db runs in every
    process (webapp, each spawned agent, each pytest), so an unconditional
    ALTER deadlocks against any session merely holding an open read
    transaction on the table. The information_schema pre-check makes the
    steady state lock-free. IF NOT EXISTS stays in the guarded DDL so two
    processes racing through a legacy DB's first post-upgrade startup can
    both pass the pre-check without the loser crashing."""
    if not _column_exists(table, column):
        db.session.execute(
            sa.text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {ddl}"))


def _migrate_room_chunk_parts() -> None:
    """Bring a `room_chunk` table from before parts existed up to date: the
    chunk's phrase is `summary`, there are `parts` and `audit` columns, and a
    series is keyed by its prompt version too. Each step runs only when it is needed,
    so a current database takes no lock."""
    if _column_exists("room_chunk", "asked") and not _column_exists("room_chunk", "summary"):
        db.session.execute(sa.text("ALTER TABLE room_chunk RENAME COLUMN asked TO summary"))
    _add_column_if_missing("room_chunk", "parts", "parts JSONB")
    _add_column_if_missing("room_chunk", "audit", "audit JSONB")
    _add_column_if_missing("room_chunk", "statements", "statements JSONB")
    old_key = db.session.execute(sa.text(
        "SELECT 1 FROM pg_constraint WHERE conname = 'room_chunk_key'")).scalar()
    if old_key:
        db.session.execute(sa.text(
            "ALTER TABLE room_chunk DROP CONSTRAINT room_chunk_key"))
        db.session.execute(sa.text(
            "ALTER TABLE room_chunk ADD CONSTRAINT room_chunk_series_key "
            "UNIQUE (room_uuid, chunk_size, overlap, prompt_version, seq)"))


def _backfill_chatroom_positions() -> None:
    """One-time: give existing chatrooms a `position` reflecting their current
    visible order (created_at, then id) so adding the column doesn't visibly
    reshuffle the left panel. Idempotent: runs only while every row still shares
    one position value (the freshly-migrated state — COUNT(DISTINCT position) <=
    1); once positions diverge (a real reorder, or this backfill) it's a no-op,
    so a later reorder is never clobbered."""
    distinct = db.session.execute(
        sa.text("SELECT COUNT(DISTINCT position) FROM chatroom")
    ).scalar()
    if (distinct or 0) > 1:
        return
    db.session.execute(sa.text(
        "UPDATE chatroom c SET position = sub.rn FROM ("
        "  SELECT id, (ROW_NUMBER() OVER (ORDER BY created_at, id) - 1) AS rn"
        "  FROM chatroom"
        ") sub WHERE c.id = sub.id"
    ))
    db.session.commit()


def _retype_direct_chat_only_rooms() -> None:
    """One-time repair: a room whose only agent member is the direct-chat
    responder IS a direct room, so type it as one.

    The /chat member picker used to offer that responder, so an operator could
    build an `agents` room around it — a room that answers nothing (the
    responder is enqueued for direct rooms only) and whose Settings sidebar
    offers the persona picker instead of the model and system prompt it needs.
    The picker no longer offers it and the API refuses it, so nothing re-creates
    the state; this repairs the rooms made before that.

    A room that also holds real responders keeps its type: there the direct-chat
    member is an inert extra the operator can remove in Members, and retyping
    would strand the responders that room was built for. Idempotent — after it
    runs, no agents room matches."""
    from agents.config import DIRECT_CHAT_UUID
    db.session.execute(
        sa.text(
            "UPDATE chatroom SET room_type = 'direct' "
            "WHERE room_type = 'agents' AND uuid IN ("
            "  SELECT m.room_uuid FROM chatroom_member m"
            "  JOIN chat_user u ON u.uuid = m.user_uuid"
            "  WHERE u.user_type <> 'human'"
            "  GROUP BY m.room_uuid"
            "  HAVING COUNT(*) = 1"
            "     AND BOOL_AND(m.user_uuid = CAST(:direct AS uuid))"
            ")"
        ),
        {"direct": str(DIRECT_CHAT_UUID)},
    )
    db.session.commit()


def _backfill_code_driven_steps() -> None:
    """One-time: flag the code-driven step rows written before the column
    existed, so historical runs stop rendering a synthesized decision in place
    of the call's real response. The response-language classifier and the reply
    audit are code-driven by construction — every such row qualifies. The
    acceptance-criteria action is BOTH: the establish/refresh calls the loop
    issues, and the revision the model can request. Only the former is matched,
    by the "(code-driven)" suffix the loop writes into `reason` — a marker only
    the code path produces (the model's own reason is free-form prose).
    Idempotent: the UPDATE only touches rows still at FALSE."""
    db.session.execute(sa.text(
        "UPDATE assistant_step SET code_driven = TRUE WHERE NOT code_driven AND ("
        "  action IN ('response_language_classifier', 'reply_audit')"
        "  OR (action = 'acceptance_criteria' AND reason LIKE '%(code-driven)')"
        ")"))
    db.session.commit()


def _backfill_memory_trust_numeric() -> None:
    """One-time: seed the Tier 1 numeric trust columns from `confidence`.
    Idempotent — each UPDATE is guarded by an IS NULL filter."""
    db.session.execute(sa.text(
        "UPDATE memory_claim SET epistemic_confidence = confidence "
        "WHERE epistemic_confidence IS NULL"))
    db.session.execute(sa.text(
        "UPDATE memory_claim SET retrieval_strength = confidence "
        "WHERE retrieval_strength IS NULL"))
    db.session.execute(sa.text(
        "UPDATE memory_claim SET support_count = 1 WHERE support_count IS NULL"))
    db.session.commit()


def _backfill_memory_trust_keys() -> None:
    """One-time: stamp subj_pred_key/value_key/key_version on legacy claims via
    the Python deterministic keyer. Idempotent — only rows with NULL key_version."""
    rows = db.session.execute(sa.text(
        "SELECT uuid, subject, predicate, object, text FROM memory_claim "
        "WHERE key_version IS NULL")).fetchall()
    for r in rows:
        sp, val = belief_keys(r.subject, r.predicate, r.object, r.text)
        db.session.execute(sa.text(
            "UPDATE memory_claim SET subj_pred_key=:sp, value_key=:v, key_version=:kv "
            "WHERE uuid=:u"),
            {"sp": sp, "v": val, "kv": KEY_VERSION, "u": str(r.uuid)})
    db.session.commit()


def _migrate_journal_id_to_uuid() -> None:
    """Convert `journal.id` from an integer autoincrement to a uuid, remapping
    every loose `journal_id` reference (there are no FK constraints). Idempotent:
    runs only while `journal.id` is still an integer; a no-op once it's a uuid,
    and a no-op on a fresh DB (create_all already builds the uuid column).

    Existing history is preserved: each journal row gets a stable uuid and the
    referencing columns are remapped to it by join before the int id is dropped.
    """
    jid_type = db.session.execute(
        sa.text("SELECT data_type FROM information_schema.columns "
                "WHERE table_name='journal' AND column_name='id'")
    ).scalar()
    if jid_type not in ("integer", "bigint"):
        return  # already uuid (or no journal table yet)
    logger.info("migrating journal.id from %s to uuid (preserving history)", jid_type)

    # 1. Mint a uuid for every existing journal row.
    db.session.execute(sa.text("ALTER TABLE journal ADD COLUMN IF NOT EXISTS uuid_id uuid"))
    db.session.execute(sa.text(
        "UPDATE journal SET uuid_id = gen_random_uuid() WHERE uuid_id IS NULL"))

    # 2. Remap each loose referencing column to the new uuid, by join.
    for table, col in (
        ("cron_run", "journal_id"),
        ("retrieval_event", "journal_id"),
        ("assistant_run", "journal_id"),
    ):
        if not _column_exists(table, col):
            continue
        db.session.execute(sa.text(
            f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col}__u uuid"))
        db.session.execute(sa.text(
            f"UPDATE {table} t SET {col}__u = j.uuid_id FROM journal j "
            f"WHERE j.id = t.{col} AND t.{col} IS NOT NULL"))
        db.session.execute(sa.text(f"ALTER TABLE {table} DROP COLUMN {col}"))
        db.session.execute(sa.text(f"ALTER TABLE {table} RENAME COLUMN {col}__u TO {col}"))

    # 3. Swap the journal primary key over to the uuid column.
    db.session.execute(sa.text("ALTER TABLE journal DROP CONSTRAINT IF EXISTS journal_pkey"))
    db.session.execute(sa.text("ALTER TABLE journal DROP COLUMN id"))
    db.session.execute(sa.text("ALTER TABLE journal RENAME COLUMN uuid_id TO id"))
    db.session.execute(sa.text("ALTER TABLE journal ALTER COLUMN id SET DEFAULT gen_random_uuid()"))
    db.session.execute(sa.text("ALTER TABLE journal ALTER COLUMN id SET NOT NULL"))
    db.session.execute(sa.text("ALTER TABLE journal ADD PRIMARY KEY (id)"))

    # 4. Recreate the dropped-with-the-column indexes.
    db.session.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS journal_by_agent ON journal (agent_uuid, id)"))
    db.session.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_assistant_run_journal_id "
        "ON assistant_run (journal_id)"))
    db.session.commit()


def _constraint_def(name: str) -> str | None:
    row = db.session.execute(
        sa.text("SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname=:n"),
        {"n": name},
    ).first()
    return row[0] if row else None


def _ensure_membership_check(table: str, name: str, column: str,
                             values: tuple[str, ...]) -> None:
    """(Re)create `name` as `column IN values` unless the live constraint
    already names every value. Steady state is a catalog read, no lock."""
    current = _constraint_def(name)
    if current is not None and all(f"'{v}'" in current for v in values):
        return
    listed = ",".join(f"'{v}'" for v in values)
    db.session.execute(sa.text(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}"))
    db.session.execute(sa.text(
        f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({column} IN ({listed}))"))


def _ensure_diary_schema() -> None:
    """The diary pieces create_all cannot express: the deferred composite FK
    that lets a file's current pointer name only a generation of that same
    file. Guarded, so a migrated database starts without taking a lock."""
    # Which rooms read the diary is each room's Diary switch, not a list on the
    # source. A table that still lists rooms (`room_uuids`, or the single
    # `room_uuid` before it) hands them to the switch — on for the source's
    # agent (the assistant when it names none), unless that room switched the
    # diary off — and the column goes.
    for column, rooms in (("room_uuids", "unnest(s.room_uuids)"),
                          ("room_uuid", "s.room_uuid")):
        if not _column_exists("diary_source", column):
            continue
        from agents.config import ASSISTANT_UUID

        db.session.execute(sa.text(f"""
            UPDATE chatroom_member m
               SET enabled_tool_families = array_append(m.enabled_tool_families, 'diary')
              FROM (SELECT DISTINCT {rooms} AS room_uuid,
                           COALESCE(s.agent_uuid, :assistant) AS agent_uuid
                      FROM diary_source s) g
             WHERE m.room_uuid = g.room_uuid AND m.user_uuid = g.agent_uuid
               AND NOT 'diary' = ANY(m.enabled_tool_families)
               AND NOT 'diary' = ANY(m.disabled_tool_families)"""),
            {"assistant": ASSISTANT_UUID})
        db.session.execute(sa.text(f"ALTER TABLE diary_source DROP COLUMN {column}"))
        db.session.commit()
    # pg_trgm backs close-spelling search (diary.fuzzy) and the optional
    # literal accelerator. Installed only where the server offers it; without
    # it diary search simply has no typo tolerance.
    if db.session.execute(sa.text(
            "SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")).first() is None:
        available = db.session.execute(sa.text(
            "SELECT 1 FROM pg_available_extensions WHERE name = 'pg_trgm'")).first()
        if available is not None:
            try:
                db.session.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
                db.session.commit()
            except Exception:   # noqa: BLE001 — no privilege: degrade, don't fail startup
                db.session.rollback()
    if db.session.execute(sa.text(
            "SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")).first() is not None:
        db.session.execute(sa.text(
            "CREATE INDEX IF NOT EXISTS ix_diary_word_trgm ON diary_word "
            "USING gin (word gin_trgm_ops)"))
        db.session.commit()
    # search_vector's expression blanks typographic quotes. A column created
    # before that is rebuilt once (a generated column cannot be altered).
    gen = db.session.execute(sa.text(
        "SELECT generation_expression FROM information_schema.columns "
        "WHERE table_name = 'diary_passage' AND column_name = 'search_vector'")).scalar()
    if gen is not None and "translate" not in gen:
        db.session.execute(sa.text("DROP INDEX IF EXISTS ix_diary_passage_search"))
        db.session.execute(sa.text("ALTER TABLE diary_passage DROP COLUMN search_vector"))
        db.session.execute(sa.text(
            "ALTER TABLE diary_passage ADD COLUMN search_vector tsvector "
            f"GENERATED ALWAYS AS ({DIARY_SEARCH_VECTOR_SQL}) STORED"))
        db.session.execute(sa.text(
            "CREATE INDEX ix_diary_passage_search ON diary_passage USING gin (search_vector)"))
        db.session.commit()
    if _constraint_def("fk_diary_file_current_generation") is None:
        db.session.execute(sa.text(
            "ALTER TABLE diary_file ADD CONSTRAINT fk_diary_file_current_generation "
            "FOREIGN KEY (current_generation_uuid, uuid) "
            "REFERENCES diary_generation (uuid, file_uuid) "
            "DEFERRABLE INITIALLY DEFERRED"))
        db.session.commit()
    _ensure_membership_check("diary_generation", "ck_diary_generation_dialect", "dialect",
                             DIARY_DIALECTS)
    _ensure_membership_check("diary_entry", "ck_diary_entry_basis", "date_basis",
                             DIARY_DATE_BASES)
    db.session.commit()


def init_db(app: Flask) -> None:
    with app.app_context():
        # pgvector must exist before create_all() builds the memory_embedding
        # table's vector column. Idempotent; the operator's DB already uses it
        # for the Q&A store.
        db.session.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
        db.session.commit()
        # The assistant_* tables switched from an integer assistant_run.id PK to a
        # uuid PK (children reference run_uuid). create_all() never ALTERs an
        # existing table, so a DB built under the old schema must drop the four
        # tables first and let create_all rebuild them — assistant run *history*
        # is disposable (it's a trace, regenerated on the next run). Guarded on
        # the old `id` column so it runs exactly once.
        if _column_exists("assistant_run", "id"):
            db.session.execute(sa.text(
                "DROP TABLE IF EXISTS assistant_write_intent, assistant_control, "
                "assistant_step, assistant_run CASCADE"))
            db.session.commit()
        db.create_all()
        _migrate_journal_id_to_uuid()
        # Idempotent column additions for tables that pre-date the column.
        # create_all() never ALTERs existing tables; this catches DBs that
        # were created before size_bytes was introduced. All additions go
        # through _add_column_if_missing so a fully-migrated DB starts up
        # without taking a single exclusive lock (see its docstring).
        _add_column_if_missing("model_config", "size_bytes",
                               "size_bytes BIGINT")
        # llm_call gained saved_ms after its first cut: the prefill time each
        # call banked, so rollups sum a stored figure instead of re-deriving
        # it from a baseline that moves.
        _add_column_if_missing("llm_call", "saved_ms", "saved_ms INTEGER")
        _migrate_room_chunk_parts()
        # llm_call gained origin: the file:line that made the call, so an
        # odd-looking row can be traced back to code.
        _add_column_if_missing("llm_call", "origin", "origin TEXT")
        # llm_call gained the prompt and response text behind each row, so
        # /activity can show what a call actually sent — the question every
        # cache reading on that page raises. Both NULL on rows recorded before
        # this, and on rows whose text has aged past PROMPT_RETENTION_DAYS.
        _add_column_if_missing("llm_call", "messages", "messages JSONB")
        _add_column_if_missing("llm_call", "response_text", "response_text TEXT")
        # llm_call gained the traceback of a failed call, so /activity can
        # show what went wrong rather than only that something did. NULL on
        # every successful row and on failures recorded before this column.
        _add_column_if_missing("llm_call", "error_text", "error_text TEXT")
        # llm_call gained the assistant run and step it belongs to, so
        # /assistant can reach a call's prefill/decode split and cache reuse.
        _add_column_if_missing("llm_call", "run_uuid", "run_uuid UUID")
        # The step, so a call joins the event it belongs to by record rather
        # than by nearest start time — which two attempts of one retried step
        # sit inside the tolerance of. NULL on every row recorded before this,
        # which keeps reading back through the time match.
        _add_column_if_missing("llm_call", "step_uuid", "step_uuid UUID")
        # The model config and the group the call resolved before it, so a
        # trace row can be followed back to the binding that chose the model.
        _add_column_if_missing("llm_call", "model_group_uuid",
                               "model_group_uuid UUID")
        _add_column_if_missing("model_config", "provider",
                               "provider TEXT NOT NULL DEFAULT "
                               f"'{PREFERRED_PROVIDER_ID}'")
        # Existing databases retain a column's old default after the column
        # exists. Change only the default for future rows; never rewrite saved
        # provider identities. Guard the ALTER so steady-state startup remains
        # lock-free.
        provider_default = _column_default("model_config", "provider") or ""
        if f"'{PREFERRED_PROVIDER_ID}'" not in provider_default:
            db.session.execute(sa.text(
                "ALTER TABLE model_config ALTER COLUMN provider SET DEFAULT "
                f"'{PREFERRED_PROVIDER_ID}'"
            ))
        _add_column_if_missing("model_config", "display_name",
                               "display_name TEXT NOT NULL DEFAULT ''")
        if _constraint_def("model_config_model_name_key") is not None:
            db.session.execute(
                sa.text(
                    "ALTER TABLE model_config "
                    "DROP CONSTRAINT model_config_model_name_key"
                )
            )
        db.session.execute(
            sa.text(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "model_config_provider_model_name_key "
                "ON model_config (provider, model_name)"
            )
        )
        # The bridge token variable became a platform constant (Adapter.token_env);
        # the per-connector column is gone. Idempotent.
        db.session.execute(sa.text("ALTER TABLE bridge_connector DROP COLUMN IF EXISTS token_env"))
        db.session.commit()
        _add_column_if_missing("journal", "stop_requested_at",
                               "stop_requested_at TIMESTAMPTZ")
        _add_column_if_missing("chatroom", "room_type",
                               "room_type TEXT NOT NULL DEFAULT 'agents'")
        _add_column_if_missing("chatroom", "system_prompt",
                               "system_prompt TEXT NOT NULL DEFAULT ''")
        _add_column_if_missing("chatroom", "model_uuid",
                               "model_uuid UUID")
        _add_column_if_missing("chatroom", "prompt_uuid",
                               "prompt_uuid UUID")
        _add_column_if_missing("chatroom", "request_timeout",
                               "request_timeout INTEGER")
        _add_column_if_missing("chatroom", "history_window",
                               "history_window INTEGER")
        _add_column_if_missing("chatroom_member", "persona_uuid", "persona_uuid UUID")
        _add_column_if_missing("chatroom_member", "persona_revision_uuid",
                               "persona_revision_uuid UUID")
        _add_column_if_missing("chat_message", "content_type",
                               "content_type TEXT NOT NULL DEFAULT 'markdown'")
        _add_column_if_missing("chat_message", "kind",
                               "kind TEXT NOT NULL DEFAULT 'message'")
        _add_column_if_missing("chat_message", "streaming",
                               "streaming BOOLEAN NOT NULL DEFAULT FALSE")
        # model_group capability constraints migrated from two booleans
        # (requires_*) to two tri-state text columns (*_constraint). The
        # add/backfill/drop of the OLD bool columns is guarded so it runs ONLY
        # while they still exist — otherwise every startup would re-add them
        # (ADD ... IF NOT EXISTS re-creates a dropped column) and re-drop them,
        # leaking column slots toward Postgres's hard 1600-column-per-table cap.
        _add_column_if_missing(
            "model_group", "function_calling_constraint",
            "function_calling_constraint TEXT NOT NULL DEFAULT 'dont_care'")
        _add_column_if_missing(
            "model_group", "structured_output_constraint",
            "structured_output_constraint TEXT NOT NULL DEFAULT 'dont_care'")
        _add_column_if_missing(
            "model_group", "reasoning_constraint",
            "reasoning_constraint TEXT NOT NULL DEFAULT 'dont_care'")
        _add_column_if_missing(
            "model_group", "systemone_constraint",
            "systemone_constraint TEXT NOT NULL DEFAULT 'dont_care'")
        _add_column_if_missing(
            "model_config", "systemone", "systemone BOOLEAN NOT NULL DEFAULT false")
        has_old_caps = _column_exists("model_group", "requires_function_calling")
        if has_old_caps:
            # One-time backfill: a previously-required capability becomes
            # "must_have". A False bool can't distinguish "don't care" from "must
            # not have", so it maps to the safe default "dont_care".
            db.session.execute(sa.text(
                "ALTER TABLE model_group ADD COLUMN IF NOT EXISTS "
                "requires_structured_output BOOLEAN NOT NULL DEFAULT FALSE"
            ))
            db.session.execute(sa.text(
                "UPDATE model_group SET function_calling_constraint='must_have' "
                "WHERE requires_function_calling=TRUE"
            ))
            db.session.execute(sa.text(
                "UPDATE model_group SET structured_output_constraint='must_have' "
                "WHERE requires_structured_output=TRUE"
            ))
            db.session.execute(sa.text(
                "ALTER TABLE model_group DROP COLUMN IF EXISTS requires_function_calling"
            ))
            db.session.execute(sa.text(
                "ALTER TABLE model_group DROP COLUMN IF EXISTS requires_structured_output"
            ))
        _add_column_if_missing("decision_call", "llm_call_uuid",
                               "llm_call_uuid UUID")
        _add_column_if_missing("assistant_step", "reasoning",
                               "reasoning TEXT")
        _add_column_if_missing("eval_run", "is_baseline",
                               "is_baseline BOOLEAN NOT NULL DEFAULT FALSE")
        _add_column_if_missing("cron_folder", "description",
                               "description TEXT NOT NULL DEFAULT ''")
        _add_column_if_missing("cron_job", "timezone",
                               "timezone TEXT NOT NULL DEFAULT 'localtime'")
        # Widen the action_type check to admit the actions added after the
        # table's first cut (create_all() never ALTERs an existing constraint,
        # so older DBs still carry a narrower CHECK). Re-created only while the
        # current definition lacks one of CRON_ACTION_TYPES — the drop+add pair
        # takes an exclusive lock, so the steady state skips it.
        _ensure_membership_check("cron_job", "cron_job_action_type_check", "action_type",
                                 CRON_ACTION_TYPES)
        # cron_run outcome tracking (status/finished_at/error) added after the
        # table's first cut. Pre-existing rows get 'pending' and are swept to
        # 'error' ("no completion recorded") by cron_tick — honest for rows
        # that predate outcome tracking.
        _add_column_if_missing("cron_run", "status",
                               "status TEXT NOT NULL DEFAULT 'pending'")
        _add_column_if_missing("cron_run", "finished_at",
                               "finished_at TIMESTAMPTZ")
        _add_column_if_missing("cron_run", "error",
                               "error TEXT NOT NULL DEFAULT ''")
        _add_column_if_missing("cron_job", "max_retries",
                               "max_retries INTEGER NOT NULL DEFAULT 0")
        # kanban_task claim/lease columns (milestone 2) added after the table's
        # first cut: claimed_by is the current worker, holding a lease until
        # claim_expires_at.
        _add_column_if_missing("kanban_task", "claimed_by", "claimed_by UUID")
        _add_column_if_missing("kanban_task", "claimed_at",
                               "claimed_at TIMESTAMPTZ")
        _add_column_if_missing("kanban_task", "claim_expires_at",
                               "claim_expires_at TIMESTAMPTZ")
        # kanban board folders (the left-panel tree, added after the board
        # table's first cut). New table kanban_board_folder is created by
        # create_all() above; the placement column is back-filled here.
        _add_column_if_missing("kanban_board", "folder_uuid", "folder_uuid UUID")
        # Chat-folder columns (added after chatroom's first cut). New table
        # chatroom_folder is created by create_all() above.
        _add_column_if_missing("chatroom", "folder_uuid", "folder_uuid UUID")
        _add_column_if_missing("chatroom", "position",
                               "position INTEGER NOT NULL DEFAULT 0")
        _backfill_chatroom_positions()
        _retype_direct_chat_only_rooms()
        # The write-intent → producing-step identity pointer (the sole step
        # reference). Additive nullable column on DBs that predate it; fresh DBs
        # get the FK via create_all.
        _add_column_if_missing("assistant_write_intent", "step_uuid", "step_uuid UUID")
        # The former (run_id, step_index) soft pointer is superseded by step_uuid.
        # Drop it where it still exists (guarded so a fully-migrated DB starts up
        # without an ACCESS EXCLUSIVE lock — same rationale as _add_column_if_missing).
        if _column_exists("assistant_write_intent", "step_index"):
            db.session.execute(
                sa.text("ALTER TABLE assistant_write_intent DROP COLUMN IF EXISTS step_index"))
        # The assistant_run_summarizer agent's post-completion digest (additive nullable).
        _add_column_if_missing("assistant_run", "summary", "summary JSONB")
        # Per-step LLM token counts + call duration (additive nullable).
        _add_column_if_missing("assistant_step", "input_tokens", "input_tokens INTEGER")
        _add_column_if_missing("assistant_step", "output_tokens", "output_tokens INTEGER")
        _add_column_if_missing("assistant_step", "duration_ms", "duration_ms INTEGER")
        # Per-step "model request" prompts — the exact system/user text sent to
        # the model that step (additive nullable; legacy rows stay NULL).
        _add_column_if_missing("assistant_step", "system_prompt", "system_prompt TEXT")
        _add_column_if_missing("assistant_step", "user_prompt", "user_prompt TEXT")
        # The turns after user_prompt when a prompt layout split the request
        # into messages of its own (additive nullable).
        _add_column_if_missing(
            "assistant_step", "followup_turns", "followup_turns JSONB")
        # Raw/partial provider response for successful and interrupted decides.
        _add_column_if_missing("assistant_step", "model_response", "model_response TEXT")
        # The responses this step's call rejected before the one it kept — the
        # retries that would otherwise be an unexplained gap in the trace.
        _add_column_if_missing(
            "assistant_step", "rejected_attempts", "rejected_attempts JSONB")
        # Whether the loop issued this call itself instead of the model choosing
        # it (criteria, language classifier, reply audit); existing rows are
        # classified by _backfill_code_driven_steps below.
        _add_column_if_missing(
            "assistant_step", "code_driven",
            "code_driven BOOLEAN NOT NULL DEFAULT FALSE")
        # Per-step operator-facing debug log (profile, switch states, …).
        _add_column_if_missing("assistant_step", "log", "log JSONB")
        # The full AssistantObservation ({ok, text, data}) the action returned.
        _add_column_if_missing("assistant_step", "observation", "observation JSONB")
        # When the decide LLM request was sent — the "model request" time.
        _add_column_if_missing("assistant_step", "requested_at", "requested_at TIMESTAMPTZ")
        # When the step settled (observation recorded) — the "function result" time.
        _add_column_if_missing("assistant_step", "settled_at", "settled_at TIMESTAMPTZ")
        # Structured attachment on a chat message (write-proposal card data).
        _add_column_if_missing("chat_message", "meta", "meta jsonb NOT NULL DEFAULT '{}'::jsonb")
        # Assistant provenance for jobs created by the assistant (reminders).
        _add_column_if_missing("cron_job", "origin_run_uuid", "origin_run_uuid uuid")
        _add_column_if_missing("cron_job", "origin_step_uuid", "origin_step_uuid uuid")
        # Memory trust hardening: new columns on memory_claim + tombstone index.
        _add_column_if_missing("memory_claim", "conflicts_with_uuid",  "conflicts_with_uuid UUID")
        _add_column_if_missing("memory_claim", "epistemic_confidence", "epistemic_confidence DOUBLE PRECISION")
        _add_column_if_missing("memory_claim", "retrieval_strength",   "retrieval_strength DOUBLE PRECISION")
        _add_column_if_missing("memory_claim", "support_count",        "support_count INTEGER")
        _add_column_if_missing("memory_claim", "subj_pred_key",        "subj_pred_key TEXT")
        _add_column_if_missing("memory_claim", "value_key",            "value_key TEXT")
        _add_column_if_missing("memory_claim", "key_version",          "key_version INTEGER")
        # benchmark_result gained the warmup time of the run behind each cell,
        # so a restored row can show it next to the model like a live one does.
        _add_column_if_missing("benchmark_result", "warmup_elapsed",
                               "warmup_elapsed DOUBLE PRECISION")
        # The trials per case a vision run was started with, so a run still
        # going (or stopped) reads against its planned size.
        _add_column_if_missing("benchmark_vision_trial", "trials_per_case",
                               "trials_per_case INTEGER")
        # The room Settings panel's per-room tool switches.
        _add_column_if_missing("chatroom_member", "disabled_tool_families",
                               "disabled_tool_families TEXT[] NOT NULL DEFAULT '{}'")
        _add_column_if_missing("chatroom_member", "enabled_tool_families",
                               "enabled_tool_families TEXT[] NOT NULL DEFAULT '{}'")
        # The room Settings panel's Answer mode.
        _add_column_if_missing("chatroom_member", "answer_mode",
                               "answer_mode TEXT NOT NULL DEFAULT 'loop'")
        db.session.execute(sa.text(
            "CREATE UNIQUE INDEX IF NOT EXISTS memory_rejected_value_key_uniq "
            "ON memory_rejected_value (scope, "
            "COALESCE(room_uuid,  '00000000-0000-0000-0000-000000000000'::uuid), "
            "COALESCE(agent_uuid, '00000000-0000-0000-0000-000000000000'::uuid), "
            "subj_pred_key, value_key)"))
        db.session.execute(sa.text(
            "CREATE INDEX IF NOT EXISTS memory_claim_conflict_key "
            "ON memory_claim (scope, room_uuid, agent_uuid, subj_pred_key) "
            "WHERE status = 'active'"))
        db.session.commit()
        _backfill_memory_trust_numeric()
        _backfill_memory_trust_keys()
        _backfill_code_driven_steps()
        _status_def = _constraint_def("cron_run_status_check")
        if _status_def is None or "error" not in _status_def:
            db.session.execute(
                sa.text("ALTER TABLE cron_run DROP CONSTRAINT IF EXISTS cron_run_status_check")
            )
            db.session.execute(
                sa.text(
                    "ALTER TABLE cron_run ADD CONSTRAINT cron_run_status_check "
                    "CHECK (status IN ('pending','ok','error'))"
                )
            )
        # Skills retrieval telemetry reuses retrieval_event; widen the
        # target_type/stage CHECKs to admit skill 'considered'/'injected' rows.
        # Diary telemetry adds 'diary_citation'. The check recognizes the
        # complete set, so an older constraint missing any member is replaced.
        _ensure_membership_check(
            "retrieval_event", "ck_retrieval_event_target_type", "target_type",
            ("qa_entry", "memory_claim", "skill", "diary_citation"))
        _ensure_membership_check(
            "eval_case", "eval_case_case_type_check", "case_type",
            ("chat_reply", "memory_retrieval", "query_answer", "tool_output",
             "diary_recall"))
        _rt_stage = _constraint_def("ck_retrieval_event_stage")
        if _rt_stage is None or "injected" not in _rt_stage:
            db.session.execute(
                sa.text("ALTER TABLE retrieval_event DROP CONSTRAINT IF EXISTS ck_retrieval_event_stage")
            )
            db.session.execute(
                sa.text(
                    "ALTER TABLE retrieval_event ADD CONSTRAINT ck_retrieval_event_stage "
                    "CHECK (stage IN ('retrieved','accepted','rejected','used',"
                    "'downvoted','considered','injected'))"
                )
            )
        # Phase 6 adds the transient 'stopping' assistant_run status.
        # 'skipped' — a code-driven call the loop could not make at all (no
        # model group bound). It is neither observed (nothing came back) nor
        # failed (nothing broke), and the difference matters: a reply in the
        # wrong language because the classifier never ran is a different bug
        # from one whose classifier errored.
        _phase_def = _constraint_def("assistant_step_phase_check")
        if _phase_def is not None and "skipped" not in _phase_def:
            db.session.execute(sa.text(
                "ALTER TABLE assistant_step DROP CONSTRAINT IF EXISTS "
                "assistant_step_phase_check"))
            db.session.execute(sa.text(
                "ALTER TABLE assistant_step ADD CONSTRAINT "
                "assistant_step_phase_check CHECK (phase IN "
                "('planned','running','observed','failed','final','control',"
                "'skipped'))"))
        _ar_status = _constraint_def("assistant_run_status_check")
        if _ar_status is not None and "stopping" not in _ar_status:
            db.session.execute(
                sa.text("ALTER TABLE assistant_run DROP CONSTRAINT IF EXISTS assistant_run_status_check")
            )
            db.session.execute(
                sa.text(
                    "ALTER TABLE assistant_run ADD CONSTRAINT assistant_run_status_check "
                    "CHECK (status IN ('running','stopping','finished','stopped','failed','killed'))"
                )
            )
        db.session.commit()
        _ensure_diary_schema()
        _migrate_ollama_native_args()
        _migrate_cron_message_targets()
        _migrate_profile_preferred_name()
        # Seed an (unassigned) model binding for each code-defined agent.
        from agents.config import agent_config

        ensure_agent_model_bindings([entry["uuid"] for entry in agent_config.values()])
        seed_chat_defaults()
        seed_cron_defaults()
        reconcile_app_settings()

