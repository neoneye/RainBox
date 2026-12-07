# pyright: reportAttributeAccessIssue=false
"""The plan mode bound to the assistant: one plan-mode run as an
AssistantRun, its reads through the loop's own dispatcher, its model calls
on the decide slot's models, every call and read a row on /assistant.

The engine is agents/plan_mode.py; the design is in
docs/superpowers/specs/2026-12-07-answer-mode-ab-design.md. The room's
answer mode (db.chat.ANSWER_MODES) decides whether a turn runs the loop,
this, or both (`AssistantAgent.handle`).
"""

from __future__ import annotations

import copy
import json
import logging
import re
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Callable
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict

import db
from agents import plan_mode
from agents.plan_mode import OperationError, PlanRequest, RunEnded, run_plan

if TYPE_CHECKING:
    from agents.assistant import AssistantObservation

logger = logging.getLogger(__name__)

# The /assistant action name of each engine call.
CALL_ACTIONS = {
    "areas": "plan_identify_areas",
    "draft": "plan_create_draft",
    "plan": "plan_from_draft",
    "plan_repair": "plan_repair",
    "resolve": "plan_resolve",
    "revise": "plan_revise",
    "revise_repair": "plan_revise_repair",
    "answer": "plan_answer",
    "answer_again": "plan_answer_again",
}
CHECK_ACTION = "plan_check"
# What each check is called on its row.
CHECK_REASONS = {
    "areas": "the code check of the area scores",
    "draft": "the code check of the draft",
    "plan": "the code check of the plan",
    "plan_repair": "the code check of the repaired plan",
    "revise": "the code check of the revision",
    "revise_repair": "the code check of the repaired revision",
    "binding": "filling a step's arguments from earlier results",
    "coverage": "the code check that the answer covers the results it was aimed at",
}
# Outcomes whose answer text is the reply.
ANSWERED = ("answered", "missing")


def schema_model(schema: dict[str, Any]) -> type[BaseModel]:
    """A pydantic model that sends `schema` as the structured-output schema
    exactly (Ollama's `format` is `model_json_schema()`) and accepts any
    object back, so the engine's own checks judge it."""
    frozen = copy.deepcopy(schema)

    class PlanModeReply(BaseModel):
        model_config = ConfigDict(extra="allow")

        @classmethod
        def model_json_schema(cls, *args: Any, **kwargs: Any) -> dict[str, Any]:
            return copy.deepcopy(frozen)

    return PlanModeReply


# --- production results as plan-mode items (pure) -------------------------------

_FACT_LINE = re.compile(
    r"^(?P<uuid>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}), "
    r".*?: (?P<text>.*)$")


def memory_items(text: str, data: dict[str, Any]) -> list[dict[str, Any]]:
    """{uuid, text} per fact memory_query showed, in its order. The text is
    the fact line's own (after its tags), falling back to the one-line name
    the observation records."""
    lines: dict[str, str] = {}
    for line in text.splitlines():
        m = _FACT_LINE.match(line.strip())
        if m and m.group("uuid") not in lines:
            lines[m.group("uuid")] = m.group("text").strip()
    items = []
    for shown in data.get("shown_items") or []:
        uuid = str(shown.get("link") or "")
        items.append({"uuid": uuid, "text": lines.get(uuid) or str(shown.get("name") or "")})
    return items


_DIARY_HEAD = re.compile(r"^--- .* · (?P<citation>diary:[0-9a-f-]{36}:\d+-\d+)$")


def diary_items(text: str, data: dict[str, Any]) -> list[dict[str, Any]]:
    """{date, citation, text} per excerpt diary_query showed, in its order.
    The text is the excerpt's block in the observation; the date is the
    item's local date."""
    dates = {r.get("citation"): r.get("date_local") for r in data.get("returned") or []}
    blocks: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        head = _DIARY_HEAD.match(line)
        if head:
            current = blocks.setdefault(head.group("citation"), [])
            continue
        if line.startswith("--- ") or line.startswith("source ") \
                or line.startswith("diary_query "):
            current = None
            continue
        if current is not None:
            current.append(line)
    return [{"date": dates.get(c), "citation": c,
             "text": "\n".join(blocks.get(c, [])).strip()}
            for c in data.get("injected") or []]


