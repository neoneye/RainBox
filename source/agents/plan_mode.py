"""The plan mode: answer a request by planning its reads up front, running
them with code, and answering from their results.

This is the flat-plan arm of the screening in
notes/proposals/2026-12-06-flat-plan-vs-react.md (its seventh
configuration, the best measured), ported from the synthetic world of
benchmarks/flat_plan.py to the assistant's production reads. The design is
in docs/superpowers/specs/2026-12-07-answer-mode-ab-design.md.

Pure: no database and no model. A run is driven through two callables the
caller supplies — `World.read` runs one read, `Chat` makes one structured
model call — so the assistant binds it to its dispatcher and its model
calls (agents/assistant_plan.py), and tests bind it to scripts.

One run:
- one rewrite call: the request scored 1 to 5 for asking to redo something
  and for clarity, and restated as a cleaned_prompt that can be read on its
  own; every later call gets the cleaned_prompt as the request;
- one areas call: each area scored 1 to 5 for how relevant it is to the
  request, with no reads shown;
- one draft call: the reads to take and what they should return, in prose,
  with no arguments, shown only the reads of the areas not scored 1;
- one plan call that turns the draft into steps, repaired once when the
  validator finds problems (without a usable draft it plans from the
  request alone);
- execution in order, each reference to an earlier step filled by code (a
  copy from a step with exactly one result) or by one resolve call for the
  step (a choice among several results, or a value to work out);
- one revision when a binding or a read fails, or the answer says something
  is missing, repaired once;
- one answer call, sent back once when it leaves out a result of a read
  aimed at an earlier result.
At most MAX_READS reads and MAX_CALLS model calls.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Protocol
from xml.sax.saxutils import escape

MAX_READS = 5
MAX_CALLS = 10

# The reads a plan can use, in the order the prompt lists them.
READS = ("memory_query", "diary_query", "kanban_query", "kanban_read", "python_run")
# The areas of the stored data, in the order the prompt lists them, and the
# reads of each.
AREAS = {
    "memory": ("memory_query",),
    "diary": ("diary_query",),
    "kanban": ("kanban_query", "kanban_read"),
    "python": ("python_run",),
}
# Fields of one result item, per read. A reference names one of these.
RESULT_FIELDS = {
    "memory_query": {"uuid", "text"},
    "diary_query": {"date", "citation", "text"},
    "kanban_query": {"kind", "uuid", "name"},
    "kanban_read": {"name", "column", "board", "description", "columns", "tasks"},
    "python_run": {"output"},
}

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# A production diary citation: the revision it was cut from and a byte span.
_CITATION = re.compile(r"^diary:[0-9a-f-]{36}:\d+-\d+$")


# --- argument checks (pure) ---------------------------------------------------

def _text(v: Any) -> bool:
    return isinstance(v, str) and v.strip() != ""


def _iso_date(v: Any) -> bool:
    """Exactly YYYY-MM-DD, a real date."""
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
    """{argument: check} for this step's read, or None when a diary step has
    no valid mode. `names` holds every argument the step writes or binds."""
    if action == "memory_query":
        return {"queries": _queries}
    if action == "kanban_query":
        return {"query": _text}
    if action == "python_run":
        return {"description": _text}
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
    """What is wrong with one read's arguments. `bound` names the arguments a
    reference will supply; at execution it is empty, because every reference
    has resolved into `args`."""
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
    (with an underscore, a hyphen or a digit) are looked for."""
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


def read_key(action: Any, args: Any) -> str:
    """A read and its written arguments, compared without regard to case,
    spacing or key order."""
    return json.dumps([action, args], sort_keys=True, ensure_ascii=False).lower()


def plan_problems(plan: Any, reads: tuple[str, ...], completed: dict[str, str] | None = None,
                  reads_left: int = MAX_READS, ran: set[str] | None = None) -> list[str]:
    """Every reason this plan can't run, in step order. Empty means valid.

    `reads` are the reads this run offers. For a first plan `completed` is
    empty. For a revision it maps the ids of the steps that already ran to
    their reads: new steps may take arguments from them, may not reuse their
    ids, and must fit in the reads left. `ran` holds the read_key of every
    read that ran: a step with only written arguments may not repeat one,
    since its results are already in."""
    if not isinstance(plan, dict) or not isinstance(plan.get("steps"), list):
        return ["the answer is not an object with a steps list"]
    steps = plan["steps"]
    if not steps:
        return ["the plan has no steps"]
    problems = []
    if len(steps) > reads_left:
        problems.append(f"the plan has {len(steps)} steps; {reads_left} reads are left")
    actions = dict(completed or {})  # id -> read, of every step before this one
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
        if action not in reads:
            problems.append(f"{where} uses {action!r}, which is not one of "
                            f"{', '.join(reads)}")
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
        if ran and not bind and read_key(action, args) in ran:
            problems.append(f"{where} runs {action} with the same arguments as "
                            "a read that already ran; its results are already in")
        if isinstance(sid, str) and _text(sid) and sid not in actions:
            actions[sid] = str(action)
    return problems


# --- prompts ------------------------------------------------------------------

