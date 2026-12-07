import json
import logging
import os
import re
from datetime import UTC, datetime
from datetime import date as date_type, time as time_type
from collections.abc import Callable
from typing import Any, Literal
from uuid import UUID, uuid4

import sqlalchemy as sa
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, LargeBinary, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from pgvector.sqlalchemy import Vector

from providers import PREFERRED_PROVIDER_ID

logger = logging.getLogger(__name__)

db = SQLAlchemy()

State = Literal["processing", "completed", "failed", "stopped"]
VALID_STATES: tuple[State, ...] = ("processing", "completed", "failed", "stopped")

# The operator's real database. Tests never use this — conftest.py forces the
# session onto rainbox_claude so a test can't touch production data. Override
# either with the DATABASE_URL env var.
DEFAULT_DATABASE_URL: str = "postgresql+psycopg://localhost/rainbox_production"

# Postgres LISTEN/NOTIFY channel the chat SSE stream subscribes to. A new
# chat message NOTIFYs this channel so connected browsers get pushed an event
# (no polling). Payload is a small JSON blob: {"room_uuid", "message_id", ...}.
CHAT_NOTIFY_CHANNEL: str = "chat_events"
# Postgres NOTIFY payloads are capped at ~8000 bytes. For streaming updates we
# inline the row's current text when it fits under this budget; past it, the
# notify omits the text and flags the browser to refetch that one row by id.
CHAT_NOTIFY_MAX_TEXT: int = 7000


class Inbox(db.Model):
    """Pending work for an agent: the input side of the queue.

    An inbox row is ephemeral — `take_item` (db.queue) pops the oldest row for
    an agent, deletes it, and opens a `Journal` row in 'processing'. So the
    `Inbox`/`Journal` pair tells the lifecycle at the operator level: Inbox is
    work *waiting to start*, Journal is *what happened to it* once taken.

    NAMING — no `Queue` prefix, on purpose. The package (`db.queue`) and its
    helpers (`enqueue`, `take_item`) already mark the subsystem; a `Queue*`
    prefix would only stutter ("an inbox is already a queue"). The bare,
    lifecycle-oriented pair `Inbox`/`Journal` reads better than a taxonomy
    prefix would, so these two skip the `Cron*`/`Kanban*`/`Memory*` convention
    that groups larger multi-table subsystems.
    """

    __tablename__ = "inbox"
    id: Mapped[int] = mapped_column(primary_key=True)
    agent_uuid: Mapped[UUID] = mapped_column()
    enqueued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    payload: Mapped[str] = mapped_column(Text)
    __table_args__ = (Index("inbox_by_agent", "agent_uuid", "id"),)


class ModelConfig(db.Model):
    __tablename__ = "model_config"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    provider: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default=PREFERRED_PROVIDER_ID,
        server_default=PREFERRED_PROVIDER_ID,
    )
    model_name: Mapped[str] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(Text, default="")
    arguments: Mapped[dict] = mapped_column(JSONB, default=dict)
    available: Mapped[bool] = mapped_column(default=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    # Whether the provider reports this as a SystemOne (decision) model: one
    # that scores typed questions over /v1/systemone and generates no text.
    # Observed at every sync, like `size_bytes`, and not part of `arguments`.
    systemone: Mapped[bool] = mapped_column(default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (
        UniqueConstraint(
            "provider", "model_name",
            name="model_config_provider_model_name_key",
        ),
    )

    @property
    def effective_display_name(self) -> str:
        """The user-set display_name if any, otherwise the model_name. Mirrors
        ModelConfigOverride.effective_display_name so config rows can carry a
        friendly label without losing the raw model id as the fallback."""
        return self.display_name or self.model_name


class ModelConfigOverride(db.Model):
    __tablename__ = "model_config_override"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    display_name: Mapped[str] = mapped_column(Text, default="")
    model_config_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("model_config.uuid", ondelete="RESTRICT"), index=True
    )
    overrides: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    model_config_ref: Mapped["ModelConfig"] = relationship(
        "ModelConfig",
        foreign_keys=[model_config_uuid],
        primaryjoin="ModelConfigOverride.model_config_uuid == ModelConfig.uuid",
        lazy="joined",
    )

    def _resolved_args(self) -> dict[str, Any]:
        """Base ModelConfig.arguments shallow-merged with self.overrides
        (override wins). Used by the label properties so the synthesized
        summary reflects the EFFECTIVE configuration, not just whichever
        keys this override happens to set explicitly."""
        base = (self.model_config_ref.arguments
                if self.model_config_ref is not None else {})
        return {**(base or {}), **(self.overrides or {})}

    @property
    def effective_display_name(self) -> str:
        """display_name if the user set one; otherwise a short summary derived
        from the resolved arguments (base ∪ override, e.g. "t0.5 c32k struct
        tool reasoning"). Used everywhere we render an override label, so
        unnamed overrides stay informative."""
        if self.display_name:
            return self.display_name
        return synthesize_override_label(self._resolved_args())

    @property
    def synthesized_label(self) -> str:
        """The auto-derived summary from the resolved arguments, always —
        regardless of whether display_name is set. Use this for placeholder
        hints (e.g. the rename input) so the user sees what the auto label
        would be even when they've set a custom display_name."""
        return synthesize_override_label(self._resolved_args())


def synthesize_override_label(arguments: dict[str, Any]) -> str:
    """Build a compact summary from a resolved ModelConfig.arguments-shaped
    dict (typically base ∪ override):
      - temperature → "t<value>"   (e.g. "t0.5")
      - context_window → "c<N>k"   ("c32k" for round multiples of 1024,
                                    "c3.8k" for non-round, "c512" for < 1024)
      - should_use_structured_outputs=True → "struct"
      - is_function_calling_model=True → "tool"
      - reasoning on → "reasoning", where "on" means either the OpenAI-compat
        additional_kwargs.extra_body.reasoning.effort ≠ "none" (LM Studio/Jan)
        or Ollama's native top-level `thinking` flag is truthy
    Empty dict → empty string (the caller decides on a placeholder)."""
    parts: list[str] = []
    temp = arguments.get("temperature")
    if temp is not None:
        parts.append(f"t{temp:g}")
    cw = arguments.get("context_window")
    if isinstance(cw, int):
        if cw >= 1024 and cw % 1024 == 0:
            parts.append(f"c{cw // 1024}k")
        elif cw >= 1024:
            parts.append(f"c{cw / 1024:.1f}k")
        else:
            parts.append(f"c{cw}")
    if arguments.get("should_use_structured_outputs"):
        parts.append("struct")
    if arguments.get("is_function_calling_model"):
        parts.append("tool")
    if args_reasoning_on(arguments):
        parts.append("reasoning")
    return " ".join(parts)


def args_reasoning_on(arguments: dict[str, Any]) -> bool:
    """Whether a resolved ModelConfig.arguments-shaped dict has reasoning on:
    either the OpenAI-compat additional_kwargs.extra_body.reasoning.effort is
    set and ≠ "none" (LM Studio/Jan), or Ollama's top-level `thinking` flag is
    truthy."""
    effort = (
        ((arguments.get("additional_kwargs") or {}).get("extra_body") or {})
        .get("reasoning", {})
        .get("effort")
    )
    return bool((effort and effort != "none") or arguments.get("thinking"))


class Journal(db.Model):
    """One unit of agent work (state + payload + result), the internal audit log
    of the queue.

    A journal row is the durable counterpart to an `Inbox` row: created when
    `take_item` pops the inbox entry, then mutated through its lifecycle —
    'processing' → 'completed'/'failed'/'stopped' — with the original payload,
    the result, timestamps, and routing status all preserved as the work's
    history. (For richer agents the result only *points* at a fuller per-step
    record, e.g. the `assistant_run`/`assistant_step` trace; the journal row is
    the queue-level record beneath those, not a peer of them.)

    NAMING — "journal" here means "durable record of work after it leaves the
    inbox," not a diary. The append-only connotation is a mild mismatch (the row
    mutates in place rather than being only appended to), but the local meaning
    is settled and load-bearing: `journal_id` is threaded across the codebase.
    It is deliberately NOT named `AgentRun`: that would read as a peer of the
    higher-level domain runs (`AssistantRun`, `CronRun`,
    `EvalRun`) when it is actually the lower-level substrate underneath them —
    and not every such run maps 1:1 to a journal row.

    IDENTITY — `journal.id` is a UUID (the `journal_id` threaded everywhere is a
    UUID), so the id is globally unique and self-describing: a single `journal_id`
    grep'd from a log file or backup points at exactly this row without first
    knowing which table it came from, and it travels across process/payload
    boundaries unambiguously (no int collisions with other tables' PKs).

    Consequence: a random uuid is NOT monotonic, so "oldest first" ordering must
    use a timestamp (`started_at` / `enqueued_at`), never `id`. The queue helpers
    in `db.queue` order by `started_at`.
    """

    __tablename__ = "journal"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    inbox_id: Mapped[int | None] = mapped_column()
    agent_uuid: Mapped[UUID] = mapped_column()
    enqueued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(Text)
    payload: Mapped[str] = mapped_column(Text)
    result: Mapped[str | None] = mapped_column(Text)
    routed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The operator asked the worker owning this row to stop (the Stop button
    # on a direct room). The worker polls it while its model call runs and
    # journals the item `stopped`; see agents/turn_stop.py.
    stop_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint(
            "state IN ('processing','completed','failed','stopped')",
            name="journal_state_check",
        ),
        Index("journal_by_agent", "agent_uuid", "id"),
        Index("journal_unrouted", "state", "routed_at"),
    )


class CronFolder(db.Model):
    __tablename__ = "cron_folder"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")  # notes about the child nodes
    parent_uuid: Mapped[UUID | None] = mapped_column(default=None)  # null = root; plain col, no FK
    enabled: Mapped[bool] = mapped_column(default=True)
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (Index("cron_folder_children", "parent_uuid", "position"),)


class CronJob(db.Model):
    __tablename__ = "cron_job"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(default=True)
    folder_uuid: Mapped[UUID | None] = mapped_column(default=None)  # null = unfiled; plain col, no FK
    cron_expr: Mapped[str] = mapped_column(Text, default="")
    timezone: Mapped[str] = mapped_column(Text, default="localtime")  # 'localtime' | 'UTC'
    action_type: Mapped[str] = mapped_column(Text, default="message")
    target: Mapped[str] = mapped_column(Text, default="")
    message: Mapped[str] = mapped_column(Text, default="")
    command: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    # Auto-retry on failure: refire (trigger='retry') up to this many times
    # after an error outcome, then wait for the next scheduled slot. 0 = off.
    max_retries: Mapped[int] = mapped_column(default=0)
    # Provenance: the assistant run+step that created this job (e.g. a reminder via
    # set_reminder). Null for manually-created jobs. Surfaced read-only on /cron.
    origin_run_uuid: Mapped[UUID | None] = mapped_column(default=None)
    origin_step_uuid: Mapped[UUID | None] = mapped_column(default=None)
    # firing-phase columns (unused until the scheduler lands)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_fired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (
        CheckConstraint("action_type IN ('message','command','backup','memory_sync','diary_sync','script')", name="cron_job_action_type_check"),
        Index("cron_job_in_folder", "folder_uuid", "position"),
    )