def kanban_query_items(text: str, data: dict[str, Any]) -> list[dict[str, Any]]:
    if not data.get("count"):
        return []
    try:
        candidates = json.loads(text).get("candidates") or []
    except (ValueError, AttributeError):
        return []
    return [{"kind": c.get("kind"), "uuid": c.get("uuid"), "name": c.get("name")}
            for c in candidates]


def kanban_read_items(text: str) -> list[dict[str, Any]]:
    try:
        doc = json.loads(text)
    except ValueError:
        return []
    if "taskId" in doc:
        return [{"name": doc.get("title"), "column": doc.get("columnName"),
                 "board": doc.get("boardName"), "description": doc.get("description")}]
    columns = doc.get("columns") or []
    return [{"name": doc.get("name"),
             "columns": [c.get("name") for c in columns],
             "tasks": [f"{t.get('title')} ({c.get('name')})"
                       for c in columns for t in c.get("tasks") or []]}]


def production_args(action: str, args: dict[str, Any],
                    citation_dates: dict[str, str]) -> dict[str, Any]:
    """The production read's arguments for a plan step's. The diary's day
    mode has no production twin: it runs as a one-day timeline on the cited
    entry's date plus the offset, the date taken from what this run read."""
    if action != "diary_query" or args.get("mode") != "day":
        return dict(args)
    base = citation_dates.get(args["citation"])
    if not base:
        raise OperationError("no diary entry this run read has that citation")
    day = (date.fromisoformat(base) + timedelta(days=args["offset_days"])).isoformat()
    return {"mode": "timeline", "date_from": day, "date_to": day}


def render_context(messages: list[dict[str, Any]], agent_uuid: UUID, *,
                   count: int, limit: Callable[[int], int]) -> str:
    """The conversation before the request, newest last, one line per
    message: the last `count` messages, each with its middle dropped past
    `limit(age)` characters, age 0 being the newest. The loop's history
    window and caps."""
    from agents.base import truncate_middle

    window = messages[-count:] if count > 0 else []
    newest = len(window) - 1
    lines = []
    for index, m in enumerate(window):
        who = "assistant" if str(m.get("sender_uuid")) == str(agent_uuid) else "user"
        text = truncate_middle(str(m.get("text") or ""), limit(newest - index))
        lines.append(f"{who}: {' '.join(text.split())}")
    return "\n".join(lines)


def render_background(background: Any) -> str:
    """The room's topics and the stretch before the window, as the loop
    loaded them for this turn; empty without them."""
    if background is None:
        return ""
    parts = []
    if background.topics:
        parts.append(f"What the conversation keeps coming back to:\n{background.topics}")
    if background.earlier:
        parts.append(f"The stretch just before the messages below:\n{background.earlier}")
    return "\n\n".join(parts)


def top_language(classification: Any) -> str:
    """The highest-scored tag of a response language classification, the
    first listed winning a tie; empty for none."""
    languages = list(getattr(classification, "languages", None) or [])
    if not languages:
        return ""
    return max(enumerate(languages), key=lambda p: (p[1].score, -p[0]))[1].code


def run_stats_line(run: plan_mode.PlanRun) -> str:
    return (f"{run.outcome}, {len(run.calls)} calls, {len(run.reads)} reads, "
            f"{len(run.bindings)} bindings")


# --- the mixin ---------------------------------------------------------------