OPERATION_TEXT = {
    "memory_query": (
        "memory_query searches the stored facts; it works nothing out. Its "
        "argument is queries, a list of search texts. Each result has uuid and "
        "text."),
    "diary_query": (
        "diary_query reads the user's diary. Its argument mode is search, "
        "timeline or day. A search also takes query, one search text, and finds "
        "the entries about it. A timeline also takes date_from and date_to, "
        "dates written YYYY-MM-DD, both inclusive, and lists every entry in that "
        "range. A day also takes citation, the citation of one diary entry, and "
        "offset_days, a whole number of days, and lists every entry on the day "
        "that many days after that entry's date; 0 is the entry's own day. Each "
        "result has date, citation and text."),
    "kanban_query": (
        "kanban_query finds the kanban tasks, boards and folders whose name "
        "matches its argument query, one search text. Each result has kind, "
        "uuid and name."),
    "kanban_read": (
        "kanban_read reads one task by its argument task_uuid, or one board by "
        "its argument board_uuid. A task's result has name, column, board and "
        "description; a board's has name, columns and tasks."),
    "python_run": (
        "python_run works something out with a small Python program: "
        "arithmetic, unit conversions, dates. Its argument is description, in "
        "plain words what to compute, every input value written out, and what "
        "to print; the program is written from it. The program has no web "
        "access and no files. Its result has output, what the program printed."),
}

ARG_HELP = {
    "queries": "a list of search texts",
    "query": "a search text",
    "date_from": "a date written YYYY-MM-DD",
    "date_to": "a date written YYYY-MM-DD",
    "task_uuid": "a task's uuid",
    "citation": "a diary entry's citation",
    "board_uuid": "a board's uuid",
    "description": "what to compute, in plain words",
}

PLAN_SYSTEM = (
    "You plan the reads that answer the user's request. The reads you can "
    "use:\n\n{operations}\n\n"
    "Answer with a JSON object with one key, steps: the reads to run, in "
    "order, at most {reads}. Each step is an object with the keys id, "
    "action, args and expect. id names the step. action is one of the reads. "
    "args holds the read's arguments. An argument you can write now is "
    "written as its value. An argument whose value comes from an earlier "
    "step's results is written, in its own place in args, as an object with "
    "the key from, the id of that earlier step, and the key field, the result "
    "field to copy; field is left out when the value has to be worked out "
    "from those results rather than copied. A search text holds only the "
    "words to look for; a value that depends on an earlier step's results is "
    "always a reference. expect says what the step will return."
)

AREA_TEXT = {
    "memory": "memory: the important details and notes the user has had stored.",
    "diary": "diary: the user's personal diary of what happened, day by day.",
    "kanban": "kanban: the boards and tasks that organise the user's work.",
    # Math first, and no language named: "a small Python program" drew a 5 for
    # a request about TODO/FIXME markers in code, and a 3 for a unit conversion.
    "python": ("python: calculations worked out exactly by a small program: "
               "arithmetic, unit conversions, date arithmetic. It has no web "
               "access and no files."),
}
AREAS_SYSTEM = (
    "You decide which areas the user's request is relevant to, before "
    "anything is planned. The areas:\n\n{areas}\n\n"
    "Answer with a JSON object with the keys reasoning and areas. reasoning "
    "says in prose what the request asks for and which areas it concerns. "
    "areas is an object with every area's name as a key and a score from 1 "
    "to 5 as its value, for how relevant the area is to the request: 1 is a "
    "strong negative (irrelevant), 2 a weak negative, 3 neutral, 4 a weak "
    "positive, 5 a strong positive (relevant)."
)
SCORES = (1, 2, 3, 4, 5)

REWRITE_SYSTEM = (
    "You restate the user's request so that it can be read on its own, "
    "before anything is planned. A request often leans on the conversation: "
    "it points back at an earlier message, or asks for something that was "
    "already done to be done again or done differently.\n\n"
    "Answer with a JSON object with the keys retry_score, clarity_score, "
    "about_user, about_assistant, about_other and cleaned_prompt, in that "
    "order. retry_score is a score from 1 to 5 for whether the "
    "request asks for something done earlier in the conversation to be done "
    "again: 1 is a strong negative (no sign of redoing anything), 2 a weak "
    "negative, 3 neutral, 4 a weak positive, 5 a strong positive (something "
    "done before has to be done again). clarity_score is a score from 1 to 5 "
    "for how clear it is what the user is talking about: 1 is a strong "
    "negative (vague, unclear what the request is about), 2 a weak negative, "
    "3 neutral, 4 a weak positive, 5 a strong positive (clear what the "
    "request is about). about_user, about_assistant and about_other are "
    "scores from 1 to 5 for who the request is about; each is scored on its "
    "own, and more than one can be high. about_user is whether the request "
    "is about the user themself: 1 is a strong negative (not about the "
    "user), 2 a weak negative, 3 neutral (maybe), 4 a weak positive, 5 a "
    "strong positive (it is about the user). about_assistant is whether the "
    "request is about you, the assistant: 1 is a strong negative (not about "
    "the assistant), 2 a weak negative, 3 neutral (maybe), 4 a weak "
    "positive, 5 a strong positive (it is about the assistant). about_other "
    "is whether the request is about someone other than the user and the "
    "assistant: 1 is a strong negative (not about someone else), 2 a weak "
    "negative, 3 neutral (maybe), 4 a weak positive, 5 a strong positive "
    "(it is about someone else). cleaned_prompt is the request written out as one "
    "unambiguous prompt, in the user's voice and in the language of the "
    "request. It names the subject the request leaves to the conversation. "
    "Where the request asks for a redo, cleaned_prompt does not say so: it "
    "describes the task that is to be carried out, with whatever the request "
    "changes about it. It adds nothing the user did not ask for, and it "
    "answers nothing. A request that already stands on its own is repeated "
    "as it is."
)
SCORE_KEYS = ("retry_score", "clarity_score",
              "about_user", "about_assistant", "about_other")