class CronRun(db.Model):
    """One row per firing — the "logs". The outcome lands on the same row:
    in-process actions (message/backup) set status synchronously in
    fire_cron_job; async command fires stay 'pending' until the workspace-shell
    agent writes back via cron_record_run_outcome (cron_tick sweeps runs whose
    completion never arrived, e.g. a killed agent, to 'error')."""
    __tablename__ = "cron_run"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    cron_uuid: Mapped[UUID] = mapped_column()  # plain col, no FK
    trigger: Mapped[str] = mapped_column(Text, default="scheduled")
    debug: Mapped[bool] = mapped_column(default=False)
    fired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    status: Mapped[str] = mapped_column(Text, default="pending")
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    error: Mapped[str] = mapped_column(Text, default="")
    journal_id: Mapped[UUID | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    __table_args__ = (
        CheckConstraint("status IN ('pending','ok','error')", name="cron_run_status_check"),
        Index("cron_run_by_job", "cron_uuid", "id"),
    )


class KanbanBoard(db.Model):
    """A kanban board: the database-backed coordination surface agents and
    humans share (notes/kanban-design.md — chosen over markdown todo
    lists precisely because reliable mutation needs uuid-addressed rows, not
    document editing). Columns/tasks reference boards by plain uuid columns
    (no FKs, app-side validation — the cron-tables pattern)."""

    __tablename__ = "kanban_board"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    folder_uuid: Mapped[UUID | None] = mapped_column(default=None)  # null = unfiled/root; plain col, no FK
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    # No index on folder_uuid: the column is ALTER-added to the pre-existing
    # kanban_board table, and create_all() never indexes an existing table, so
    # an __table_args__ index would exist only on fresh DBs (dev/prod drift).
    # Boards are few; the scan is cheap. Mirrors the index-less Chatroom.folder_uuid.


class KanbanBoardFolder(db.Model):
    """An organizational folder in the /kanban left-panel tree (folders →
    boards). Purely organizational: boards reference a folder by a plain
    `folder_uuid` column and folders nest via `parent_uuid` — both plain uuid
    columns with no FK (the cron/chat folder pattern; app-side validation in
    validate_kanban_tree catches dangling/cyclic refs)."""

    __tablename__ = "kanban_board_folder"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    parent_uuid: Mapped[UUID | None] = mapped_column(default=None)  # null = root; plain col, no FK
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (Index("kanban_board_folder_children", "parent_uuid", "position"),)


class KanbanColumn(db.Model):
    __tablename__ = "kanban_column"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    board_uuid: Mapped[UUID] = mapped_column()  # plain col, no FK
    name: Mapped[str] = mapped_column(Text, default="")
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (Index("kanban_column_by_board", "board_uuid", "position"),)


class KanbanTask(db.Model):
    """A task on a board. `agent_uuid` is the agent RESPONSIBLE for the action
    (the assignee; agent_config uuid — stable across role renames; NULL =
    unassigned). The claim/lease trio is the CURRENT WORKER: `claimed_by`
    holds the lease until `claim_expires_at`; an expired lease makes the task
    claimable again, so a crashed agent can't own a task forever. Assignment
    is set by humans (bulk save); the lease only by the claim operations."""

    __tablename__ = "kanban_task"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    board_uuid: Mapped[UUID] = mapped_column()   # plain col, no FK
    column_uuid: Mapped[UUID] = mapped_column()  # plain col, no FK
    title: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    agent_uuid: Mapped[UUID | None] = mapped_column(default=None)
    claimed_by: Mapped[UUID | None] = mapped_column(default=None)
    claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    claim_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (Index("kanban_task_by_column", "column_uuid", "position"),)


class KanbanTaskEvent(db.Model):
    """Append-only audit trail per task: who did what, when (claimed, moved,
    done, failed, note, …). Agent operations and the bulk UI save both append
    here, so an LLM (or the operator) can reconstruct a task's history."""

    __tablename__ = "kanban_task_event"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_uuid: Mapped[UUID] = mapped_column()  # plain col, no FK
    kind: Mapped[str] = mapped_column(Text, default="note")
    # Who acted: an agent uuid, "human", or another short label.
    actor: Mapped[str] = mapped_column(Text, default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    __table_args__ = (Index("kanban_event_by_task", "task_uuid", "id"),)


# Dedicated chat surface for cron events (firings, errors). Both uuids are fixed
# so the room/sender are stable across restarts. The sender is a plain agent-type
# chat_user that is NOT in agent_config, so the supervisor never processes it —
# it only exists as the author of event lines. See seed_chat_defaults /
# post_cron_event.
# Random-looking (not near-zero) so their short forms are distinguishable in
# uuid columns across the UI.
CRON_ROOM_UUID = UUID("404210fa-9c95-4f62-960e-db57faa37203")
CRON_SYSTEM_UUID = UUID("b91c42e4-8689-4b1c-afab-2d10bcede332")
CRON_SYSTEM_NAME = "cron"


# The three states a per-capability membership constraint can take. "dont_care"
# imposes no constraint; "must_have"/"must_not_have" admit only members that
# resolve to the capability being True/False respectively.
CAPABILITY_CONSTRAINTS: tuple[str, ...] = ("dont_care", "must_have", "must_not_have")


class ModelGroup(db.Model):
    __tablename__ = "model_group"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text)
    # Per-capability membership constraints, each a tri-state (see
    # CAPABILITY_CONSTRAINTS): "dont_care" imposes no constraint, "must_have"
    # admits only members that resolve to the capability=True, "must_not_have"
    # admits only members that resolve to the capability=False.
    function_calling_constraint: Mapped[str] = mapped_column(
        Text, default="dont_care"
    )
    structured_output_constraint: Mapped[str] = mapped_column(
        Text, default="dont_care"
    )
    reasoning_constraint: Mapped[str] = mapped_column(Text, default="dont_care")
    # SystemOne (decision) models answer a different API from generative
    # ones, so a group is one kind or the other: "must_have" admits only
    # SystemOne models and is the only kind a decision slot can be bound to.
    systemone_constraint: Mapped[str] = mapped_column(Text, default="dont_care")

    # Back-compat shims: callers that only ask "is this group guaranteed to
    # support capability X?" (agents binding to a group, the agent↔group
    # compatibility check) keep reading these booleans. Only "must_have" counts
    # as guaranteed; "must_not_have" and "dont_care" both read as not-required.
    @property
    def requires_function_calling(self) -> bool:
        return self.function_calling_constraint == "must_have"

    @property
    def requires_structured_output(self) -> bool:
        return self.structured_output_constraint == "must_have"

    @property
    def requires_systemone(self) -> bool:
        return self.systemone_constraint == "must_have"

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class ModelGroupMember(db.Model):
    """One entry in a ModelGroup's ordered list. member_uuid references either
    a ModelConfig.uuid or a ModelConfigOverride.uuid (resolved override-first,
    same as the /model?id= lookup). No hard FK on member_uuid because it's a
    polymorphic reference across two tables."""

    __tablename__ = "model_group_member"
    id: Mapped[int] = mapped_column(primary_key=True)
    group_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("model_group.uuid", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column()
    member_uuid: Mapped[UUID] = mapped_column()
    __table_args__ = (Index("model_group_member_order", "group_uuid", "position"),)


class AgentModelBinding(db.Model):
    """Binds a code-defined agent (from agent_config.py) to a ModelGroup.

    Agents and their topology stay in code; this table only records which model
    group each agent runs. A group is a prioritized fallback list (try the first
    model, fall back to the next on failure) — e.g. a fast/low-quality group vs a
    slow/high-quality one. model_group_uuid is nullable until a group is
    assigned; ON DELETE SET NULL unassigns the agent if its group is deleted."""

    __tablename__ = "agent_model_binding"
    id: Mapped[int] = mapped_column(primary_key=True)
    agent_uuid: Mapped[UUID] = mapped_column(unique=True)
    model_group_uuid: Mapped[UUID | None] = mapped_column(
        ForeignKey("model_group.uuid", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class ChatUser(db.Model):
    """A participant in the group chat. Exactly two kinds exist: a single
    `human` operator (this demo has no sign-up/auth — there is always one
    human), and one `agent` per code-defined agent in agent_config.py (the
    agent rows reuse those agents' uuids/names so "agent uuid" is consistent
    across the app)."""

    __tablename__ = "chat_user"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text)
    user_type: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    __table_args__ = (
        CheckConstraint("user_type IN ('human','agent')", name="chat_user_type_check"),
    )


class Chatroom(db.Model):
    __tablename__ = "chatroom"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text)
    created_by: Mapped[UUID] = mapped_column()  # chat_user.uuid (the human)
    # "assistant" — the operator and the assistant, members fixed; the
    # assistant member is born with the chat.default_persona binding.
    # "agents" — the group chat where responder agents reply to human posts
    # (labelled "Group chat" in the UI).
    # "direct" — a one-to-one operator<->model chat: the model sees the room
    # history (all of it, or the newest history_window messages) as
    # system/user/assistant messages, replies with one plain-text completion,
    # and the room's own settings (below) pick the model + prompt.
    room_type: Mapped[str] = mapped_column(Text, default="agents")
    # Direct-room settings (ignored for "agents" rooms). Empty system_prompt =
    # send no system message. model_uuid names a ModelConfig OR
    # ModelConfigOverride (resolved via resolved_model_kwargs); plain uuid
    # column, no FK (house style). Null = no model chosen, room can't reply.
    system_prompt: Mapped[str] = mapped_column(Text, default="")
    model_uuid: Mapped[UUID | None] = mapped_column(default=None)
    # Optional link to a stored system prompt version (prompt.uuid, managed on
    # the /prompt page). When set it overrides system_prompt: each turn reads
    # that version's content fresh (deleted version = no system message).
    # Null = the room's free-text system_prompt applies. Plain col, no FK.
    prompt_uuid: Mapped[UUID | None] = mapped_column(default=None)
    # Per-room reply timeout in seconds. Null = use the model config's
    # request_timeout/timeout (or the built-in 60s fallback). Raise it for
    # long conversations where prompt processing alone can exceed the default.
    request_timeout: Mapped[int | None] = mapped_column(default=None)
    # How much history the model sees, in kind="message" rows (the operator's
    # and the model's alike), counted from the newest. Null = the whole room.
    history_window: Mapped[int | None] = mapped_column(default=None)
    # Left-panel folder placement (mirrors cron's folder tree). null = top level;
    # plain col, no FK (house style — app-side validation). `position` orders
    # rooms within their folder (or among top-level rooms).
    folder_uuid: Mapped[UUID | None] = mapped_column(default=None)
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class ChatroomFolder(db.Model):
    """A left-panel folder grouping chatrooms (and other folders). Mirrors
    CronFolder minus the scheduling-only fields (description/enabled): chat
    folders are purely organizational. parent_uuid is a plain uuid column (no
    FK, app-side validation — the cron/kanban house style); null = root.
    position orders folders within their parent."""

    __tablename__ = "chatroom_folder"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text, default="")
    parent_uuid: Mapped[UUID | None] = mapped_column(default=None)  # null = root; plain col, no FK
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (Index("chatroom_folder_children", "parent_uuid", "position"),)


class ChatroomMember(db.Model):
    """Explicit room membership. A room is "between" its members: the human
    plus whichever agents were chosen at creation."""

    __tablename__ = "chatroom_member"
    id: Mapped[int] = mapped_column(primary_key=True)
    room_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("chatroom.uuid", ondelete="CASCADE"), index=True
    )
    user_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("chat_user.uuid", ondelete="CASCADE")
    )
    # Which persona this participant speaks with in this room (persona.uuid,
    # the /persona page); null = none, and its turns carry no persona block.
    # On the membership row, not the room: a room can hold more than one
    # assistant, and each speaks with its own voice. Plain col, no FK — a
    # deleted persona resolves to no block, not stale text.
    persona_uuid: Mapped[UUID | None] = mapped_column(default=None)
    # Null = follow the persona's newest revision (the default). Set = pinned
    # to that exact revision, so editing the persona no longer reaches this
    # member until the pin is released.
    persona_revision_uuid: Mapped[UUID | None] = mapped_column(default=None)
    # Tool families (the assistant capability `family`, e.g. "kanban") this
    # participant may not use in this room — the room Settings panel's
    # switches. Empty = every family the global setting allows, except the
    # opt-in ones (db.chat.OPT_IN_TOOL_FAMILIES, the diary), which are off
    # until listed in `enabled_tool_families`. Both only narrow: a
    # capability turned off in `assistant.disabled_capabilities` stays off
    # whatever these say. On the membership row for the reason the persona
    # is: each assistant in a room has its own.
    disabled_tool_families: Mapped[list[str]] = mapped_column(
        ARRAY(Text), default=list, server_default="{}")
    enabled_tool_families: Mapped[list[str]] = mapped_column(
        ARRAY(Text), default=list, server_default="{}")
    # How this participant answers a request in this room (db.chat.ANSWER_MODES):
    # "loop" the step-by-step loop, "plan" the plan mode, "both" the loop and
    # then the plan mode on the same request, shown as an A/B pair. The room
    # Settings panel's Answer mode. On the membership row for the reason the
    # tool switches are.
    answer_mode: Mapped[str] = mapped_column(
        Text, default="loop", server_default="loop")
    __table_args__ = (
        Index("chatroom_member_unique", "room_uuid", "user_uuid", unique=True),
    )