class PlanModeMixin:
    """`_handle_plan` for AssistantAgent. Uses the agent's own run setup,
    dispatcher, step rows and structured calls."""

    def _handle_plan(self, journal_id: UUID, payload: dict[str, Any], *,
                     alternative_of: UUID | None = None,
                     paired_run: UUID | None = None) -> dict[str, Any]:
        """Answer the payload's request with the plan mode. Posts the answer
        as a reply, or as an alternative to `alternative_of` in a Both turn.
        Never raises: a failure is posted and recorded on the run."""
        from agents.assistant import enabled_capabilities

        room_uuid = self._room_uuid(payload)
        message_uuid = self._message_uuid(payload)
        self._caps = enabled_capabilities()
        self._steps = []
        self._wake = None
        metadata: dict[str, Any] = {"answer_mode": "plan"}
        if paired_run is not None:
            metadata["paired_run"] = str(paired_run)
        self._run = db.start_assistant_run(
            journal_id=journal_id, room_uuid=room_uuid, agent_uuid=self.agent_uuid,
            step_limit=plan_mode.MAX_READS + plan_mode.MAX_CALLS,
            request_message=message_uuid, extra_metadata=metadata)
        run = self._run
        self._log_run_uuid = run.uuid
        self._turn_log = []
        self._plan_step_index = 0
        kind = db.ALTERNATIVE_KIND if alternative_of is not None else "message"
        try:
            self._apply_room_tool_switches(room_uuid, run)
            self._apply_diary_availability(room_uuid, run)
            _models, self._decide_group_uuid, _ = self._plan_slot()
            rows = db.list_room_messages(room_uuid)
            messages = [m for m in rows if m.get("kind") == "message"]
            request_index = next(
                (i for i, m in enumerate(messages)
                 if message_uuid is not None and str(m.get("uuid")) == str(message_uuid)),
                len(messages) - 1)
            request = str(messages[request_index].get("text") or "") if messages else ""
            earlier = messages[:max(request_index, 0)]
            try:
                persona = db.resolve_member_persona(room_uuid, self.agent_uuid)
            except Exception:
                logger.warning("plan mode: persona resolution failed", exc_info=True)
                persona = None
            language = self._plan_reply_language(
                room_uuid, run, messages[:request_index + 1], persona)
            reads = tuple(r for r in plan_mode.READS if self._plan_read_offered(r))
            req = PlanRequest(
                request=request, reads=reads,
                context=render_context(earlier, self.agent_uuid,
                                       count=self.MAX_RECENT_MESSAGES,
                                       limit=self._history_message_limit),
                background=render_background(self._room_background),
                now=datetime.now().astimezone().strftime("%A %Y-%m-%d %H:%M %Z"),
                persona=persona.text if persona else "",
                language=language)
            if not reads:
                result = plan_mode.PlanRun(outcome="no reads offered")
            else:
                world = _PlanWorld(self, journal_id, room_uuid, message_uuid,
                                   messages[:request_index + 1])
                self._set_activity("planning the reads")
                result = run_plan(req, world, self._plan_chat, self._plan_check)
            if result.outcome in ANSWERED and result.answer.strip():
                text, status = result.answer, "finished"
            else:
                text = f"The plan mode could not answer: {result.outcome}."
                status = "failed"
            meta = self._final_meta({"answer_mode": "plan",
                                     "plan_outcome": result.outcome})
            if alternative_of is not None:
                meta["alternative_of"] = str(alternative_of)
            db.post_chat_message(room_uuid, self.agent_uuid, text, kind=kind, meta=meta)
            db.finish_run(run, status, final_summary=f"plan mode: {run_stats_line(result)}")
            return self._run_result(status, text[:200])
        except Exception as e:  # never take the turn down: say what failed
            logger.exception("plan mode run %s failed", run.uuid)
            err = f"{type(e).__name__}: {e}"
            try:
                db.session.rollback()
                db.post_chat_message(
                    room_uuid, self.agent_uuid, f"The plan mode failed: {err}",
                    kind=kind, meta=self._run_meta({
                        "answer_mode": "plan", "plan_outcome": "error",
                        **({"alternative_of": str(alternative_of)}
                           if alternative_of is not None else {})}))
                db.finish_run(run, "failed", final_summary=f"plan mode: {err}"[:200])
            except Exception:
                logger.exception("plan mode: could not record the failure")
            return self._run_result("failed", err[:200])

    def _plan_reply_language(self, room_uuid: UUID, run: Any,
                             messages: list[dict[str, Any]], persona: Any) -> str:
        """The reply's language tag, decided by the loop's own response
        language classifier (and its detection gate), recorded as this run's
        first row. Sets the turn state that classifier's prompt reads, as the
        loop does before it. Empty when it decided nothing: the answer then
        follows the request's own language."""
        from agents.assistant import current_prompt_layout

        context = self._capture_profile_context()
        self._prompt_layout = current_prompt_layout()
        self._load_room_background(room_uuid, messages, run)
        self._persona = persona
        self._persona_block = persona.text if persona else ""
        self._turn_log = self._build_turn_log(
            context, persona, self._response_language_gate_enabled(),
            self._prompt_layout)
        self._identity_block, self._calibration_block = (
            self._build_declared_profile_blocks(context.profile))
        self._long_request_summary = None
        self._long_request_summary_markdown = ""
        if self._request_is_over_prompt_cap(messages):
            self._set_activity("summarizing a long request")
            self._run_request_summary_call(
                step_index=self._next_plan_step(), messages=messages)
        self._response_language_classification = None
        self._reply_language_markdown = ""
        self._response_language_classifier_meta = {}
        self._response_language_gate_args = None
        self._set_activity("classifying response language")
        self._run_response_language_classifier(
            step_index=self._next_plan_step(), messages=messages,
            profile=context.profile)
        return top_language(self._response_language_classification)

    def _plan_slot(self) -> tuple[list[UUID] | None, UUID | None, str | None]:
        from agents.assistant import ASSISTANT_DECIDE_UUID

        return self._slot_models(ASSISTANT_DECIDE_UUID)

    def _plan_read_offered(self, read: str) -> bool:
        from agents.assistant import AssistantActionName

        return AssistantActionName(read) in self._caps

    def _next_plan_step(self) -> int:
        index = self._plan_step_index
        self._plan_step_index += 1
        return index

    def _plan_chat(self, kind: str, messages: list[dict], schema: dict) -> tuple[Any, str]:
        """One engine call through the agent's structured completion, on the
        decide slot's models, with no rejection retries: the engine's checks
        and its one repair are the recovery, as in the screening. Recorded as
        a code-driven row."""
        action = CALL_ACTIONS.get(kind, f"plan_{kind}")
        models, group_uuid, _ = self._plan_slot()
        if not models:
            raise RunEnded("no model group is bound to the decide slot")
        self._set_activity(f"plan mode: {action.replace('_', ' ')}")
        system_prompt, user_prompt = messages[0]["content"], messages[1]["content"]
        followups = [{"role": m["role"], "content": m["content"]} for m in messages[2:]]
        requested_at = datetime.now(UTC)
        step_uuid = uuid4()
        parsed: Any = None
        error: str | None = None
        saved_retries = self.REJECTED_RESPONSE_RETRIES
        self.REJECTED_RESPONSE_RETRIES = 0
        try:
            with self._logging_step(step_uuid):
                reply = self._structured_completion(
                    system_prompt=system_prompt, user_prompt=user_prompt,
                    response_model=schema_model(schema),
                    purpose=f"assistant.{action}", candidate_model_uuids=models,
                    followup_turns=followups or None)
            parsed = reply.model_dump()
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
        finally:
            self.REJECTED_RESPONSE_RETRIES = saved_retries
        response = self._last_response_text or ""
        usage = self._last_usage or {}
        db.append_assistant_step(
            run_uuid=self._run.uuid, uuid=step_uuid, step_index=self._next_plan_step(),
            phase="failed" if error else "observed", action=action,
            reason=f"plan mode: {action.replace('_', ' ')}",
            system_prompt=system_prompt, user_prompt=user_prompt,
            followup_turns=followups or None, log=self._turn_log or None,
            reasoning=self._last_reasoning, model_response=response,
            rejected_attempts=self._last_rejected_attempts, code_driven=True,
            requested_at=requested_at,
            observation_preview=(json.dumps(parsed, ensure_ascii=False, indent=2)
                                 if parsed is not None else None),
            error=error, model_group_uuid=group_uuid, model_uuid=self._last_model_uuid,
            input_tokens=usage.get("input"), output_tokens=usage.get("output"),
            duration_ms=usage.get("ms"))
        if error is not None and not response:
            raise RunEnded(f"model call failed: {error}")
        return parsed, response

    def _plan_check(self, what: str, problems: list[str]) -> None:
        """A code check's verdict as its own row, right after the call or
        step it judged."""
        db.append_assistant_step(
            run_uuid=self._run.uuid, step_index=self._next_plan_step(),
            phase="failed" if problems else "observed", action=CHECK_ACTION,
            reason=CHECK_REASONS.get(what, what), code_driven=True,
            observation_preview=("\n".join(f"- {p}" for p in problems)
                                 if problems else "passed"),
            error="; ".join(problems) if problems else None)