REWRITE_KEYS = (*SCORE_KEYS, "cleaned_prompt")
ABOUT_LINE = (
    " The object has one more key, about_people, after cleaned_prompt: "
    "which people the request is about, decided before "
    "their stored facts are searched. The section people lists every "
    "person the stored facts cover, one per line: an id, then who they "
    "are. about_people is the list of the ids of the people the request "
    "asks about. A person the request points at through a relation to the "
    "user is found through the lines of people. The list is empty when the "
    "request is about no person in people."
)
USER_PERSON_LINE = " The user is {person} in people; the request's first person is that person."
REWRITE_SCHEMA = {
    "type": "object",
    "properties": {
        **{key: {"type": "integer", "enum": list(SCORES)} for key in SCORE_KEYS},
        "cleaned_prompt": {"type": "string"},
    },
    "required": list(REWRITE_KEYS),
}
# An area scored this or lower is left out of the draft's prompt.
HIDDEN_SCORE = 1

DRAFT_SYSTEM = (
    "You think through how the user's request can be answered from the "
    "user's stored data, before the reads are planned. The reads you can "
    "use:\n\n{operations}\n\n"
    "Answer with a JSON object with the keys actions and expected, each a "
    "string of prose. actions says the reads to take and in what order; "
    "their exact arguments are not needed. expected says what those reads "
    "should return and how that answers the request."
)
DRAFT_KEYS = ("actions", "expected")
DRAFT_SCHEMA = {
    "type": "object",
    "properties": {key: {"type": "string"} for key in DRAFT_KEYS},
    "required": list(DRAFT_KEYS),
}
DRAFT_LINE = " The section plan_draft is a draft of the plan in prose; turn it into steps."

REVISION_LINE = (
    "\n\nPart of the plan has run. Write the steps that replace the rest of "
    "it. Their arguments may come from the steps that ran, and their ids must differ "
    "from those steps' ids."
)

RESOLVE_SYSTEM = (
    "You fill in the arguments of the next read in a plan. Answer with a JSON "
    "object with the keys {keys}. {meanings}"
)

ANSWER_SYSTEM = (
    "You answer the user's request from the results of the reads that were "
    "run. Answer with a JSON object with the keys status and text. status is "
    "answered when the results hold what the request asks, and missing when "
    "they do not. text is the answer to the user, stated from the results "
    "only, {language}."
)
# Where the answer's language comes from: the request itself, or the tag a
# language classifier decided for the reply.
REQUEST_LANGUAGE = "in the language the request is written in"
TAGGED_LANGUAGE = (
    "written in the language with the BCP 47 tag {tag}, whatever language "
    "the results are written in")

TIME_LINE = "The user's local time now: {now}"

# Said when the request is sent as a message of its own (PlanRequest.turns):
# where it went, and how to read what stands before it.
REQUEST_TURN_LINE = (
    "The request is not a section of the first message. That message holds "
    "the context the request is read in; you acknowledged it, and the request "
    "follows as a user message of its own, {wording}.")
REQUEST_AS_WRITTEN = "in the user's own words"
# After the rewrite call: the request message is its cleaned_prompt.
REQUEST_RESTATED = ("restated from the user's words and the conversation so "
                    "that it can be read on its own")

# Added when the conversation's latest exchange stands between the
# acknowledgement and the request.
EXCHANGE_LINE = (
    "Between your acknowledgement and the request, the conversation's latest "
    "exchange is repeated as turns of its own: the user's previous message, "
    "then your reply to it. They are already answered, and they are where a "
    "request too short to name its subject takes it from.")

PERSONA_LINE = "\n\nWrite text in the voice of this persona:\n{persona}"

REPAIR_LINE = (
    "That plan can't run: {problems}. Write the whole plan again. An argument "
    "that comes from an earlier step's results is an object with from and "
    "field, written in that argument's own place in args."
)
ANSWER_AGAIN_LINE = (
    "That answer leaves out these results of the reads that used an earlier "
    "result:\n{results}\nAnswer again. text covers each of them that the "
    "request asks about, and leaves out the rest."
)


# --- schemas -----------------------------------------------------------------