class ChatMessage(db.Model):
    """A message in a room. `id` (autoincrement) doubles as the ordering /
    incremental-fetch cursor: clients ask for messages `after` their last id.
    sender_uuid references chat_user.uuid (kept FK-less, matching the
    Inbox/Journal agent_uuid style)."""

    __tablename__ = "chat_message"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    room_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("chatroom.uuid", ondelete="CASCADE"), index=True
    )
    sender_uuid: Mapped[UUID] = mapped_column()
    text: Mapped[str] = mapped_column(Text)
    # How `text` should be interpreted: "markdown" or "json". Agent messages
    # carry their declared reply_format; human messages are auto-classified.
    content_type: Mapped[str] = mapped_column(Text, default="markdown")
    # What role this message plays in the room (orthogonal to content_type):
    #   "message"      — a real, user-facing chat message (default)
    #   "thinking"     — an agent's thought process / intermediate reasoning
    #   "debug-router" — {subject, action} triage output; written by a chat
    #                    triage agent that no longer exists, kept because the
    #                    rows it wrote are still in rooms
    #   "wake"         — a wake-up: what started an assistant turn that no
    #                    message of the user's started (chat/wake.py)
    # The UI can fold away non-"message" rows so they don't clutter the chat.
    kind: Mapped[str] = mapped_column(Text, default="message")
    # Structured attachment for interactive messages (default {}). A confirm-tier
    # write proposal stores {write_intent, capability, step_link} so chat can render
    # confirm/reject controls; list_room_messages splices in the intent's live state.
    meta: Mapped[dict] = mapped_column(JSONB, default=dict)
    # True while a row is being streamed token-by-token (its `text` grows in
    # place via update_chat_message). Flipped to False on the final flush. The UI
    # shows a live cursor and withholds feedback buttons while True.
    streaming: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    __table_args__ = (Index("chat_message_by_room", "room_uuid", "id"),)


class WorkspaceShellState(db.Model):
    """Per-room persisted state for the workspace_shell agent: the working
    directory (and an env column, kept at the fixed baseline), so `cd` survives
    between messages (and restarts) even though the agent process is spawned
    fresh per message."""

    __tablename__ = "workspace_shell_state"
    room_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("chatroom.uuid", ondelete="CASCADE"), primary_key=True
    )
    cwd: Mapped[str] = mapped_column(Text)
    env: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class MemoryClaim(db.Model):
    """A first-class memory entry: what the system believes, optionally
    structured as (subject, predicate, object), with explicit scope,
    kind, lifecycle status, and sensitivity. Evidence rows
    (memory_evidence) carry provenance — see add_memory_evidence."""

    __tablename__ = "memory_claim"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    agent_uuid: Mapped[UUID | None] = mapped_column()
    scope: Mapped[str] = mapped_column(Text)
    room_uuid: Mapped[UUID | None] = mapped_column()
    kind: Mapped[str] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(Text)
    predicate: Mapped[str | None] = mapped_column(Text)
    object: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column()
    status: Mapped[str] = mapped_column(Text)
    sensitivity: Mapped[str] = mapped_column(Text)
    supersedes_uuid: Mapped[UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    conflicts_with_uuid: Mapped[UUID | None] = mapped_column()
    epistemic_confidence: Mapped[float | None] = mapped_column()
    retrieval_strength: Mapped[float | None] = mapped_column()
    support_count: Mapped[int | None] = mapped_column()
    subj_pred_key: Mapped[str | None] = mapped_column(Text)
    value_key: Mapped[str | None] = mapped_column(Text)
    key_version: Mapped[int | None] = mapped_column()
    __table_args__ = (
        CheckConstraint(
            "scope IN ('global','agent','room','project')",
            name="memory_claim_scope_check",
        ),
        CheckConstraint(
            "kind IN ('fact','preference','project_decision','procedure','episode_summary')",
            name="memory_claim_kind_check",
        ),
        CheckConstraint(
            "status IN ('candidate','active','superseded','rejected','expired')",
            name="memory_claim_status_check",
        ),
        CheckConstraint(
            "sensitivity IN ('public','private','secret')",
            name="memory_claim_sensitivity_check",
        ),
        CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="memory_claim_confidence_range",
        ),
        Index("memory_claim_by_scope", "scope", "status"),
    )


class MemoryEvidence(db.Model):
    """Provenance row for a MemoryClaim. Multiple evidence rows can attach
    to the same claim (e.g. an inferred claim that later gains a
    confirmed_by_user row). FK CASCADEs on claim deletion."""

    __tablename__ = "memory_evidence"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    memory_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("memory_claim.uuid", ondelete="CASCADE"), index=True
    )
    provenance: Mapped[str] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(Text)
    source_id: Mapped[str | None] = mapped_column(Text)
    excerpt: Mapped[str | None] = mapped_column(Text)
    created_by_uuid: Mapped[UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    __table_args__ = (
        CheckConstraint(
            "provenance IN ('observed_from_source','inferred_by_model',"
            "'confirmed_by_user','imported_from_transcript')",
            name="memory_evidence_provenance_check",
        ),
        CheckConstraint(
            "source_type IN ('chat_message','journal','file','api',"
            "'manual','transcript')",
            name="memory_evidence_source_type_check",
        ),
    )


class MemoryRejectedValue(db.Model):
    """A tombstone: a (scope, room_uuid, agent_uuid, subject/predicate, value)
    that was rejected or superseded and must not silently return. The
    room_uuid/agent_uuid are part of the uniqueness key (via COALESCE in the
    unique index), so a room/agent tombstone is scoped to that room/agent and
    only a global tombstone (null room/agent) applies across all rooms. Snapshots
    the rejected claim's text and evidence metadata so a later suppression is
    explainable even if the original claim/evidence rows change."""

    __tablename__ = "memory_rejected_value"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    scope: Mapped[str] = mapped_column(Text)
    agent_uuid: Mapped[UUID | None] = mapped_column()
    room_uuid: Mapped[UUID | None] = mapped_column()
    subj_pred_key: Mapped[str] = mapped_column(Text)
    value_key: Mapped[str] = mapped_column(Text)
    claim_text: Mapped[str] = mapped_column(Text)
    evidence_summary: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    created_from_uuid: Mapped[UUID | None] = mapped_column()
    created_by_uuid: Mapped[UUID | None] = mapped_column()
    hit_count: Mapped[int] = mapped_column(default=0)
    last_hit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC))
    __table_args__ = (
        CheckConstraint("scope IN ('global','agent','room','project')",
                        name="memory_rejected_value_scope_check"),
    )


class AnswerPreference(db.Model):
    """The operator's choice between the two answers of one Both-mode turn:
    the loop's reply and the plan mode's alternative. Append-only; the
    newest row for a pair is its current choice. `choice` names the arm
    ("loop", "plan"), or "tie" / "both_bad", so a row reads the same however
    the pair was shown; `shown_first` records which arm was Response A."""

    __tablename__ = "answer_preference"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    room_uuid: Mapped[UUID] = mapped_column(index=True)
    loop_message_uuid: Mapped[UUID] = mapped_column(index=True)
    plan_message_uuid: Mapped[UUID] = mapped_column()
    loop_run_uuid: Mapped[UUID | None] = mapped_column()
    plan_run_uuid: Mapped[UUID | None] = mapped_column()
    shown_first: Mapped[str] = mapped_column(Text)
    choice: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    __table_args__ = (
        CheckConstraint("choice IN ('loop','plan','tie','both_bad')",
                        name="answer_preference_choice_check"),
        CheckConstraint("shown_first IN ('loop','plan')",
                        name="answer_preference_shown_first_check"),
    )


class FeedbackEvent(db.Model):
    """Captured user feedback on a user-facing agent reply.

    Snapshot-style metadata: enough context (rated message text, prior
    human message, latest debug-memory/debug-query payload) to
    reconstruct an eval case later without depending on chat_message
    rows surviving."""

    __tablename__ = "feedback_event"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    room_uuid: Mapped[UUID] = mapped_column(index=True)
    message_uuid: Mapped[UUID] = mapped_column(index=True)
    agent_uuid: Mapped[UUID] = mapped_column()
    rating: Mapped[str] = mapped_column(Text)
    comment: Mapped[str | None] = mapped_column(Text)
    created_by_uuid: Mapped[UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    # `metadata` is reserved on DeclarativeBase; map a Python alias.
    metadata_: Mapped[dict] = mapped_column("metadata", JSONB, default=dict)
    __table_args__ = (
        CheckConstraint(
            "rating IN ('upvote','downvote')",
            name="feedback_event_rating_check",
        ),
    )


class RetrievalEvent(db.Model):
    """Event-row record of one retrieval-pipeline decision affecting one
    candidate (qa entry or memory claim). Event-row source of truth per
    notes/relevance-telemetry.md — counters and rollups are derived, never
    primary."""

    __tablename__ = "retrieval_event"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    target_type: Mapped[str] = mapped_column(Text)
    target_id: Mapped[str] = mapped_column(Text)
    stage: Mapped[str] = mapped_column(Text)
    query: Mapped[str | None] = mapped_column(Text)
    room_uuid: Mapped[UUID | None] = mapped_column()
    agent_uuid: Mapped[UUID | None] = mapped_column()
    journal_id: Mapped[UUID | None] = mapped_column()
    source: Mapped[str | None] = mapped_column(Text)
    retrieval_rank: Mapped[int | None] = mapped_column()
    retrieval_score: Mapped[float | None] = mapped_column()
    filter_label: Mapped[str | None] = mapped_column(Text)
    # `metadata` is reserved on DeclarativeBase; map a Python alias.
    metadata_: Mapped[dict] = mapped_column("metadata", JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    __table_args__ = (
        CheckConstraint(
            "target_type IN ('qa_entry','memory_claim','skill','diary_citation')",
            name="ck_retrieval_event_target_type",
        ),
        CheckConstraint(
            "stage IN ('retrieved','accepted','rejected','used','downvoted',"
            "'considered','injected')",
            name="ck_retrieval_event_stage",
        ),
        CheckConstraint(
            "filter_label IS NULL OR filter_label IN "
            "('relevant','irrelevant','unknown')",
            name="ck_retrieval_event_filter_label",
        ),
        Index(
            "ix_retrieval_event_target_stage",
            "target_type", "target_id", "stage",
        ),
        Index("ix_retrieval_event_created_at", "created_at"),
    )


class EvalCase(db.Model):
    """An eval case promoted from feedback (or hand-authored).

    `input` / `expected` / `rubric` are JSONB blobs editable in
    Flask-Admin. `source_feedback_uuid` carries provenance back to the
    FeedbackEvent if the case was promoted; null for hand-authored
    cases."""

    __tablename__ = "eval_case"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    source_feedback_uuid: Mapped[UUID | None] = mapped_column(index=True)
    name: Mapped[str] = mapped_column(Text)
    case_type: Mapped[str] = mapped_column(Text)
    split: Mapped[str] = mapped_column(Text)
    input: Mapped[dict] = mapped_column(JSONB, default=dict)
    expected: Mapped[dict] = mapped_column(JSONB, default=dict)
    rubric: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (
        CheckConstraint(
            "case_type IN ('chat_reply','memory_retrieval',"
            "'query_answer','tool_output','diary_recall')",
            name="eval_case_case_type_check",
        ),
        CheckConstraint(
            "split IN ('train','holdout','regression')",
            name="eval_case_split_check",
        ),
        CheckConstraint(
            "status IN ('candidate','active','archived')",
            name="eval_case_status_check",
        ),
    )


class EvalRun(db.Model):
    """One execution of a set of eval cases. `config` records the filter
    used (split, status, explicit case_uuids…) so the run is reproducible.
    `summary` is filled in by `finish_eval_run` once all results have
    been collected."""

    __tablename__ = "eval_run"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text)
    agent_role: Mapped[str] = mapped_column(Text)
    config: Mapped[dict] = mapped_column(JSONB, default=dict)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    summary: Mapped[dict] = mapped_column(JSONB, default=dict)
    is_baseline: Mapped[bool] = mapped_column(default=False, server_default=sa.false())


class EvalResult(db.Model):
    """One eval case's outcome inside a single eval run."""

    __tablename__ = "eval_result"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    eval_run_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("eval_run.uuid", ondelete="CASCADE"), index=True
    )
    eval_case_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("eval_case.uuid", ondelete="CASCADE"), index=True
    )
    score: Mapped[float] = mapped_column()
    passed: Mapped[bool] = mapped_column()
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    __table_args__ = (
        CheckConstraint(
            "score >= 0.0 AND score <= 1.0",
            name="eval_result_score_range",
        ),
    )