class _PlanWorld:
    """plan_mode.World over the assistant's dispatcher. Each read is an
    action row with the production arguments it ran with."""

    def __init__(self, agent: Any, journal_id: UUID, room_uuid: UUID,
                 message_uuid: UUID | None, messages: list[dict[str, Any]]):
        self.agent = agent
        self.journal_id = journal_id
        self.room_uuid = room_uuid
        self.message_uuid = message_uuid
        self.messages = messages
        self.citation_dates: dict[str, str] = {}

    def read(self, step: str, action: str, args: dict, note: str) -> list[dict]:
        from agents.assistant import (
            AssistantActionContext, AssistantActionName, AssistantStepDecision)

        agent = self.agent
        agent._set_activity(f"plan mode: {action} for step {step}")
        prod_args = production_args(action, args, self.citation_dates)
        if prod_args != args:
            note += f"; run as {json.dumps(prod_args, ensure_ascii=False)}"
        decision = AssistantStepDecision(
            reason=note, action=AssistantActionName(action), args=prod_args)
        if action == "python_run":
            # The loop's own program writer: a call of its own writes the
            # program from the description, on its own row.
            decision = decision.model_copy(update={"args": agent._write_python_program(
                decision, step_index=agent._next_plan_step(), messages=self.messages)})
        step_index = agent._next_plan_step()
        row = agent._open_step(step_index=step_index, decision=decision,
                               step_uuid=uuid4())
        ctx = AssistantActionContext(
            journal_id=self.journal_id, room_uuid=self.room_uuid,
            agent_uuid=agent.agent_uuid, step_index=step_index,
            step_uuid=row.uuid if row is not None else None,
            message_uuid=self.message_uuid,
            prompt_prefix=agent._recall_filter_prefix(self.messages),
            recall_filter_call=agent._recall_filter_call,
            models_local=getattr(agent, "_diary_models_local", False))
        obs = agent._dispatch_action(ctx, decision)
        preview = obs.text[: agent.MAX_OBSERVATION_PREVIEW_CHARS]
        agent._settle_step(
            row, phase="observed" if obs.ok else "failed",
            observation_preview=preview,
            observation={"ok": obs.ok, "text": obs.text, "data": obs.data},
            error=None if obs.ok else preview)
        if not obs.ok:
            raise OperationError(obs.text[:500])
        items = self._items(action, obs)
        for item in items:
            if item.get("citation") and item.get("date"):
                self.citation_dates[item["citation"]] = item["date"]
        return items

    @staticmethod
    def _items(action: str, obs: "AssistantObservation") -> list[dict]:
        data = obs.data or {}
        if action == "memory_query":
            return memory_items(obs.text, data)
        if action == "diary_query":
            return diary_items(obs.text, data)
        if action == "kanban_query":
            return kanban_query_items(obs.text, data)
        if action == "python_run":
            return [{"output": obs.text}]
        return kanban_read_items(obs.text)