DATE_SCHEMA = {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"}
UUID_SCHEMA = {"type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
                                           "[0-9a-f]{4}-[0-9a-f]{12}$"}
CITATION_SCHEMA = {"type": "string", "pattern": "^diary:[0-9a-f-]{36}:[0-9]+-[0-9]+$"}
ARG_FORMS: list[tuple[str, dict[str, dict]]] = [
    ("memory_query", {"queries": {"type": "array", "items": {"type": "string"}}}),
    ("diary_query", {"mode": {"type": "string", "enum": ["search"]},
                     "query": {"type": "string"}}),
    ("diary_query", {"mode": {"type": "string", "enum": ["timeline"]},
                     "date_from": DATE_SCHEMA, "date_to": DATE_SCHEMA}),
    ("diary_query", {"mode": {"type": "string", "enum": ["day"]},
                     "citation": CITATION_SCHEMA, "offset_days": {"type": "integer"}}),
    ("kanban_query", {"query": {"type": "string"}}),
    ("kanban_read", {"task_uuid": UUID_SCHEMA}),
    ("kanban_read", {"board_uuid": UUID_SCHEMA}),
    ("python_run", {"description": {"type": "string"}}),
]
REFERENCE_SCHEMA = {
    "type": "object",
    "properties": {"from": {"type": "string"}, "field": {"type": "string"}},
    "required": ["from"], "additionalProperties": False,
}
# A plan can't know a uuid or a citation it hasn't read, so in a plan those
# arguments are always a reference to the step that read them. A mode and a
# day offset are always written. On gemma4 a reference gets written only when
# the schema allows nothing else (the screening's runs 4, 5 and 8).
REFERENCE_ONLY = {"task_uuid", "board_uuid", "citation"}
LITERAL_ONLY = {"mode", "offset_days"}


def _args_schema(args: dict[str, dict]) -> dict:
    def one(name: str, schema: dict) -> dict:
        if name in LITERAL_ONLY:
            return schema
        if name in REFERENCE_ONLY:
            return REFERENCE_SCHEMA
        return {"anyOf": [schema, REFERENCE_SCHEMA]}
    props = {name: one(name, schema) for name, schema in args.items()}
    return {"type": "object", "properties": props, "required": list(args),
            "additionalProperties": False}


def plan_schema(reads: tuple[str, ...]) -> dict:
    """The plan's JSON schema, with a step form per offered read form."""
    return {
        "type": "object",
        "properties": {"steps": {"type": "array", "items": {"anyOf": [
            {"type": "object",
             "properties": {"id": {"type": "string"},
                            "action": {"type": "string", "enum": [action]},
                            "args": _args_schema(args),
                            "expect": {"type": "string"}},
             "required": ["id", "action", "args", "expect"], "additionalProperties": False}
            for action, args in ARG_FORMS if action in reads]}}},
        "required": ["steps"],
    }


ANSWER_SCHEMA = {
    "type": "object",
    "properties": {"status": {"type": "string", "enum": ["answered", "missing"]},
                   "text": {"type": "string"}},
    "required": ["status", "text"],
}


# --- rendering ---------------------------------------------------------------

def render_items(items: list[dict] | None, error: str | None = None) -> str:
    if error is not None:
        return f"failed: {error}"
    if not items:
        return "(no results)"
    return "\n".join(f"{i}. {json.dumps(item, ensure_ascii=False)}"
                     for i, item in enumerate(items, 1))


def render_reads(reads: list[dict]) -> str:
    return "\n\n".join(
        f"{r['step']}: {r['action']} {json.dumps(r['args'], ensure_ascii=False)}\n"
        + render_items(r.get("items"), r.get("error")) for r in reads) or "(no reads ran)"


# --- one run -----------------------------------------------------------------

class OperationError(Exception):
    """A read that ran and failed. Its message is the observation."""


class RunEnded(Exception):
    def __init__(self, outcome: str):
        super().__init__(outcome)
        self.outcome = outcome


class BindingFailure(Exception):
    pass


class World(Protocol):
    def read(self, step: str, action: str, args: dict, note: str) -> list[dict]:
        """Run one read and return its result items. Raises OperationError.
        `note` says how the step's arguments were filled, for the trace."""
        ...


# (kind, messages, schema) -> (the parsed JSON or None, the raw reply text).
# Raises RunEnded to end the run (a model that never answered).
Chat = Callable[[str, list[dict], dict], tuple[Any, str]]


@dataclass
class PlanRun:
    calls: list[dict] = field(default_factory=list)
    reads: list[dict] = field(default_factory=list)
    bindings: list[dict] = field(default_factory=list)
    validity: list[dict] = field(default_factory=list)
    rewrite: dict | None = None
    areas: dict | None = None
    draft: dict | None = None
    plan: dict | None = None
    revision: dict | None = None
    outcome: str = ""
    answer: str = ""


@dataclass
class PlanRequest:
    """What a run answers. `head` is the XML sections every call's user
    prompt starts with, already rendered, the request among them (the
    assistant's: the room background, the conversation history, the user's
    settings and expertise, then current_user_request); without one, the
    request alone. `turns` is the request sent the way the loop sends it,
    as messages after a call's user prompt: an assistant acknowledgement of
    that prompt, the conversation's latest exchange when there is one, then
    the request verbatim as a user message; the head then has no request
    section. `restated` says the request is the rewrite call's cleaned_prompt
    rather than the user's words. `people` is the people the stored facts
    cover, each an id and a line saying who they are, for the rewrite call to
    choose whose facts the request asks for; `user_person` is the user's id
    among them, or empty. `now` is the user's local date and time, rendered;
    `persona` is the persona text the answer speaks with; `language` is the
    BCP 47 tag the answer is written in, or empty for the request's own
    language."""
    request: str
    reads: tuple[str, ...]
    head: str = ""
    turns: tuple[dict[str, str], ...] = ()
    restated: bool = False
    people: tuple[tuple[str, str], ...] = ()
    user_person: str = ""
    persona: str = ""
    language: str = ""
    now: str = ""

    @property
    def operations(self) -> str:
        return operation_text(self.reads)

    @property
    def areas(self) -> tuple[str, ...]:
        """The areas with at least one read offered."""
        return tuple(a for a, reads in AREAS.items()
                     if any(r in self.reads for r in reads))

    def framed(self, *sections: str) -> str:
        """A call's user prompt: the head, then the call's own sections."""
        head = self.head or section("current_user_request", self.request)
        return "\n".join((head, *sections))

    def system(self, text: str) -> str:
        """A call's system prompt: where the request is when it is sent as a
        message of its own, then the user's local time, last."""
        if self.turns:
            wording = REQUEST_RESTATED if self.restated else REQUEST_AS_WRITTEN
            text = f"{text}\n\n{REQUEST_TURN_LINE.format(wording=wording)}"
            if len(self.turns) > 2:
                text = f"{text} {EXCHANGE_LINE}"
        return f"{text}\n\n{TIME_LINE.format(now=self.now)}" if self.now else text

    @property
    def rewritable(self) -> bool:
        """Whether a restated request can take the request's place: it is a
        message of its own, or the engine's own section. Not when the head
        carries it as a section already rendered."""
        return bool(self.turns) or not self.head

    def restate(self, text: str) -> PlanRequest:
        """This request with `text` in place of the user's words, for the
        calls after the rewrite: the last of the turns, or the request
        section. The turns before it stay."""
        turns = ((*self.turns[:-1], {"role": "user", "content": text})
                 if self.turns else ())
        return replace(self, request=text, turns=turns, restated=True)

    def messages(self, system: str, *sections: str) -> list[dict]:
        """A call's messages: the system prompt, the user prompt, then the
        turns that end in the request."""
        return [{"role": "system", "content": self.system(system)},
                {"role": "user", "content": self.framed(*sections)},
                *({"role": t["role"], "content": t["content"]} for t in self.turns)]


# (what was checked, the problems found) -> None. Called after code checks a
# plan, a binding or an answer, so a caller can show the verdict where it
# happened. Empty problems means the check passed.
Check = Callable[[str, list[str]], None]


class Budget:
    """The only way a run calls the model or reads. Both limits are checked
    before dispatch; every call and every dispatched read is recorded."""

    def __init__(self, run: PlanRun, world: World, chat: Chat,
                 on_check: Check | None = None):
        self.run, self.world, self.chat = run, world, chat
        self.on_check = on_check

    def checked(self, what: str, problems: list[str]) -> None:
        if self.on_check is not None:
            self.on_check(what, problems)

    def call(self, kind: str, messages: list[dict], schema: dict) -> Any:
        if len(self.run.calls) >= MAX_CALLS:
            raise RunEnded("budget exhausted")
        rec: dict[str, Any] = {"kind": kind}
        self.run.calls.append(rec)
        parsed, reply = self.chat(kind, messages, schema)
        rec["reply"] = reply
        return parsed

    def read(self, step: str, action: str, args: dict, note: str) -> list[dict] | None:
        if len(self.run.reads) >= MAX_READS:
            raise RunEnded("budget exhausted")
        rec: dict[str, Any] = {"step": step, "action": action, "args": args}
        try:
            rec["items"] = self.world.read(step, action, args, note)
        except OperationError as e:
            rec["error"] = str(e)
        self.run.reads.append(rec)
        return rec.get("items")


def section(tag: str, text: str) -> str:
    """One XML section of a user prompt, its text escaped so it can't close
    or forge a tag."""
    return f"<{tag}>{escape(text)}</{tag}>"


def operation_text(reads: Iterable[str]) -> str:
    offered = set(reads)
    return "\n".join(OPERATION_TEXT[r] for r in READS if r in offered)


def areas_messages(req: PlanRequest) -> list[dict]:
    areas = "\n".join(AREA_TEXT[a] for a in req.areas)
    return req.messages(AREAS_SYSTEM.format(areas=areas))


def rewrite_schema(req: PlanRequest) -> dict:
    """The rewrite's object: the scores, then the prompt; with people to
    choose from, `about_people` last."""
    if not req.people:
        return REWRITE_SCHEMA
    people = {"type": "array",
              "items": {"type": "string", "enum": [p for p, _ in req.people]}}
    properties = REWRITE_SCHEMA["properties"]
    keys = (*REWRITE_KEYS, "about_people")
    return {"type": "object",
            "properties": {key: properties.get(key, people) for key in keys},
            "required": list(keys)}


def rewrite_messages(req: PlanRequest) -> list[dict]:
    if not req.people:
        return req.messages(REWRITE_SYSTEM)
    system = REWRITE_SYSTEM + ABOUT_LINE
    if any(p == req.user_person for p, _ in req.people):
        system += USER_PERSON_LINE.format(person=req.user_person)
    people = "\n".join(f"{p}: {who}" if who else p for p, who in req.people)
    return req.messages(system, section("people", people))


def rewrite_problems(reply: Any, people: tuple[str, ...] = ()) -> list[str]:
    """Why the rewrite can't be used; empty when it can. `people` is the ids
    `about_people` chooses from, when there are any."""
    if not isinstance(reply, dict):
        return ["the answer is not an object"]
    problems = [f"{key} is not a score from 1 to 5" for key in SCORE_KEYS
                if isinstance(reply.get(key), bool) or reply.get(key) not in SCORES]
    if not _text(reply.get("cleaned_prompt")):
        problems.append("cleaned_prompt is empty")
    if people:
        about = reply.get("about_people")
        if not isinstance(about, list):
            problems.append("about_people is not a list")
        else:
            problems += [f"about_people names {p!r}, which is not in people"
                         for p in about if p not in people]
    return problems


def areas_schema(areas: tuple[str, ...]) -> dict:
    return {
        "type": "object",
        "properties": {
            "reasoning": {"type": "string"},
            "areas": {"type": "object",
                      "properties": {a: {"type": "integer", "enum": list(SCORES)}
                                     for a in areas},
                      "required": list(areas), "additionalProperties": False}},
        "required": ["reasoning", "areas"],
    }


def areas_problems(reply: Any, areas: tuple[str, ...]) -> list[str]:
    """Why the area scores can't be used; empty when they can."""
    if not isinstance(reply, dict):
        return ["the answer is not an object"]
    scores = reply.get("areas")
    if not isinstance(scores, dict):
        return ["areas is missing or not an object"]
    return [f"{a} has no score from 1 to 5" for a in areas
            if isinstance(scores.get(a), bool) or scores.get(a) not in SCORES]


def shown_reads(req: PlanRequest, scores: dict | None) -> tuple[str, ...]:
    """The reads the draft is shown: those of the areas scored above
    HIDDEN_SCORE. Without usable scores, or when every area is scored that
    low, every offered read."""
    if scores is None:
        return req.reads
    kept = [a for a in req.areas if scores[a] > HIDDEN_SCORE]
    if not kept:
        return req.reads
    return tuple(r for r in req.reads
                 if any(r in AREAS[a] for a in kept))


def draft_messages(req: PlanRequest, reads: tuple[str, ...] | None = None) -> list[dict]:
    operations = operation_text(req.reads if reads is None else reads)
    return req.messages(DRAFT_SYSTEM.format(operations=operations))


def draft_problems(draft: Any) -> list[str]:
    """Why a draft can't be used; empty when it can."""
    if not isinstance(draft, dict):
        return ["the answer is not an object"]
    return [f"{key} is missing or empty" for key in DRAFT_KEYS
            if not isinstance(draft.get(key), str) or not draft[key].strip()]


def render_draft(draft: dict) -> str:
    return "\n".join(f"{key}: {' '.join(draft[key].split())}" for key in DRAFT_KEYS)


def plan_messages(req: PlanRequest, draft: dict | None = None) -> list[dict]:
    system = PLAN_SYSTEM.format(operations=req.operations, reads=MAX_READS)
    if draft is None:
        return req.messages(system)
    return req.messages(system + DRAFT_LINE, section("plan_draft", render_draft(draft)))


def revision_messages(req: PlanRequest, steps: list[dict], reads: list[dict],
                      trigger: str, reads_left: int) -> list[dict]:
    system = PLAN_SYSTEM.format(operations=req.operations, reads=reads_left) + REVISION_LINE
    return req.messages(system,
                        section("plan", json.dumps(steps, ensure_ascii=False)),
                        section("read_results", render_reads(reads)),
                        section("why_the_rest_is_replaced", trigger))


def resolution_messages(req: PlanRequest, steps: list[dict], step: dict,
                        choose: dict[str, list], derive: list[tuple[str, str]],
                        results: dict[str, list]) -> tuple[list[dict], dict]:
    """The one resolution call for a step: a numbered choice per source that
    returned several items, and a value per argument bound with no field."""
    props: dict[str, Any] = {}
    meanings = []
    for source in choose:
        key = f"{source}_item"
        props[key] = {"type": "integer", "minimum": 1, "maximum": len(results[source])}
        meanings.append(f"{key} is the number of the result of {source} that "
                        "the request is about.")
    for name, source in derive:
        props[name] = ({"type": "array", "items": {"type": "string"}}
                       if name == "queries" else {"type": "string"})
        meanings.append(f"{name} is {ARG_HELP.get(name, name)}, worked out from "
                        f"the results of {source}.")
    keys = list(props)
    system = RESOLVE_SYSTEM.format(
        keys=", ".join(keys[:-1]) + (" and " if len(keys) > 1 else "") + keys[-1],
        meanings=" ".join(meanings))
    sources = sorted(set(choose) | {s for _, s in derive})
    schema = {"type": "object", "properties": props, "required": keys}
    return req.messages(
        system,
        section("plan", json.dumps(steps, ensure_ascii=False)),
        section("next_step", json.dumps(step, ensure_ascii=False)),
        section("results_it_takes_arguments_from",
                "\n\n".join(f"{s}:\n{render_items(results[s])}" for s in sources))), schema


def answer_messages(req: PlanRequest, reads: list[dict]) -> list[dict]:
    language = (TAGGED_LANGUAGE.format(tag=req.language) if req.language
                else REQUEST_LANGUAGE)
    system = (ANSWER_SYSTEM.format(language=language)
              + (PERSONA_LINE.format(persona=req.persona) if req.persona else ""))
    return req.messages(system, section("read_results", render_reads(reads)))


def _valid_plan(budget: Budget, run: PlanRun, req: PlanRequest, kind: str,
                messages: list[dict], completed: dict[str, str],
                reads_left: int) -> dict | None:
    """A plan or revision that passes the validator, after at most one repair."""
    schema = plan_schema(req.reads)
    ran = {read_key(r["action"], r["args"]) for r in run.reads}
    plan = budget.call(kind, messages, schema)
    problems = plan_problems(plan, req.reads, completed, reads_left, ran)
    run.validity.append({"kind": kind, "problems": problems})
    budget.checked(kind, problems)
    if not problems:
        return plan
    messages = messages + [
        {"role": "assistant", "content": run.calls[-1]["reply"]},
        {"role": "user", "content": REPAIR_LINE.format(problems="; ".join(problems))}]
    plan = budget.call(f"{kind}_repair", messages, schema)
    problems = plan_problems(plan, req.reads, completed, reads_left, ran)
    run.validity.append({"kind": f"{kind}_repair", "problems": problems})
    budget.checked(f"{kind}_repair", problems)
    return None if problems else plan


def resolve(budget: Budget, run: PlanRun, req: PlanRequest, shown: list[dict],
            shown_step: dict, step: dict,
            results: dict[str, list | None]) -> tuple[dict, list[str]]:
    """The step's arguments with every reference filled in, and a note per
    argument saying how. Code copies from a source with exactly one item;
    everything else is settled by one resolution call for the whole step.
    Raises BindingFailure."""
    args = dict(step.get("args") or {})
    notes = [f"{name} written" for name in args]
    taken: dict[str, list[dict]] = {}  # source -> its items, never empty
    choose: dict[str, list[tuple[str, str]]] = {}
    derive: list[tuple[str, str]] = []
    for name, src in (step.get("bind") or {}).items():
        source, fld = src["step"], src.get("field")
        items = results.get(source)
        if not items:
            raise BindingFailure(f"{source} returned nothing to take {name} from")
        taken[source] = items
        if fld is None:
            derive.append((name, source))
        elif len(items) == 1:
            args[name] = items[0].get(fld)
            notes.append(f"{name} copied from {source}'s {fld}")
            run.bindings.append({"step": step["id"], "argument": name, "kind": "copy",
                                 "source": source})
        else:
            choose.setdefault(source, []).append((name, fld))
    if choose or derive:
        messages, schema = resolution_messages(req, shown, shown_step, choose,
                                               derive, taken)
        reply = budget.call("resolve", messages, schema)
        if not isinstance(reply, dict):
            raise BindingFailure("the resolution answer is not a JSON object")
        for source, pairs in choose.items():
            n, items = reply.get(f"{source}_item"), taken[source]
            if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= len(items):
                raise BindingFailure(f"{source}_item is not the number of one of "
                                     f"{source}'s {len(items)} results")
            for name, fld in pairs:
                args[name] = items[n - 1].get(fld)
                notes.append(f"{name} chosen from {source}'s result {n} of "
                             f"{len(items)}, its {fld}")
                run.bindings.append({"step": step["id"], "argument": name,
                                     "kind": "choose", "source": source, "item": n})
        for name, source in derive:
            args[name] = reply.get(name)
            notes.append(f"{name} worked out from {source}")
            run.bindings.append({"step": step["id"], "argument": name, "kind": "derive",
                                 "source": source})
    problems = argument_problems(f"step {step['id']}", step["action"], args)
    if problems:
        raise BindingFailure("; ".join(problems))
    return args, notes


def execute(budget: Budget, run: PlanRun, req: PlanRequest, shown: list[dict],
            results: dict[str, list | None], completed: dict[str, str]) -> str | None:
    """Run the steps in order. `shown` is the plan as the model wrote it; the
    executor runs its normalized form. Returns the revision trigger, or None
    when every step ran. A binding failure costs no read; a failed read
    counts, and its error stays among the results."""
    steps = [normalize_step(s) for s in shown]
    for i, step in enumerate(steps):
        try:
            args, notes = resolve(budget, run, req, shown, shown[i], step, results)
        except BindingFailure as e:
            budget.checked("binding", [f"step {step['id']}: {e}"])
            return f"step {step['id']} could not get its arguments: {e}"
        expect = shown[i].get("expect") if isinstance(shown[i], dict) else None
        note = f"plan step {step['id']}" + (f", expecting {expect}" if expect else "") \
            + "; " + ", ".join(notes)
        items = budget.read(step["id"], step["action"], args, note)
        completed[step["id"]] = step["action"]
        results[step["id"]] = items
        if items is None:
            return f"step {step['id']} failed: {run.reads[-1]['error']}"
    return None


def revise(budget: Budget, run: PlanRun, req: PlanRequest, steps: list[dict],
           results: dict[str, list | None], completed: dict[str, str], trigger: str) -> None:
    """The one revision: steps that replace everything not yet run."""
    reads_left = MAX_READS - len(run.reads)
    run.revision = {"trigger": trigger}
    if reads_left <= 0:
        run.revision["skipped"] = "no reads left"
        return
    messages = revision_messages(req, steps, run.reads, trigger, reads_left)
    plan = _valid_plan(budget, run, req, "revise", messages, dict(completed), reads_left)
    run.revision["valid"] = plan is not None
    if plan is None:
        return
    run.revision["steps"] = plan["steps"]
    run.revision["after"] = execute(budget, run, req, plan["steps"], results, completed)


def run_plan(req: PlanRequest, world: World, chat: Chat,
             on_check: Check | None = None) -> PlanRun:
    """One plan-mode run. `outcome` is answered, missing, invalid plan,
    invalid answer, budget exhausted or a RunEnded outcome from `chat`."""
    run = PlanRun()
    budget = Budget(run, world, chat, on_check)
    try:
        run.rewrite = _rewrite(budget, req)
        if run.rewrite is not None:
            req = req.restate(run.rewrite["cleaned_prompt"])
        # Whose facts the reads are scoped to: decided once, before any read.
        scope = getattr(world, "about", None)
        if scope is not None:
            scope(run.rewrite["about_people"] if run.rewrite is not None else ())
        run.areas = _areas(budget, req)
        run.draft = _draft(budget, req, shown_reads(req, run.areas))
        run.plan = _valid_plan(budget, run, req, "plan", plan_messages(req, run.draft),
                               {}, MAX_READS)
        if run.plan is None:
            run.outcome = "invalid plan"
            return run
        steps = run.plan["steps"]
        results: dict[str, list | None] = {}
        completed: dict[str, str] = {}
        trigger = execute(budget, run, req, steps, results, completed)
        if trigger:
            revise(budget, run, req, steps, results, completed, trigger)
        status, text = _answer(budget, req, run)
        if status == "missing" and run.revision is None:
            revise(budget, run, req, steps, results, completed,
                   f"the answer reports something missing: {text}")
            status, text = _answer(budget, req, run)
        run.answer, run.outcome = text, status
    except RunEnded as e:
        run.outcome = e.outcome
    return run


def _rewrite(budget: Budget, req: PlanRequest) -> dict | None:
    """The request's two scores and its cleaned_prompt, or None when the
    rewrite can't be used or has no place to go: the run then answers the
    request as written."""
    if not req.rewritable:
        return None
    people = tuple(p for p, _ in req.people)
    reply = budget.call("rewrite", rewrite_messages(req), rewrite_schema(req))
    problems = rewrite_problems(reply, people)
    budget.checked("rewrite", problems)
    if problems:
        return None
    return {**{key: reply[key] for key in REWRITE_KEYS},
            "cleaned_prompt": reply["cleaned_prompt"].strip(),
            "about_people": (tuple(dict.fromkeys(reply["about_people"]))
                             if people else ())}


def _areas(budget: Budget, req: PlanRequest) -> dict | None:
    """{area: score} for every offered area, or None when the scores can't
    be used: the draft is then shown every read."""
    reply = budget.call("areas", areas_messages(req), areas_schema(req.areas))
    problems = areas_problems(reply, req.areas)
    budget.checked("areas", problems)
    return None if problems else {a: reply["areas"][a] for a in req.areas}


def _draft(budget: Budget, req: PlanRequest, reads: tuple[str, ...]) -> dict | None:
    """The prose draft, or None when it can't be used: the plan is then
    made from the request alone."""
    draft = budget.call("draft", draft_messages(req, reads), DRAFT_SCHEMA)
    problems = draft_problems(draft)
    budget.checked("draft", problems)
    return None if problems else {key: draft[key] for key in DRAFT_KEYS}


def _answer(budget: Budget, req: PlanRequest, run: PlanRun) -> tuple[str, str]:
    messages = answer_messages(req, run.reads)
    reply = budget.call("answer", messages, ANSWER_SCHEMA)
    if not isinstance(reply, dict) or reply.get("status") not in ("answered", "missing"):
        return "invalid answer", run.calls[-1].get("reply", "")
    status, text = reply["status"], str(reply.get("text", ""))
    left_out = uncovered_results(run, text) if status == "answered" else []
    if not left_out:
        return status, text
    budget.checked("coverage", [f"leaves out: {t}" for t in left_out])
    note = ANSWER_AGAIN_LINE.format(results="\n".join(f"- {t}" for t in left_out))
    again = budget.call("answer_again", messages + [
        {"role": "assistant", "content": run.calls[-1]["reply"]},
        {"role": "user", "content": note}], ANSWER_SCHEMA)
    if not isinstance(again, dict) or again.get("status") not in ("answered", "missing"):
        return status, text
    return again["status"], str(again.get("text", ""))


# --- the answer's coverage check ---------------------------------------------

STOPWORDS = frozenset("""
a an and the of on in at to for from by with about into what which who whom
when where why how did do does done i me my mine you your it its is was were
be been am are this that these those there then than else day days task tasks
board boards show tell write wrote written something anything
""".split())


def _stem(word: str) -> str:
    for suffix, keep in (("ing", 4), ("ed", 3)):
        if word.endswith(suffix) and len(word) - len(suffix) >= keep:
            return word[: -len(suffix)]
    if word.endswith("oes") and len(word) > 4:
        return word[:-2]
    if word.endswith(("shes", "ches", "xes", "sses")):
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    return word


def stems(text: str) -> set[str]:
    words = re.findall(r"\w+(?:-\w+)*", text.lower())
    return {_stem(w) for w in words if w not in STOPWORDS and len(w) > 1}


def uncovered_results(run: PlanRun, text: str) -> list[str]:
    """The results of the reads the plan aimed at an earlier result (steps
    with a reference) that the answer text leaves out. A result counts as
    covered when at least half of its words appear in the answer."""
    aimed = {b["step"] for b in run.bindings}
    said = stems(text)
    left_out = []
    for r in run.reads:
        if r["step"] not in aimed:
            continue
        for item in r.get("items") or []:
            words = stems(str(item.get("text", "")))
            if words and len(words & said) * 2 < len(words):
                left_out.append(str(item["text"]))
    return left_out