class AssistantRun(db.Model):
    """One execution of the AssistantAgent's bounded ReAct loop.

    The durable, queryable source of truth for an assistant turn (journal.result
    holds only a short summary; chat rows hold only thin inline pointers). One
    row per handle() call; its assistant_step children are the step trace.

    Identity is the `uuid` (the primary key) — the same token shown in the
    `/assistant` inspector and grep'd from logs. Children reference it via
    `run_uuid`. There is no integer surrogate id.
    """

    __tablename__ = "assistant_run"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    journal_id: Mapped[UUID | None] = mapped_column(index=True)
    room_uuid: Mapped[UUID] = mapped_column()
    agent_uuid: Mapped[UUID] = mapped_column()
    status: Mapped[str] = mapped_column(Text, default="running")
    step_limit: Mapped[int] = mapped_column(default=6)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    final_summary: Mapped[str | None] = mapped_column(Text)
    # Run/model diagnostics; empty by default (NOT the step trace).
    metadata_: Mapped[dict] = mapped_column("metadata", JSONB, default=dict)
    # A post-completion digest produced by the assistant_run_summarizer agent (off the
    # critical path): {trigger, obstacles[], outcome, summarized_at}. NULL until
    # summarized; never blocks the run.
    summary: Mapped[dict | None] = mapped_column(JSONB)
    __table_args__ = (
        CheckConstraint(
            "status IN ('running','stopping','finished','stopped','failed','killed')",
            name="assistant_run_status_check",
        ),
        Index("assistant_run_by_room", "room_uuid", "started_at"),
    )


class HousekeepingJob(db.Model):
    """One piece of work done after a turn: a run's summary today, and the
    detectors and digest jobs that join it later.

    The row is written when the job is created and is the record of what
    became of it. `state` says where it is now (`waiting`, `running`,
    `deferred`, `final`); `outcome` says how it ended, in words the
    Housekeeping page prints as they are. A job is identified by what it is
    for, so the same work is never queued twice: one row per
    `(job_type, run_uuid, subject, job_version)`.
    """

    __tablename__ = "housekeeping_job"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    job_type: Mapped[str] = mapped_column(Text)
    # 1: the next turn reads the result. 2: generative, read eventually.
    tier: Mapped[int] = mapped_column(default=2)
    run_uuid: Mapped[UUID | None] = mapped_column(index=True)
    room_uuid: Mapped[UUID | None] = mapped_column()
    # What the job is about when a run does not say it all (a chunk's range).
    subject: Mapped[str] = mapped_column(Text, default="")
    job_version: Mapped[int] = mapped_column(default=1)
    state: Mapped[str] = mapped_column(Text, default="waiting")
    outcome: Mapped[str | None] = mapped_column(Text)
    # Why a deferred job is waiting: `turn` after a new message killed it.
    deferred_reason: Mapped[str | None] = mapped_column(Text)
    # Failures already retried. A killed attempt is not a failure.
    retries: Mapped[int] = mapped_column(default=0)
    # Set when someone opens the run's page: the job moves to the front of
    # its tier, because that is the moment its result is being looked for.
    bumped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint(
            "state IN ('waiting','running','deferred','final')",
            name="housekeeping_job_state_check",
        ),
        UniqueConstraint("job_type", "run_uuid", "subject", "job_version",
                         name="housekeeping_job_key"),
        Index("housekeeping_job_by_state", "state", "tier", "created_at"),
    )


class HousekeepingAttempt(db.Model):
    """One try at a housekeeping job. A job killed twice by new messages and
    finished on the third try has three rows, each with the model time it
    used. `result` is NULL while the attempt runs."""

    __tablename__ = "housekeeping_attempt"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    job_uuid: Mapped[UUID] = mapped_column(index=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    model: Mapped[str | None] = mapped_column(Text)
    # 'done' | 'killed: turn' | 'failed' | 'skipped'
    result: Mapped[str | None] = mapped_column(Text)
    model_ms: Mapped[int | None] = mapped_column()
    # The stored call, which holds the prompt and the reply. Nothing is copied.
    llm_call_uuid: Mapped[UUID | None] = mapped_column()
    error: Mapped[str | None] = mapped_column(Text)
    # The reply so far, while the call streams. Bounded; the stored call has
    # the whole of it once the attempt ends.
    response_preview: Mapped[str | None] = mapped_column(Text)


class DecisionCall(db.Model):
    """One request to a decision model (`llm/systemone.py`): which questions
    were asked, of which model, and what it answered.

    The state the questions were asked of is not stored. It is the
    operator's messages, which have their own rows; `state_digest` and the
    run or job say which state it was.
    """
    __tablename__ = "decision_call"

    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    run_uuid: Mapped[UUID | None] = mapped_column(index=True)
    # The housekeeping job that asked, for a call made after the turn.
    job_uuid: Mapped[UUID | None] = mapped_column(index=True)
    slot: Mapped[str] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    model_digest: Mapped[str | None] = mapped_column(Text)
    server_version: Mapped[str | None] = mapped_column(Text)
    question_set_version: Mapped[int] = mapped_column()
    bands_version: Mapped[int] = mapped_column()
    # sha256 of the serialized state.
    state_digest: Mapped[str] = mapped_column(Text)
    # `[{name, kind, version, instructions, options}]`: the questions as
    # they were worded. Never the state's text.
    questions: Mapped[list] = mapped_column(JSONB, default=list)
    # `[{name, status, p, label, probabilities, reason, bands}]`: the raw
    # probability, the label it was given, and the bands that gave it.
    answers: Mapped[list] = mapped_column(JSONB, default=list)
    # `ok` when every question was answered, else `unknown` with a reason.
    status: Mapped[str] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    elapsed_ms: Mapped[int | None] = mapped_column()
    deadline_ms: Mapped[int | None] = mapped_column()
    # The request's row on /activity, which keeps what was sent and what
    # came back for as long as /activity keeps a prompt. None when no
    # request reached the model. Plain column, no FK.
    llm_call_uuid: Mapped[UUID | None] = mapped_column()


class RoomChunk(db.Model):
    """A stretch of one room's messages, summarized once by a local model.

    A room's counted messages are cut into chunks of `chunk_size`, in order
    from its first message. `seq` is the chunk's place in that series. A
    series belongs to one `(chunk_size, overlap, prompt_version)`, so a
    changed setting or a changed prompt starts a new series beside the old
    one and both can be read.

    The row is written when the summary is, and never rewritten.
    `content_hash` is over the chunk's messages as they were then, so a page
    can say when they have changed since.
    """

    __tablename__ = "room_chunk"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    room_uuid: Mapped[UUID] = mapped_column(index=True)
    chunk_size: Mapped[int] = mapped_column()
    # Counted messages of context the model read on each side of the chunk.
    overlap: Mapped[int] = mapped_column()
    seq: Mapped[int] = mapped_column()
    # The edges, as chat_message ids. Ids only grow, so the next chunk starts
    # after `last_message_id` even when that message has since been deleted.
    first_message_id: Mapped[int] = mapped_column(BigInteger)
    last_message_id: Mapped[int] = mapped_column(BigInteger)
    message_count: Mapped[int] = mapped_column()
    content_hash: Mapped[str] = mapped_column(Text)
    # What the model wrote about the whole chunk: a phrase and broader topics.
    summary: Mapped[str | None] = mapped_column(Text)
    topics: Mapped[list] = mapped_column(JSONB, default=list)
    # The chunk's parts, in order, with message numbers counted from the
    # room's first message: `{first_message, last_message, summary, topics,
    # requests}`, and from prompt 3 also `result`, `reactions` (what the human
    # did after each reply; read by the model before prompt 7, by rule since),
    # `calibration` and `signals` (what the records say about the part's
    # replies). From prompt 4 the calibration is decided by rule and carries
    # its `calibration_basis`. NULL for a chunk written before parts existed.
    parts: Mapped[list | None] = mapped_column(JSONB)
    # What the user stated in the chunk that is not a request: something
    # about themselves or their work, how a thing is built and why, a
    # decision. A sentence each, written by the model from prompt 20 and
    # kept only where its words are the user's own
    # (`room_chunks.settle_statements`). NULL for a chunk written before.
    statements: Mapped[list | None] = mapped_column(JSONB)
    # Where its reply strayed from the asked-for format.
    problems: Mapped[list] = mapped_column(JSONB, default=list)
    # The check of the summary by a second call: `{attempts, rewritten,
    # error}`. `attempts` is 2 when the check had the chunk written again;
    # `rewritten` then lists the parts of the first answer it found wrong,
    # each with its message numbers, `summary`, `result` and the check's
    # `reasoning`. `error` says when a check or a rewrite could not be made.
    # `repeat_check` is what the decision model was asked about the chunk's
    # follow-ups: `{model, asked, answered}`, or `{reason}` when none was;
    # `identical` counts the follow-ups that were the request word for word,
    # which are not put to the model.
    # Each stored part carries the check of itself as `audit`: `{request,
    # result, reasoning}`, and before prompt 7 also `reaction`. NULL for a chunk written before the
    # check existed.
    audit: Mapped[dict | None] = mapped_column(JSONB)
    model: Mapped[str | None] = mapped_column(Text)
    prompt_version: Mapped[int] = mapped_column(default=1)
    job_uuid: Mapped[UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    __table_args__ = (
        UniqueConstraint("room_uuid", "chunk_size", "overlap",
                         "prompt_version", "seq", name="room_chunk_series_key"),
    )


class RoomTopic(db.Model):
    """Something a room keeps coming back to: a kind of task, or a named
    thing. The parts of the room's chunks are its members
    (`RoomTopicMember`). A topic with one member is a one-off, kept because
    it is what the next part about the same thing joins.

    A topic belongs to its room and not to a series of chunks: a room
    summarized again under a new prompt has its new parts assigned to the
    topics there are. Design:
    docs/superpowers/specs/2026-11-18-room-topic-registry-design.md.
    """

    __tablename__ = "room_topic"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    room_uuid: Mapped[UUID] = mapped_column(index=True)
    # `task`: its members ask for the same kind of task. `thing`: they are
    # about the same named thing. A part has one topic on each axis.
    axis: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    explanation: Mapped[str] = mapped_column(Text, default="")
    # Set once the operator has written the name or the explanation. The
    # model never writes either again.
    operator_edited: Mapped[bool] = mapped_column(default=False)
    # How many members it had when the model last explained it. 0: never.
    explained_members: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (
        CheckConstraint("axis IN ('task','thing')", name="room_topic_axis_check"),
    )


class RoomTopicMember(db.Model):
    """One part of a chunk, as a member of one topic. The part is named by
    its chunk and its place in the chunk's `parts`."""

    __tablename__ = "room_topic_member"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    topic_uuid: Mapped[UUID] = mapped_column(index=True)
    room_uuid: Mapped[UUID] = mapped_column(index=True)
    axis: Mapped[str] = mapped_column(Text)
    chunk_uuid: Mapped[UUID] = mapped_column(index=True)
    part_index: Mapped[int] = mapped_column()
    # What the part wanted, as it was compared: the part's `summary`.
    phrase: Mapped[str] = mapped_column(Text)
    # The part's length in messages, for the topic's share of the room.
    messages: Mapped[int] = mapped_column(default=0)
    # The score it joined its topic on. NULL for the part that started it.
    p: Mapped[float | None] = mapped_column()
    # The phrase's vector, which ranks topics before any is scored. NULL
    # when the embedder did not answer.
    embedding: Mapped[list | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    __table_args__ = (
        UniqueConstraint("chunk_uuid", "part_index", "axis",
                         name="room_topic_member_part_key"),
    )


class RoomTopicSuggestion(db.Model):
    """Two topics of a room that look like one, for the operator to merge or
    to tell apart. Written by the housekeeping role; nothing is merged
    without the operator. `topic_uuid` is the older of the two."""

    __tablename__ = "room_topic_suggestion"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    room_uuid: Mapped[UUID] = mapped_column(index=True)
    topic_uuid: Mapped[UUID] = mapped_column()
    other_uuid: Mapped[UUID] = mapped_column()
    # The decision model's mean score for the two topics' sample requests.
    score: Mapped[float] = mapped_column()
    # Why the model that compared their requests called them one.
    reason: Mapped[str] = mapped_column(Text, default="")
    # `open`: shown to the operator. `dismissed`: the operator said they
    # are not the same. `apart`: the model that read both topics' requests
    # said so, and the pair was never shown. A pair is compared once.
    state: Mapped[str] = mapped_column(Text, default="open")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    __table_args__ = (
        UniqueConstraint("topic_uuid", "other_uuid", name="room_topic_suggestion_pair_key"),
    )


class AssistantStep(db.Model):
    """One logical step in an assistant run, as **a single mutable row**. A normal
    action step is inserted at `phase="running"` (so a crash mid-action leaves a
    durable row) and then UPDATEd in place to its terminal `phase`
    (`observed`/`failed`). Terminal-only steps — a `failed` validation, the
    `final` reply, and `control` (stop/redirect) events — are a single insert.

    `phase` is therefore the step's *current state*, not a per-transition log.
    Its uuid is stable for the step's whole life, so `assistant_write_intent`
    references the producing step by `step_uuid`. `(run_id, step_index)` is
    one-to-one per non-control step but is not DB-unique (legacy rows from the
    former append-only design predate the single-row invariant, which is now
    code-enforced via the open/settle helpers in db.assistant).

    `legacy` note: older runs may still have multiple rows per (run_id,
    step_index); readers order by id / created_at and tolerate them.
    """

    __tablename__ = "assistant_step"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    run_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("assistant_run.uuid", ondelete="CASCADE"), index=True
    )
    step_index: Mapped[int] = mapped_column()
    phase: Mapped[str] = mapped_column(Text)
    action: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    args: Mapped[dict] = mapped_column(JSONB, default=dict)
    # The model's native reasoning ("thinking") channel from this step's decide
    # call, captured via instrumentation while the structured output streamed.
    # NULL for a non-reasoning model, control steps, and legacy rows. Distinct
    # from `reason`, which is the schema's short operator-facing audit note.
    reasoning: Mapped[str | None] = mapped_column(Text)
    # Raw provider content from the decide call. Usually the structured JSON;
    # for a worker interrupted mid-stream, the latest durable partial response.
    # NULL on legacy/control rows and providers that expose no content stream.
    model_response: Mapped[str | None] = mapped_column(Text)
    # The responses this step's call had rejected — schema violations and
    # validator refusals — before the one in `model_response` was accepted, as
    # a list of {model_uuid, model_name, requested_at, ms, input_tokens,
    # output_tokens, response, error}, oldest first. NULL/empty for a call
    # that got it right first time, which is nearly all of them.
    #
    # Persisted rather than left in the run's `active_call` checkpoint, which
    # is cleared the moment this row lands: a retry is real wall-clock and
    # real tokens, and unrecorded it shows up on the trace as a gap between
    # two calls with nothing in it.
    rejected_attempts: Mapped[list | None] = mapped_column(JSONB)
    # True when the loop issued this call itself rather than the model choosing
    # it: the acceptance-criteria establish/refresh, the response-language
    # classifier, the reply audit. Such a row has no decide decision behind it —
    # its `action`/`reason` are labels the code wrote, and `model_response` holds
    # the call's own output. Readers must not present these rows as a model
    # decision. False for every step the model chose.
    code_driven: Mapped[bool] = mapped_column(default=False, server_default="false")
    # The exact prompt sent to the model for this step's decide call (the
    # "model request" half of the LLM interaction); NULL for control steps and
    # legacy rows that predate prompt capture.
    system_prompt: Mapped[str | None] = mapped_column(Text)
    user_prompt: Mapped[str | None] = mapped_column(Text)
    # The turns sent after user_prompt, as [{role, content}, ...], when the
    # call's prompt layout split the request into messages of its own
    # (chat/prompt_layout.py): user_prompt is then the context, and these are
    # the acknowledgement and the request. NULL on a single-message call.
    followup_turns: Mapped[list | None] = mapped_column(JSONB)
    # Operator-facing debug context for this step: a list of
    # {label, text, uuid?, href?} entries (active profile, block switch
    # states, …) rendered as the collapsed "log" block on /assistant.
    # Extensible — future per-step diagnostics append here. NULL on control
    # steps and rows that predate capture.
    log: Mapped[list | None] = mapped_column(JSONB)
    observation_preview: Mapped[str | None] = mapped_column(Text)
    # The full AssistantObservation the action returned, as {ok, text, data} —
    # the authoritative "function result" record, so `ok` need not be inferred
    # from `phase`. observation_preview stays the capped, model/trace-facing
    # text. NULL on legacy rows that predate capture.
    observation: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    model_group_uuid: Mapped[UUID | None] = mapped_column()
    model_uuid: Mapped[UUID | None] = mapped_column()
    # Token counts of this step's LLM (decide) call; NULL when not captured — a
    # `control` step, a crash before the call returned, or a provider that
    # reported no usage.
    input_tokens: Mapped[int | None] = mapped_column()
    output_tokens: Mapped[int | None] = mapped_column()
    # Wall-clock duration of this step's LLM (decide) call, in milliseconds.
    duration_ms: Mapped[int | None] = mapped_column()
    # When the decide LLM request was sent (the "model request" time); the
    # response arrived ~duration_ms later, at which point the row is created.
    # NULL on legacy rows that predate capture.
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the row was created — right after the model response returned, so it
    # doubles as the "model response" / "function call" invocation time.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    # When the step settled — i.e. the action returned and the observation was
    # recorded (the "function result" time). NULL until settled, and on
    # single-insert terminal rows (final/failed-validation/control) that never
    # settle.
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint(
            "phase IN ('planned','running','observed','failed','final',"
            "'control','skipped')",
            name="assistant_step_phase_check",
        ),
        Index("assistant_step_by_run", "run_uuid", "step_index", "id"),
        Index("assistant_step_by_action_phase", "action", "phase"),
        Index("assistant_step_by_created", "created_at"),
    )


class AssistantControl(db.Model):
    """An operator steering command for an in-flight assistant run. The loop
    polls pending controls at each step boundary: `stop` ends the run cleanly,
    `redirect` injects a new instruction before the next step. A new table (not a
    chat row) because controls are runtime state, not conversation.
    """

    __tablename__ = "assistant_control"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    run_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("assistant_run.uuid", ondelete="CASCADE"), index=True
    )
    command: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    state: Mapped[str] = mapped_column(Text, default="pending")
    requested_by_uuid: Mapped[UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        CheckConstraint(
            "command IN ('stop','redirect')", name="ck_assistant_control_command"
        ),
        CheckConstraint(
            "state IN ('pending','applied','ignored')",
            name="ck_assistant_control_state",
        ),
        Index("assistant_control_by_run_state", "run_uuid", "state", "id"),
    )


class AssistantWriteIntent(db.Model):
    """A confirm-tier write the assistant proposed but must not execute until the
    operator approves it. The payload is bound by `payload_hash` so a confirmed
    intent executes exactly what was previewed — the assistant cannot mutate it
    after confirmation. Log-and-undo writes do not use this table.

    State machine: proposed -> confirmed -> executing -> completed | failed, with
    rejected (operator declined) and undone (a completed write was reverted) as
    additional terminal states.
    """

    __tablename__ = "assistant_write_intent"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    run_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("assistant_run.uuid", ondelete="CASCADE"), index=True
    )
    # The step that produced this intent — the sole pointer (assistant_step is
    # one mutable row per step, so its uuid is stable). Nullable only because
    # legacy intents predate the FK; every intent the loop writes sets it.
    step_uuid: Mapped[UUID | None] = mapped_column(
        ForeignKey("assistant_step.uuid", ondelete="SET NULL"), index=True
    )
    capability_name: Mapped[str] = mapped_column(Text)
    payload_hash: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    preview_text: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text, default="proposed")
    room_uuid: Mapped[UUID] = mapped_column()
    agent_uuid: Mapped[UUID] = mapped_column()
    result: Mapped[dict] = mapped_column(JSONB, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_by_uuid: Mapped[UUID | None] = mapped_column()
    __table_args__ = (
        CheckConstraint(
            "state IN ('proposed','confirmed','executing','completed','failed',"
            "'rejected','undone')",
            name="ck_assistant_write_intent_state",
        ),
        Index("assistant_write_intent_by_run", "run_uuid", "id"),
    )


class SecondOpinionReview(db.Model):
    """One pre-execution review by the second-opinion gate, as a first-class
    row. The decide call that proposes a program already gets typed columns on
    `assistant_step`; this is the same kind of event — one structured LLM call
    with prompts, a reasoning channel and a parsed result — recorded at the
    same tier instead of as a blob inside `observation.data`.

    `verdict` is four-valued on purpose: the fail-open paths ('skipped' when no
    model group is bound, 'error' when the review call itself failed) both let
    the action run, but neither is an approval, and a run that went wrong
    because the gate never ran is a different bug from one the gate approved.

    See notes/proposals/2026-07-28-second-opinion-review-records.md.
    """

    __tablename__ = "second_opinion_review"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    run_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("assistant_run.uuid", ondelete="CASCADE"), index=True
    )
    # The gated step. Nullable because the review runs *before* dispatch, so a
    # worker that dies between the two leaves a review with no step row.
    step_uuid: Mapped[UUID | None] = mapped_column(
        ForeignKey("assistant_step.uuid", ondelete="SET NULL"), index=True
    )
    # Mirrors assistant_step.step_index. Retries reuse the same index, so
    # (run_uuid, step_index) ordered by id *is* the attempt chain — there is
    # deliberately no attempt counter or supersedes pointer to keep in sync.
    step_index: Mapped[int] = mapped_column()
    journal_id: Mapped[UUID | None] = mapped_column()
    room_uuid: Mapped[UUID | None] = mapped_column()
    agent_uuid: Mapped[UUID | None] = mapped_column()
    action: Mapped[str] = mapped_column(Text)
    verdict: Mapped[str] = mapped_column(Text)
    # Set only for their matching verdict; the fail-open reason is a column,
    # not the absence of an `approved` key.
    skip_reason: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    # [{category, text}] — the reviewer's findings. Present on approvals too:
    # "approved with problems" is the right-answer-wrong-reasons signal.
    problems: Mapped[list] = mapped_column(JSONB, default=list)
    # Distinct categories from `problems`, denormalized purely so the overview
    # can index/filter on them. Always derived, never supplied by a caller.
    categories: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    group_from: Mapped[str | None] = mapped_column(Text)
    model_uuid: Mapped[UUID | None] = mapped_column()
    system_prompt: Mapped[str | None] = mapped_column(Text)
    user_prompt: Mapped[str | None] = mapped_column(Text)
    reasoning: Mapped[str | None] = mapped_column(Text)
    response: Mapped[str | None] = mapped_column(Text)
    # The gate's own cost. Nowhere else in the schema records it, so without
    # these the review's tokens and model time are invisible.
    input_tokens: Mapped[int | None] = mapped_column()
    output_tokens: Mapped[int | None] = mapped_column()
    duration_ms: Mapped[int | None] = mapped_column()
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    __table_args__ = (
        CheckConstraint(
            "verdict IN ('approved','rejected','skipped','error')",
            name="ck_second_opinion_review_verdict",
        ),
        Index("second_opinion_review_by_run", "run_uuid", "step_index", "id"),
        Index("second_opinion_review_by_verdict", "verdict", "created_at"),
        Index("second_opinion_review_by_category", "categories",
              postgresql_using="gin"),
    )


class SecondOpinionAssessment(db.Model):
    """The operator's later judgment of one review — the ground truth the gate's
    rejection bar can be tuned against.

    Append-only, and a separate table rather than columns on the review: the
    review row records what a model said at a point in time and must not be
    edited after the fact (the same discipline notes/relevance-telemetry.md sets
    for retrieval_event). Changing your mind appends a row; the newest wins.

    - agree         the verdict was right
    - over_blocked  rejected something fine; cost a step for nothing
    - under_blocked approved something that should have been stopped — the
                    right-answer-wrong-reasons miss
    - unsure        recorded so an inspected-but-undecided review is
                    distinguishable from an unreviewed one
    """

    __tablename__ = "second_opinion_assessment"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    review_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("second_opinion_review.uuid", ondelete="CASCADE"), index=True
    )
    assessment: Mapped[str] = mapped_column(Text)
    # Why, in the operator's own words. The counts say where to look; this says
    # what they concluded when they looked.
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    __table_args__ = (
        CheckConstraint(
            "assessment IN ('agree','over_blocked','under_blocked','unsure')",
            name="ck_second_opinion_assessment_value",
        ),
        Index("second_opinion_assessment_by_review", "review_uuid", "id"),
    )


class MemoryEmbedding(db.Model):
    """A vector embedding of an active memory claim — the rainbox-owned half of
    hybrid retrieval (the Q&A table is owned by LlamaIndex's PGVectorStore).

    Kept separate from `memory_claim` so the claim stays readable in Flask-Admin,
    multiple embedding models/text-hashes can coexist during rebuilds, and a
    failed embedding never corrupts the source row. A claim with no row here
    falls back to lexical-only retrieval — never an error.
    """

    __tablename__ = "memory_embedding"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    memory_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("memory_claim.uuid", ondelete="CASCADE"), index=True
    )
    model_name: Mapped[str] = mapped_column(Text)
    embed_dim: Mapped[int] = mapped_column()
    text_hash: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(768))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (
        UniqueConstraint(
            "memory_uuid", "model_name", "text_hash", name="uq_memory_embedding"
        ),
    )


class _ExternalTableBase(DeclarativeBase):
    """Declarative base for tables managed by *other* tools (e.g. LlamaIndex's
    PGVectorStore). Kept separate from `db.Model` so `db.create_all()` ignores
    these — the owning tool creates and migrates them."""


class SeedMemoryKb(_ExternalTableBase):
    """Maps the `data_seed_memory` table that LlamaIndex's PGVectorStore
    creates for curated seed-memory Q&A retrieval. Read-only via Flask-Admin;
    the `embedding` pgvector column is intentionally not declared because
    Flask-Admin can't render vectors and SQLAlchemy SELECTs only the columns
    listed here."""

    __tablename__ = "data_seed_memory"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    metadata_: Mapped[dict] = mapped_column(sa.JSON)
    node_id: Mapped[str] = mapped_column(Text)


class AppSetting(db.Model):
    """Operator-set configuration, addressed by `key` (e.g. "backup.repo").

    `value` is always stored as text (NULL = unset). `value_type`, `secret`, and
    `description` are a *seeded cache* of the code-side registry in db.settings
    (reconciled on startup) — never an independent source of truth. No `uuid`:
    rows are addressed by `key` and never FK-referenced or deep-linked. See
    notes/proposals/2026-06-07-user-configuration-in-postgres.md."""

    __tablename__ = "app_setting"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(Text, unique=True, index=True)
    value: Mapped[str | None] = mapped_column(Text, default=None)
    value_type: Mapped[str] = mapped_column(Text, default="string")  # string|bool|int|json
    description: Mapped[str] = mapped_column(Text, default="")
    secret: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class BridgeConnector(db.Model):
    """One chat-bridge bot identity on one platform (Discord, Telegram, …).
    The credential never lives on this row: the value is sealed in its own
    `BridgeCredential` row (never serialized with the connector), and the
    variable the bridge process reads it from is the platform's constant
    (`Adapter.token_env`), not a per-row choice. Platform, realm, and
    identity are fixed after creation; name, policy,
    launch mode, and enabled are editable. `restart_nonce` is what a Restart
    (or an off→on transition of the launch gate) rewrites so the launcher
    restarts the process. Design: docs/superpowers/specs/2026-09-09-bridge-settings-design.md."""

    __tablename__ = "bridge_connector"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text, unique=True)
    platform: Mapped[str] = mapped_column(Text)
    base_url: Mapped[str | None] = mapped_column(Text, default=None)
    identity: Mapped[str | None] = mapped_column(Text, default=None)
    launch_mode: Mapped[str] = mapped_column(Text, default="launcher")  # "launcher" | "manual"
    restart_nonce: Mapped[UUID] = mapped_column(default=uuid4)
    enabled: Mapped[bool] = mapped_column(default=False)
    policy: Mapped[dict] = mapped_column(JSONB, default=dict)
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class BridgeCredential(db.Model):
    """The connector's credential, sealed (services/credential_box.py:
    AES-256-GCM under a key derived from RAINBOX_CREDENTIAL_KEY and this
    row's salt). One row per connector, deleted with it. No API returns the
    value; the core opens it only to hand it to the launcher."""

    __tablename__ = "bridge_credential"
    connector_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("bridge_connector.uuid", ondelete="CASCADE"), primary_key=True)
    version: Mapped[int] = mapped_column(default=1)
    salt: Mapped[bytes] = mapped_column(LargeBinary)
    nonce: Mapped[bytes] = mapped_column(LargeBinary)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC))


class BridgeFolder(db.Model):
    """Grouping under ONE connector (a Discord server, a purpose). Placement
    (`parent_uuid`) is a plain column validated app-side, the house style;
    ownership (`connector_uuid`) is a RESTRICT foreign key so a connector
    with folders cannot be deleted by any path. Policy inherits down the
    folder chain; `enabled` is an AND gate, not an inheritable value."""

    __tablename__ = "bridge_folder"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    connector_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("bridge_connector.uuid", ondelete="RESTRICT"), index=True
    )
    parent_uuid: Mapped[UUID | None] = mapped_column(default=None)  # null = directly under the connector; plain col
    name: Mapped[str] = mapped_column(Text, default="")
    position: Mapped[int] = mapped_column(default=0)
    enabled: Mapped[bool] = mapped_column(default=True)
    policy: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (Index("bridge_folder_children", "connector_uuid", "parent_uuid", "position"),)


class BridgeBinding(db.Model):
    """One remote conversation <-> one rainbox room, under one connector.
    `address` is the platform-shaped JSON (a Zulip address is a stream AND a
    topic, so this is never a scalar column); `address_key` is its canonical
    routing text, unique per connector including disabled rows. `room_uuid`
    is a RESTRICT foreign key: a bound room cannot be deleted until its
    bindings are gone. Connector, room, and address are fixed after creation."""

    __tablename__ = "bridge_binding"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    connector_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("bridge_connector.uuid", ondelete="RESTRICT"), index=True
    )
    folder_uuid: Mapped[UUID | None] = mapped_column(default=None)  # null = directly under the connector; plain col
    room_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("chatroom.uuid", ondelete="RESTRICT"), index=True
    )
    address: Mapped[dict] = mapped_column(JSONB, default=dict)
    address_key: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(default=False)
    policy: Mapped[dict] = mapped_column(JSONB, default=dict)
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (
        UniqueConstraint("connector_uuid", "address_key", name="bridge_binding_address"),
        Index("bridge_binding_placement", "connector_uuid", "folder_uuid", "position"),
    )


class GitFolder(db.Model):
    __tablename__ = "git_folder"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")  # notes about the child nodes
    parent_uuid: Mapped[UUID | None] = mapped_column(default=None)  # null = root; plain col, no FK
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (Index("git_folder_children", "parent_uuid", "position"),)


class GitRepo(db.Model):
    __tablename__ = "git_repo"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text, default="")  # RainBox display name; freely editable
    folder_uuid: Mapped[UUID | None] = mapped_column(default=None)  # null = unfiled at root; plain col, no FK
    path: Mapped[str] = mapped_column(Text, default="")  # absolute filesystem path; set at add, immutable for now
    description: Mapped[str] = mapped_column(Text, default="")
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (Index("git_repo_in_folder", "folder_uuid", "position"),)


class PromptFolder(db.Model):
    __tablename__ = "prompt_folder"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")  # notes about the child nodes
    parent_uuid: Mapped[UUID | None] = mapped_column(default=None)  # null = root; plain col, no FK
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (Index("prompt_folder_children", "parent_uuid", "position"),)


class Prompt(db.Model):
    """One version of a system prompt. A prompt's history is its ancestor
    chain: cloning is the only way to make a new version, and the clone's
    parent_uuid points at the row it was copied from (null = a lineage root).
    parent_uuid may dangle after a delete — the UI degrades to "(deleted)"."""

    __tablename__ = "prompt"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text, default="")
    content: Mapped[str] = mapped_column(Text, default="")  # the system prompt text
    parent_uuid: Mapped[UUID | None] = mapped_column(default=None)  # cloned-from version; plain col, no FK
    folder_uuid: Mapped[UUID | None] = mapped_column(default=None)  # null = unfiled at root; plain col, no FK
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (Index("prompt_in_folder", "folder_uuid", "position"),)


class ProfileFolder(db.Model):
    """Folder in the /profile person-profile tree. Same structural shape as
    PromptFolder: parent pointer, no FK, position-ordered within a parent."""

    __tablename__ = "profile_folder"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")  # notes about the child nodes
    parent_uuid: Mapped[UUID | None] = mapped_column(default=None)  # null = root; plain col, no FK
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (Index("profile_folder_children", "parent_uuid", "position"),)


class Profile(db.Model):
    """A person profile: the structured record of a human, backing /profile.
    All person fields live in the sparse `data` JSONB (schema =
    profile_fields.PROFILE_FIELDS; absent key = unset, never ""). `name` is
    the standalone tree label ("Simon", "Germany") — deliberately not derived
    from data["full_name"]. Connector-written observations live under
    data["dynamic"] and are preserved across human-facing data saves; the
    built-in templates are NOT rows here (they ship in
    data/profile_templates.json and merge virtually into the tree GET)."""

    __tablename__ = "profile"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text, default="")
    folder_uuid: Mapped[UUID | None] = mapped_column(default=None)  # null = unfiled at root; plain col, no FK
    position: Mapped[int] = mapped_column(default=0)
    data: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (Index("profile_in_folder", "folder_uuid", "position"),)


class PersonaFolder(db.Model):
    """Folder in the /persona tree. Same structural shape as PromptFolder:
    parent pointer, no FK, position-ordered within a parent."""

    __tablename__ = "persona_folder"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")  # notes about the child nodes
    parent_uuid: Mapped[UUID | None] = mapped_column(default=None)  # null = root; plain col, no FK
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (Index("persona_folder_children", "parent_uuid", "position"),)


class Persona(db.Model):
    """Who the assistant is: one free-text character description, backing
    /persona. The uuid is stable for the life of the persona — edits
    never mint a new one — so anything that binds to a persona keeps
    pointing at it. `content` is the current text; every saved state of it is
    kept in persona_revision, whose newest row always mirrors `content`."""

    __tablename__ = "persona"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text, default="")
    content: Mapped[str] = mapped_column(Text, default="")  # the persona text itself
    folder_uuid: Mapped[UUID | None] = mapped_column(default=None)  # null = unfiled at root; plain col, no FK
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    __table_args__ = (Index("persona_in_folder", "folder_uuid", "position"),)


class PersonaRevision(db.Model):
    """One saved state of a persona's text, appended on every content save
    that actually changed something. Rows are never updated or deleted except
    by cascade when the persona itself is deleted — restoring an old
    revision appends a new one rather than rewinding. Full snapshots, not
    deltas: the texts are small and there is no chain to corrupt. Order by
    `id`, not `created_at` — two saves can share a clock tick."""

    __tablename__ = "persona_revision"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    persona_uuid: Mapped[UUID] = mapped_column()  # owner; plain col, no FK
    content: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    __table_args__ = (Index("persona_revision_of", "persona_uuid", "id"),)


class LlmCall(db.Model):
    """One LLM request, recorded by the always-on instrumentation handler in
    `llm.activity` — the durable per-call record behind the /activity page.

    Every call rainbox makes lands here (assistant, chat, cron, kanban,
    benchmarks), not just the assistant steps that `assistant_step` already
    traces. Rows are observational: nothing reads them back into a decision,
    so a missing row degrades a chart, never behaviour.

    Cache accounting is three columns because the three numbers mean
    different things and must not be blended:

    - `cached_tokens_reported` — what the provider said. Local providers say
      nothing (Ollama's prompt_eval_count is identical on a hit and a miss),
      so this is NULL except on backends that expose `cached_tokens` /
      `prompt_cache_hit_tokens`. Authoritative when present.
    - `cached_tokens_estimated` — inferred from prefill throughput against
      the model's cold-prefill baseline. NULL while that model is still
      calibrating. An estimate, and labelled as one wherever it is shown.
    - `reusable_prefix_tokens` — how much of this prompt *could* have been
      reused, computed from `prefix_chain` against recent calls to the same
      model. Owes nothing to the provider, so it is exact.

    A high reusable count with a low cached count means the runtime evicted
    the cache; a low reusable count means rainbox's own prompt assembly broke
    the shared prefix.
    """

    __tablename__ = "llm_call"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    # The ModelConfig this call resolved to, when the caller knew it. Plain
    # column, no FK: a call's record must outlive the config being deleted.
    model_uuid: Mapped[UUID | None] = mapped_column()
    # The ModelGroup the caller resolved before picking that config — the
    # binding an operator would change to make a different model answer. Kept
    # beside the config rather than derived from it: a group's membership is
    # edited over time, so which group a call went through is only knowable if
    # the call says so.
    model_group_uuid: Mapped[UUID | None] = mapped_column()
    # Which part of rainbox issued the call, from instrument_tags({"caller":
    # ...}) at the call site. "unknown" for a site that isn't tagged yet.
    # Written as "<owner>" or "<owner>.<call>" with no blanket prefix — the
    # first segment is what the call belongs to ("assistant.decide",
    # "assistant.run_summarizer", "benchmark.<story>"), so one owner's calls
    # sort together. See ModelGroupAgent._caller_tag.
    caller: Mapped[str] = mapped_column(Text, default="unknown")
    # Where the call was made from: "benchmarks/story.py:412 in _take_turn".
    # Derived from the stack, not from a tag — a tag has to be remembered at
    # each call site and this cannot be forgotten, so a row is never a dead
    # end when something looks wrong. NULL only if the stack held nothing but
    # library frames.
    origin: Mapped[str | None] = mapped_column(Text)
    # Whether the call returned at all. A failed call is recorded from the
    # failure event the runtime emits on its way out, so a timeout is a row
    # here rather than only a WARNING in the server log — see llm.activity.
    ok: Mapped[bool] = mapped_column(default=True)
    # The exception's dotted type, "openai.APITimeoutError". The type alone,
    # without its message: messages carry hostnames, ids and timings that
    # would split one recurring fault into a hundred distinct categories.
    error_category: Mapped[str | None] = mapped_column(Text)
    prompt_tokens: Mapped[int | None] = mapped_column()
    completion_tokens: Mapped[int | None] = mapped_column()
    # Prompt-evaluation (prefill) time — the half the KV cache accelerates.
    # This, not any token count, is the only cache signal a local provider
    # gives us.
    prefill_ms: Mapped[int | None] = mapped_column()
    decode_ms: Mapped[int | None] = mapped_column()
    total_ms: Mapped[int | None] = mapped_column()
    cached_tokens_reported: Mapped[int | None] = mapped_column()
    cached_tokens_estimated: Mapped[int | None] = mapped_column()
    reusable_prefix_tokens: Mapped[int | None] = mapped_column()
    # Prefill milliseconds this call did not spend, because the cache
    # supplied `cached_tokens_*`. Computed once at record time against the
    # cold baseline as it stood then, rather than re-derived per query — the
    # baseline moves as more calls arrive, and a saving already banked should
    # not silently change afterwards. NULL when the call was not judged.
    saved_ms: Mapped[int | None] = mapped_column()
    # Cumulative hashes of the outgoing prompt's fixed-size character blocks —
    # enough to measure a shared prefix against later calls without reading the
    # text back.
    #
    # none_as_null because the JSONB adapter otherwise stores a Python None as
    # the JSON scalar `null`, which is not SQL NULL: such a row slips past an
    # IS NOT NULL filter and reaches jsonb_array_length, which raises on a
    # scalar and aborts the whole transaction.
    prefix_chain: Mapped[list | None] = mapped_column(JSONB(none_as_null=True))
    # What was actually sent and what came back, for the call detail view.
    # `messages` is the outgoing list as `[{"role": ..., "content": ...}]` —
    # the message list, not a flattened blob, because a chat agent sends a
    # whole history and a retried structured call sends its own corrections,
    # and reading which turn carried what is the point.
    #
    # These two answer the question the rest of the row only raises. A row
    # saying a prompt reused none of its prefix is a finding without them and
    # a diagnosis with them: the bytes are right there to compare against the
    # call before it.
    #
    # DEFERRED, both of them: they are one to two orders of magnitude larger
    # than every other column here put together, and the page's charts, the
    # rollups and the recent-calls list all read rows without wanting them. A
    # non-deferred column would make every one of those queries drag the
    # prompts along. Pruned on their own, shorter horizon
    # (`PROMPT_RETENTION_DAYS`) — inspection is about calls just made, while
    # the metrics stay useful for months.
    messages: Mapped[list | None] = mapped_column(
        JSONB(none_as_null=True), deferred=True)
    response_text: Mapped[str | None] = mapped_column(Text, deferred=True)
    # The formatted traceback of an `ok = False` row, chained causes and all,
    # exactly as Python would print it. The chain is the diagnosis and not a
    # detail of it: an embedding timeout surfaces as an openai error whose
    # cause is an httpx error whose cause is the httpcore read that actually
    # gave up, and only the innermost block names the socket.
    #
    # Deferred with the two above: kilobytes per row that no chart or rollup
    # reads. NOT cleared by the prompt prune, though — the traceback is the
    # whole reason a failed row is worth keeping, and a fault noticed a month
    # later is exactly when it is needed.
    error_text: Mapped[str | None] = mapped_column(Text, deferred=True)
    # Which assistant run and step this call belongs to, from the
    # instrumentation tags the call site sets alongside `caller`. NULL for
    # every call made outside an assistant turn, and on rows recorded before
    # the tags existed. This is what lets /assistant show a call's prefill and
    # decode split and its cache reuse — the numbers that explain a slow call,
    # and which the step row has never carried.
    #
    # `step_uuid` is the step's uuid minted BEFORE the call goes out, not read
    # off a row: the step row is written once the response is in hand, so
    # while a call is in flight there is no row to read. Without it the read
    # model can only match a call to its event by nearest start time — and on
    # a step that retried, the attempt that was thrown away and the one that
    # replaced it sit inside any workable tolerance of each other.
    #
    # Plain columns, no FK, for the reason `model_uuid` gives: a call's record
    # must outlive the rows it points at.
    run_uuid: Mapped[UUID | None] = mapped_column(index=True)
    step_uuid: Mapped[UUID | None] = mapped_column(index=True)
    __table_args__ = (
        Index("llm_call_by_started", "started_at"),
        Index("llm_call_by_model", "model", "started_at"),
        Index("llm_call_by_caller", "caller", "started_at"),
    )


class BenchmarkResult(db.Model):
    """One benchmark cell's outcome — a (spec_set, benchmark, target) triple.

    The durable record behind the three benchmark pages, whose live state is
    an in-memory dict on a BenchmarkRunner and does not survive a restart.
    Retention is per cell: the newest COMPLETE_RETENTION complete results and
    the newest PARTIAL_RETENTION partial ones (see db.benchmark).

    `benchmark_name` rather than the benchmark's index into its spec list:
    indices shift whenever a spec set is reordered, which would silently
    re-attach a cell's history to a different column.

    The target label columns are denormalized rather than joined. Targets are
    model_config_override rows, which the operator deletes and recreates
    freely; a join would make a removed override's history unreadable, while
    a stored name still says what was measured.
    """

    __tablename__ = "benchmark_result"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    spec_set: Mapped[str] = mapped_column(Text)
    benchmark_name: Mapped[str] = mapped_column(Text)
    target_uuid: Mapped[UUID] = mapped_column()
    target_label: Mapped[str] = mapped_column(Text, default="")
    model_name: Mapped[str] = mapped_column(Text, default="")
    provider: Mapped[str] = mapped_column(Text, default="")
    completed: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(Text)
    trials_done: Mapped[int] = mapped_column(default=0)
    trials_total: Mapped[int] = mapped_column(default=0)
    correct: Mapped[int] = mapped_column(default=0)
    mistakes: Mapped[int] = mapped_column(default=0)
    failures: Mapped[int] = mapped_column(default=0)
    total_elapsed: Mapped[float] = mapped_column(default=0.0)
    reasoning_chars: Mapped[int | None] = mapped_column()
    content_chars: Mapped[int | None] = mapped_column()
    # Seconds the pre-trial warmup call took in the run that produced this
    # cell. NULL when that run skipped warmup (the toggle off, or the model
    # already loaded by the row above).
    warmup_elapsed: Mapped[float | None] = mapped_column()
    error: Mapped[str | None] = mapped_column(Text)
    config_fingerprint: Mapped[str] = mapped_column(Text, default="")
    spec_fingerprint: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    __table_args__ = (
        Index("ix_benchmark_result_cell", "spec_set", "benchmark_name", "target_uuid"),
    )



class BenchmarkVisionTrial(db.Model):
    """One trial of the /benchmark_vision suite: one case asked of one model
    once, with its verdict and what the call cost.

    Per trial rather than per cell (unlike benchmark_result): the page reads
    timings and token counts per answer, and the answer text is what tells you
    why a case failed. A `run_uuid` groups the trials one Start produced for
    one target; retention keeps that target's newest runs (see
    db.benchmark_vision).

    Target labels are denormalized for the reason benchmark_result gives: a
    removed override's runs should still say what was measured.
    """

    __tablename__ = "benchmark_vision_trial"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[UUID] = mapped_column(unique=True, default=uuid4)
    run_uuid: Mapped[UUID] = mapped_column()
    run_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    target_uuid: Mapped[UUID] = mapped_column()
    target_label: Mapped[str] = mapped_column(Text, default="")
    model_name: Mapped[str] = mapped_column(Text, default="")
    provider: Mapped[str] = mapped_column(Text, default="")
    config_fingerprint: Mapped[str] = mapped_column(Text, default="")
    # What the run was started with; with the case count it gives the run's
    # planned size, so a run in progress or stopped reads "3/18", not "3/3".
    # NULL on rows stored before the run recorded it.
    trials_per_case: Mapped[int | None] = mapped_column()
    case_name: Mapped[str] = mapped_column(Text)
    trial_index: Mapped[int] = mapped_column()
    passed: Mapped[bool] = mapped_column(default=False)
    missing: Mapped[list] = mapped_column(JSONB, default=list)
    also_named: Mapped[list] = mapped_column(JSONB, default=list)
    error: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text, default="")
    reasoning: Mapped[str] = mapped_column(Text, default="")
    # Seconds. NULL is a figure the backend did not report.
    elapsed: Mapped[float] = mapped_column(default=0.0)
    first_token: Mapped[float | None] = mapped_column()
    thinking: Mapped[float | None] = mapped_column()
    load_s: Mapped[float | None] = mapped_column()
    prefill_s: Mapped[float | None] = mapped_column()
    decode_s: Mapped[float | None] = mapped_column()
    prompt_tokens: Mapped[int | None] = mapped_column()
    cached_tokens: Mapped[int | None] = mapped_column()
    output_tokens: Mapped[int | None] = mapped_column()
    # An estimate: the output total split by reasoning vs answer characters.
    reasoning_tokens: Mapped[int | None] = mapped_column()
    done_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    __table_args__ = (
        Index("ix_benchmark_vision_trial_target", "target_uuid", "run_started_at"),
    )

# --- diary memory ------------------------------------------------------------
# Read-only search over the operator's diary files. Contract and rationale:
# notes/proposals/2026-09-21-diary-memory-representation-proposals.md (§4).
# Bytes are kept forever (prefix-shared for appended files); parse rows exist
# only for each file's current generation; vectors are keyed by content.

DIARY_AVAILABILITY = ("pending", "ready", "quarantined", "missing")
DIARY_DIALECTS = ("timed", "daily", "changelog", "daybook", "plain")
DIARY_DATE_BASES = ("header", "filename", "filename_month", "filename_year", "unknown")
DIARY_VECTOR_MODES = ("off", "exact", "hnsw")
# Typographic quotes the `simple` parser would glue onto words ("“production”"
# is otherwise a different word from production). Blanked before indexing;
# queries go through the same translate (diary.retrieval.SEARCH_TEXT_SQL).
DIARY_SEARCH_QUOTES = "“”‘’«»„‚‹›"
DIARY_SEARCH_VECTOR_SQL = (
    "to_tsvector('simple'::regconfig, translate(text, '“”‘’«»„‚‹›', '          '))")


class DiarySource(db.Model):
    """One configured diary directory, readable in every room whose Diary
    switch is on (db.chat.OPT_IN_TOOL_FAMILIES), and optionally only by one
    agent there. The row is the runtime configuration; the CLI writes it from
    a validated manifest. Sources start disabled."""

    __tablename__ = "diary_source"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text, unique=True)
    root_path: Mapped[str] = mapped_column(Text, unique=True)
    agent_uuid: Mapped[UUID | None] = mapped_column()
    timezone: Mapped[str] = mapped_column(Text)
    sensitivity: Mapped[str] = mapped_column(Text)
    allow_remote_models: Mapped[bool] = mapped_column(default=False)
    # The validated manifest (normalized) and the parser configuration built
    # from it; parser_fingerprint names the latter.
    config: Mapped[dict] = mapped_column(JSONB)
    parser_config: Mapped[dict] = mapped_column(JSONB)
    parser_fingerprint: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(default=False)
    pilot: Mapped[bool] = mapped_column(default=False)
    vector_mode: Mapped[str] = mapped_column(Text, default="off")
    embedding_spec: Mapped[dict | None] = mapped_column(JSONB)
    policy_version: Mapped[int] = mapped_column(BigInteger, default=1)
    catalog_version: Mapped[int] = mapped_column(BigInteger, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC))
    __table_args__ = (
        CheckConstraint("sensitivity IN ('private','secret')", name="ck_diary_source_sensitivity"),
        CheckConstraint("vector_mode IN ('off','exact','hnsw')", name="ck_diary_source_vector_mode"),
        CheckConstraint("policy_version > 0 AND catalog_version > 0", name="ck_diary_source_versions"),
        CheckConstraint("NOT (sensitivity = 'secret' AND allow_remote_models)",
                        name="ck_diary_source_secret_local"),
    )


class DiaryFile(db.Model):
    __tablename__ = "diary_file"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    source_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("diary_source.uuid", ondelete="CASCADE"))
    relative_path: Mapped[str] = mapped_column(Text)
    # Composite deferred FK to diary_generation(uuid, file_uuid) is added by
    # init_db: the pointer can only name a generation of this same file.
    current_generation_uuid: Mapped[UUID | None] = mapped_column()
    availability: Mapped[str] = mapped_column(Text, default="pending")
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC))
    diagnostics: Mapped[list] = mapped_column(JSONB, default=list)
    __table_args__ = (
        UniqueConstraint("source_uuid", "relative_path", name="uq_diary_file_path"),
        CheckConstraint("availability IN ('pending','ready','quarantined','missing')",
                        name="ck_diary_file_availability"),
    )


class DiaryRevision(db.Model):
    """Immutable snapshot of a file's bytes. The bytes are either stored here
    or are the first `byte_length` bytes of exactly one other revision
    (`bytes_in_revision_uuid`), which is how an appended file stores its bytes
    once. What a revision denotes never changes."""

    __tablename__ = "diary_revision"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    file_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("diary_file.uuid", ondelete="CASCADE"), index=True)
    sha256: Mapped[str] = mapped_column(Text)
    byte_length: Mapped[int] = mapped_column(BigInteger)
    raw_bytes: Mapped[bytes | None] = mapped_column(LargeBinary)
    bytes_in_revision_uuid: Mapped[UUID | None] = mapped_column(
        ForeignKey("diary_revision.uuid", deferrable=True, initially="DEFERRED"), index=True)
    # Provenance only (a plain UUID): the previous current revision this one
    # extends byte-for-byte. `prune` clears it.
    extends_revision_uuid: Mapped[UUID | None] = mapped_column()
    first_ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC))
    __table_args__ = (
        UniqueConstraint("file_uuid", "sha256", name="uq_diary_revision_sha"),
        CheckConstraint("(raw_bytes IS NULL) <> (bytes_in_revision_uuid IS NULL)",
                        name="ck_diary_revision_storage"),
        CheckConstraint("raw_bytes IS NULL OR length(raw_bytes) = byte_length",
                        name="ck_diary_revision_length"),
    )


class DiaryGeneration(db.Model):
    """One parse of one revision with one parser configuration. Only each
    file's current generation is kept (publishing deletes the superseded
    one): a generation is a pure function of bytes and configuration."""

    __tablename__ = "diary_generation"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    file_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("diary_file.uuid", ondelete="CASCADE"), index=True)
    revision_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("diary_revision.uuid", ondelete="CASCADE"))
    parser_fingerprint: Mapped[str] = mapped_column(Text)
    parser_config: Mapped[dict] = mapped_column(JSONB)
    dialect: Mapped[str] = mapped_column(Text)
    diagnostics: Mapped[list] = mapped_column(JSONB, default=list)
    coverage: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC))
    __table_args__ = (
        UniqueConstraint("revision_uuid", "parser_fingerprint", name="uq_diary_generation_parse"),
        UniqueConstraint("uuid", "file_uuid", name="uq_diary_generation_file"),
        CheckConstraint("dialect IN (" + ",".join(f"'{d}'" for d in DIARY_DIALECTS) + ")",
                        name="ck_diary_generation_dialect"),
    )


class DiaryEntry(db.Model):
    __tablename__ = "diary_entry"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    generation_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("diary_generation.uuid", ondelete="CASCADE"))
    ordinal: Mapped[int] = mapped_column()
    byte_start: Mapped[int] = mapped_column(BigInteger)
    byte_end: Mapped[int] = mapped_column(BigInteger)
    # Deferred: checked at commit, so one statement may delete a revision and
    # everything citing it (purge, prune) whatever order cascades run in.
    cite_revision_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("diary_revision.uuid", deferrable=True, initially="DEFERRED"))
    text: Mapped[str] = mapped_column(Text)
    date_local: Mapped[date_type | None] = mapped_column(sa.Date)
    clock_start: Mapped[time_type | None] = mapped_column(sa.Time)
    clock_end: Mapped[time_type | None] = mapped_column(sa.Time)
    date_basis: Mapped[str] = mapped_column(Text)
    time_status: Mapped[str] = mapped_column(Text)
    author_token: Mapped[str | None] = mapped_column(Text)
    context_ranges: Mapped[list] = mapped_column(JSONB, default=list)
    __table_args__ = (
        UniqueConstraint("generation_uuid", "ordinal", name="uq_diary_entry_ordinal"),
        CheckConstraint("byte_start >= 0 AND byte_end > byte_start", name="ck_diary_entry_range"),
        CheckConstraint("ordinal >= 0", name="ck_diary_entry_ordinal"),
        CheckConstraint("date_basis IN (" + ",".join(f"'{b}'" for b in DIARY_DATE_BASES) + ")",
                        name="ck_diary_entry_basis"),
        CheckConstraint("time_status IN ('date_only','minute','range','unknown','ambiguous',"
                        "'invalid_range')", name="ck_diary_entry_time_status"),
        Index("ix_diary_entry_date", "date_local", "clock_start"),
    )


class DiaryPassage(db.Model):
    __tablename__ = "diary_passage"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    entry_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("diary_entry.uuid", ondelete="CASCADE"))
    part_index: Mapped[int] = mapped_column()
    byte_start: Mapped[int] = mapped_column(BigInteger)
    byte_end: Mapped[int] = mapped_column(BigInteger)
    # Deferred: checked at commit, so one statement may delete a revision and
    # everything citing it (purge, prune) whatever order cascades run in.
    cite_revision_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("diary_revision.uuid", deferrable=True, initially="DEFERRED"))
    text: Mapped[str] = mapped_column(Text)
    text_hash: Mapped[str] = mapped_column(Text, index=True)
    # Exact passage text, `simple` configuration: language-neutral lexemes,
    # typographic quotes blanked first.
    search_vector = mapped_column(
        TSVECTOR, sa.Computed(DIARY_SEARCH_VECTOR_SQL, persisted=True))
    __table_args__ = (
        UniqueConstraint("entry_uuid", "part_index", name="uq_diary_passage_part"),
        CheckConstraint("byte_start >= 0 AND byte_end > byte_start", name="ck_diary_passage_range"),
        CheckConstraint("part_index >= 0", name="ck_diary_passage_part"),
        Index("ix_diary_passage_search", "search_vector", postgresql_using="gin"),
    )


class DiaryAnnotation(db.Model):
    __tablename__ = "diary_annotation"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    entry_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("diary_entry.uuid", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(Text)
    subtype: Mapped[str] = mapped_column(Text)
    value: Mapped[str] = mapped_column(Text)
    byte_start: Mapped[int] = mapped_column(BigInteger)
    byte_end: Mapped[int] = mapped_column(BigInteger)
    basis: Mapped[str] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("entry_uuid", "kind", "subtype", "byte_start", "byte_end", "value",
                         name="uq_diary_annotation"),
        CheckConstraint("kind IN ('identifier','command_hint','idea_hint','pasted')",
                        name="ck_diary_annotation_kind"),
        CheckConstraint("basis IN ('rule','explicit_override')", name="ck_diary_annotation_basis"),
        CheckConstraint("byte_end > byte_start", name="ck_diary_annotation_range"),
        Index("ix_diary_annotation_value", "kind", "subtype", "value"),
    )


class DiaryEmbedding(db.Model):
    """A passage vector keyed by content: (source, epoch, text_hash). An
    unchanged passage in a new generation joins its existing vector."""

    __tablename__ = "diary_embedding"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    source_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("diary_source.uuid", ondelete="CASCADE"))
    model_epoch: Mapped[str] = mapped_column(Text)
    text_hash: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(768))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC))
    __table_args__ = (
        UniqueConstraint("source_uuid", "model_epoch", "text_hash", name="uq_diary_embedding"),
    )


class DiaryWord(db.Model):
    """A source's vocabulary: every lexeme of its current, ready,
    non-excluded passages with the number of passages holding it. Rebuilt by
    sync; used for joined-word and close-spelling lookups (diary.fuzzy)."""

    __tablename__ = "diary_word"
    source_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("diary_source.uuid", ondelete="CASCADE"), primary_key=True)
    word: Mapped[str] = mapped_column(Text, primary_key=True)
    passages: Mapped[int] = mapped_column()


class DiaryExclusion(db.Model):
    """A file-level exclusion: all revisions, all routes. Survives rebuilds
    and purges."""

    __tablename__ = "diary_exclusion"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    source_uuid: Mapped[UUID] = mapped_column(
        ForeignKey("diary_source.uuid", ondelete="CASCADE"))
    relative_path: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC))
    __table_args__ = (
        UniqueConstraint("source_uuid", "relative_path", name="uq_diary_exclusion"),
    )


class DiaryCursor(db.Model):
    """Continuation state for one paged diary read. Positions and IDs only,
    never copied source text; bound to room/agent and source versions."""

    __tablename__ = "diary_cursor"
    uuid: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    room_uuid: Mapped[UUID] = mapped_column()
    agent_uuid: Mapped[UUID | None] = mapped_column()
    request: Mapped[dict] = mapped_column(JSONB)
    catalog_manifest: Mapped[dict] = mapped_column(JSONB)
    position: Mapped[dict] = mapped_column(JSONB)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)



def psycopg_dsn() -> str:
    """The DATABASE_URL as a plain libpq DSN (no SQLAlchemy `+psycopg` driver
    tag), for opening a raw psycopg connection — used by the chat SSE stream to
    LISTEN on the notify channel."""
    url = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    return url.replace("postgresql+psycopg://", "postgresql://", 1)
