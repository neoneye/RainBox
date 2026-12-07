"""Opt-in benchmark: a flat plan of reads against a step-by-step decide loop.

The screening experiment in notes/proposals/2026-12-06-flat-plan-vs-react.md.
Both arms run the same model against the same synthetic fixture world
(benchmarks/fixtures/flat_plan_cases.json) with the same budget of reads and
model calls:

- **loop**: one decide call per step, `{reason, action, args}`, until `reply`;
- **plan**: one plan call (repaired once), bindings resolved by code or by one
  resolution call per step, at most one revision, and an answer call.

It cannot be a unit test: the plans and answers depend on the model. It is
run deliberately, against a local Ollama server:

    python -m benchmarks.flat_plan --out <dir> --dry-run
    python -m benchmarks.flat_plan --out <dir>
    python -m benchmarks.flat_plan --out <dir> --cases 1,4a --first-sample 3
    python -m benchmarks.flat_plan --out <dir> --decide

`--dry-run` prints each case's first loop and plan prompts and calls no
model. A run writes `run-<stamp>.json` (every call, read, binding and
timing), `review-<stamp>.md` (the answers, shuffled, arm hidden) and
`verdicts-<stamp>.json`, a template the reviewer fills in from the rubric.
`--decide` reads every run and verdict file in `--out` and prints the
outcome. Repeated samples (`--first-sample 3`) join the earlier ones.

Rests only between runs: before a run, if the calls since the last rest plus
a run's worst case would exceed `--burst`, it sleeps `--cooldown` seconds,
because the operator's machine overheats on longer bursts. Touches no
database. Refuses `:cloud` models and non-loopback servers, since a local
server relays `:cloud` names to a remote one.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

from llm.activity_metrics import cached_tokens_estimate

DEFAULT_URL = "http://localhost:11434"
DEFAULT_MODEL = "gemma4:e4b-mlx"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
CASES_PATH = Path(__file__).parent / "fixtures" / "flat_plan_cases.json"

MAX_READS = 5
MAX_CALLS = 7
CALL_TIMEOUT_S = 120
NUM_PREDICT = 1024
TEMPERATURE = 0.2
# Only a run that ended with an answer has a wall time worth comparing.
TIMED = ("answered", "missing")


# --- plan validation (pure) -------------------------------------------------

READS = ("memory_query", "diary_query", "kanban_query", "kanban_read")
# Fields of one result item, per operation. A binding names one of these.
RESULT_FIELDS = {
    "memory_query": {"path", "text"},
    "diary_query": {"date", "citation", "text"},
    "kanban_query": {"kind", "uuid", "name"},
    "kanban_read": {"name", "column"},
}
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
    if mode == "day" and "date" in names and "citation" not in names:
        return {"mode": _text, "date": _iso_date, "offset_days": _offset}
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


def decision_problems(decision: Any) -> list[str]:
    """What is wrong with one loop decision. Empty means it can run."""
    if not isinstance(decision, dict) or not isinstance(decision.get("args"), dict):
        return ["the answer is not a JSON object with reason, action and args"]
    action, args = decision.get("action"), decision["args"]
    if action == "reply":
        problems = [] if _text(args.get("message")) else ["reply needs a message"]
        extra = sorted(set(args) - {"message"})
        if extra:
            problems.append(f"reply has unknown arguments {', '.join(extra)}")
        return problems
    if action not in READS:
        return [f"{action!r} is not one of {', '.join(READS)}, reply"]
    return argument_problems(action, action, args)


# --- the fixture world (pure) -----------------------------------------------

STOPWORDS = frozenset("""
a an and the of on in at to for from by with about into what which who whom
when where why how did do does done i me my mine you your it its is was were
be been am are this that these those there then than else day days task tasks
board boards show tell write wrote written something anything
""".split())


class OperationError(Exception):
    """A read that ran and failed. Its message is the observation."""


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
    words = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower())
    return {_stem(w) for w in words if w not in STOPWORDS and len(w) > 1}


class World:
    """The synthetic memory, diary and kanban both arms read from."""

    def __init__(self, data: dict[str, Any]):
        self.memory = data["memory"]
        self.diary = data["diary"]
        self.boards = data["kanban"]["boards"]
        self.tasks = data["kanban"]["tasks"]

    def run(self, action: str, args: dict) -> list[dict]:
        problems = argument_problems(action, action, args)
        if problems:
            raise OperationError("; ".join(problems))
        if action == "memory_query":
            return self._ranked(self.memory, stems(" ".join(args["queries"])),
                                ("path", "text"))
        if action == "diary_query" and args["mode"] == "search":
            return self._ranked(self.diary, stems(args["query"]),
                                ("date", "citation", "text"), with_date=True)
        if action == "diary_query" and args["mode"] == "day":
            if "date" in args:
                base = args["date"]
            else:
                entry = next((e for e in self.diary if e["citation"] == args["citation"]), None)
                if entry is None:
                    raise OperationError("no diary entry has that citation")
                base = entry["date"]
            day = (date.fromisoformat(base) + timedelta(days=args["offset_days"])).isoformat()
            return [dict(e) for e in self.diary if e["date"] == day]
        if action == "diary_query":
            return [dict(e) for e in self.diary
                    if args["date_from"] <= e["date"] <= args["date_to"]]
        if action == "kanban_query":
            wanted = stems(args["query"])
            if not wanted:
                raise OperationError("the query has no words to match names by")
            hits = [{"kind": "board", "uuid": b["uuid"], "name": b["name"]}
                    for b in self.boards if wanted <= stems(b["name"])]
            hits += [{"kind": "task", "uuid": t["uuid"], "name": t["name"]}
                     for t in self.tasks if wanted <= stems(t["name"])]
            return hits
        uuid = args.get("task_uuid") or args.get("board_uuid")
        for t in self.tasks:
            if t["uuid"] == uuid:
                return [{"name": t["name"], "column": t["column"],
                         "board": t["board"], "comments": list(t["comments"])}]
        for b in self.boards:
            if b["uuid"] == uuid:
                return [{"name": b["name"], "columns": list(b["columns"]),
                         "tasks": [t["name"] for t in self.tasks
                                   if t["board"] == b["name"]]}]
        raise OperationError("no task or board has that uuid")

    @staticmethod
    def _ranked(rows: list[dict], wanted: set[str], keys: tuple[str, ...],
                with_date: bool = False) -> list[dict]:
        """Rows sharing at least one word with the query, most shared first,
        top 3. No shared word, no row. With `with_date` a row's date counts as
        one of its words, so a diary search for a date finds that day."""
        scored = [(len(wanted & stems(r["text"] + (" " + r["date"] if with_date else ""))), i, r)
                  for i, r in enumerate(rows)]
        scored = sorted((s for s in scored if s[0] > 0), key=lambda s: (-s[0], s[1]))
        return [{k: r[k] for k in keys} for _, _, r in scored[:3]]


def load_cases(path: Path = CASES_PATH) -> dict[str, Any]:
    return json.loads(path.read_text())


# --- prompts ------------------------------------------------------------------

OPERATIONS = (
    "memory_query searches the stored facts; it works nothing out. Its "
    "argument is queries, a list "
    "of search texts. Each result has path and text.\n"
    "diary_query reads the diary. Its argument mode is search, timeline or "
    "day. A search also takes query, one search text, and finds the entries "
    "whose text or date matches it. A timeline also takes date_from and "
    "date_to, dates written YYYY-MM-DD, both inclusive, and lists every entry "
    "in that range. A day also takes offset_days, a whole number of days, "
    "and either citation, the citation of one diary entry, or date, a date "
    "written YYYY-MM-DD; it lists every entry on the day that many days after "
    "that entry's date or that date, and 0 is that day itself. Each result "
    "has date, citation and text.\n"
    "kanban_query finds the kanban tasks and boards whose name contains all "
    "the words of its argument query, one search text. Each result has kind, "
    "uuid and name.\n"
    "kanban_read reads one task by its argument task_uuid, or one board by "
    "its argument board_uuid. A task's result has name, column and comments; "
    "a board's has name, columns and tasks."
)

ARG_HELP = {
    "queries": "a list of search texts",
    "query": "a search text",
    "date_from": "a date written YYYY-MM-DD",
    "date_to": "a date written YYYY-MM-DD",
    "task_uuid": "a task's uuid",
    "citation": "a diary entry's citation",
    "date": "a date written YYYY-MM-DD",
    "board_uuid": "a board's uuid",
}

LOOP_SYSTEM = (
    "You answer the user's request by running reads, one at a time, and then "
    "replying. The reads you can use:\n\n{operations}\n\n"
    "Answer with a JSON object with the keys reason, action and args. reason "
    "says why this is the next action. action is one of the reads, or reply. "
    "args holds the read's arguments; for reply, args has the one key "
    "message, the answer to the user, stated from the results only. You can "
    "run at most {reads} reads."
)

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
    "they do not. text is the answer to the user, stated from the results only."
)

REPAIR_LINE = (
    "That plan can't run: {problems}. Write the whole plan again. An argument "
    "that comes from an earlier step's results is an object with from and "
    "field, written in that argument's own place in args."
)
DECIDE_AGAIN_LINE = "That decision can't run: {problems}. Decide again."
ANSWER_AGAIN_LINE = (
    "That answer leaves out these results of the reads that used an earlier "
    "result:\n{results}\nAnswer again. text covers each of them that the "
    "request asks about, and leaves out the rest."
)

# The arguments of each operation, as JSON schema. Both arms' schemas are
# built from this, so argument names and types are enforced by structured
# output the same way in both. A diary search and a diary timeline are two
# forms of diary_query, and so is a diary day.
DATE_SCHEMA = {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"}
UUID_SCHEMA = {"type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
                                           "[0-9a-f]{4}-[0-9a-f]{12}$"}
CITATION_SCHEMA = {"type": "string", "pattern": "^diary:[0-9]{4}-[0-9]{2}-[0-9]{2}#[0-9]+$"}
ARG_FORMS: list[tuple[str, dict[str, dict]]] = [
    ("memory_query", {"queries": {"type": "array", "items": {"type": "string"}}}),
    ("diary_query", {"mode": {"type": "string", "enum": ["search"]},
                     "query": {"type": "string"}}),
    ("diary_query", {"mode": {"type": "string", "enum": ["timeline"]},
                     "date_from": DATE_SCHEMA, "date_to": DATE_SCHEMA}),
    ("diary_query", {"mode": {"type": "string", "enum": ["day"]},
                     "citation": CITATION_SCHEMA, "offset_days": {"type": "integer"}}),
    ("diary_query", {"mode": {"type": "string", "enum": ["day"]},
                     "date": DATE_SCHEMA, "offset_days": {"type": "integer"}}),
    ("kanban_query", {"query": {"type": "string"}}),
    ("kanban_read", {"task_uuid": UUID_SCHEMA}),
    ("kanban_read", {"board_uuid": UUID_SCHEMA}),
]
REFERENCE_SCHEMA = {
    "type": "object",
    "properties": {"from": {"type": "string"}, "field": {"type": "string"}},
    "required": ["from"], "additionalProperties": False,
}
# A plan can't know a uuid or a citation it hasn't read, so in a plan those
# arguments are always a reference to the step that read them. A mode, a day
# offset and a day's date are always written: a date from the request goes in
# date, and a date that depends on an earlier read goes through a citation.
REFERENCE_ONLY = {"task_uuid", "board_uuid", "citation"}
LITERAL_ONLY = {"mode", "offset_days", "date"}


def _args_schema(args: dict[str, dict], references: bool) -> dict:
    def one(name: str, schema: dict) -> dict:
        if not references or name in LITERAL_ONLY:
            return schema
        if name in REFERENCE_ONLY:
            return REFERENCE_SCHEMA
        return {"anyOf": [schema, REFERENCE_SCHEMA]}
    props = {name: one(name, schema) for name, schema in args.items()}
    return {"type": "object", "properties": props, "required": list(args),
            "additionalProperties": False}


DECISION_SCHEMA = {"anyOf": [
    *({"type": "object",
       "properties": {"reason": {"type": "string"},
                      "action": {"type": "string", "enum": [action]},
                      "args": _args_schema(args, references=False)},
       "required": ["reason", "action", "args"], "additionalProperties": False}
      for action, args in ARG_FORMS),
    {"type": "object",
     "properties": {"reason": {"type": "string"},
                    "action": {"type": "string", "enum": ["reply"]},
                    "args": {"type": "object", "properties": {"message": {"type": "string"}},
                             "required": ["message"], "additionalProperties": False}},
     "required": ["reason", "action", "args"], "additionalProperties": False},
]}
PLAN_SCHEMA = {
    "type": "object",
    "properties": {"steps": {"type": "array", "items": {"anyOf": [
        {"type": "object",
         "properties": {"id": {"type": "string"},
                        "action": {"type": "string", "enum": [action]},
                        "args": _args_schema(args, references=True),
                        "expect": {"type": "string"}},
         "required": ["id", "action", "args", "expect"], "additionalProperties": False}
        for action, args in ARG_FORMS]}}},
    "required": ["steps"],
}
ANSWER_SCHEMA = {
    "type": "object",
    "properties": {"status": {"type": "string", "enum": ["answered", "missing"]},
                   "text": {"type": "string"}},
    "required": ["status", "text"],
}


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


def loop_messages(request: str) -> list[dict]:
    return [{"role": "system", "content": LOOP_SYSTEM.format(
                operations=OPERATIONS, reads=MAX_READS)},
            {"role": "user", "content": request}]


def plan_messages(request: str) -> list[dict]:
    return [{"role": "system", "content": PLAN_SYSTEM.format(
                operations=OPERATIONS, reads=MAX_READS)},
            {"role": "user", "content": request}]


def revision_messages(request: str, steps: list[dict], reads: list[dict],
                      trigger: str, reads_left: int) -> list[dict]:
    system = PLAN_SYSTEM.format(operations=OPERATIONS, reads=reads_left) + REVISION_LINE
    user = (f"The plan:\n{json.dumps(steps, ensure_ascii=False)}\n\n"
            f"Results so far:\n{render_reads(reads)}\n\n"
            f"Why the rest is being replaced: {trigger}\n\n{request}")
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def resolution_messages(request: str, steps: list[dict], step: dict,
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
    user = (f"The plan:\n{json.dumps(steps, ensure_ascii=False)}\n\n"
            f"The next step:\n{json.dumps(step, ensure_ascii=False)}\n\n"
            "Results it takes arguments from:\n"
            + "\n\n".join(f"{s}:\n{render_items(results[s])}" for s in sources)
            + f"\n\n{request}")
    schema = {"type": "object", "properties": props, "required": keys}
    return [{"role": "system", "content": system}, {"role": "user", "content": user}], schema


def answer_messages(request: str, reads: list[dict]) -> list[dict]:
    return [{"role": "system", "content": ANSWER_SYSTEM},
            {"role": "user", "content": f"Results of the reads:\n{render_reads(reads)}\n\n{request}"}]


# --- one run ----------------------------------------------------------------

class CallTimeout(Exception):
    pass


class RunEnded(Exception):
    def __init__(self, outcome: str):
        super().__init__(outcome)
        self.outcome = outcome


class BindingFailure(Exception):
    pass


Chat = Callable[[list[dict], dict], tuple[str, dict]]


@dataclass
class Run:
    case: str
    arm: str
    sample: int
    calls: list[dict] = field(default_factory=list)
    reads: list[dict] = field(default_factory=list)
    bindings: list[dict] = field(default_factory=list)
    validity: list[dict] = field(default_factory=list)
    plan: dict | None = None
    revision: dict | None = None
    pointer: dict | None = None
    outcome: str = ""
    answer: str = ""
    wall_s: float | None = None

    @property
    def plan_valid_after_repair(self) -> bool | None:
        """None for the loop arm, and for a plan run that ended before its
        plan could be judged (a timeout during the plan call)."""
        if self.arm != "plan":
            return None
        if self.plan is None and self.outcome != "invalid plan":
            return None
        return self.plan is not None


class Budget:
    """The only way an arm calls the model or reads the world. Both limits
    are checked before dispatch; every call and every dispatched read is
    recorded, whatever it returns."""

    def __init__(self, run: Run, world: World, chat: Chat):
        self.run, self.world, self.chat = run, world, chat

    def call(self, kind: str, messages: list[dict], schema: dict) -> Any:
        if len(self.run.calls) >= MAX_CALLS:
            raise RunEnded("budget exhausted")
        rec: dict[str, Any] = {"kind": kind, "messages": messages}
        self.run.calls.append(rec)
        try:
            text, timing = self.chat(messages, schema)
        except CallTimeout:
            rec["error"] = "timeout"
            raise RunEnded("timeout")
        rec["reply"], rec["timing"] = text, timing
        try:
            return json.loads(text)
        except ValueError:
            rec["parse_error"] = True
            return None

    def read(self, step: str, action: str, args: dict, pending: list[str]) -> list[dict] | None:
        if len(self.run.reads) >= MAX_READS:
            raise RunEnded("budget exhausted")
        rec: dict[str, Any] = {"step": step, "action": action, "args": args,
                               "pending": pending}
        try:
            rec["items"] = self.world.run(action, args)
        except OperationError as e:
            rec["error"] = str(e)
        self.run.reads.append(rec)
        return rec.get("items")


def run_loop(case: dict, world: World, chat: Chat, sample: int) -> Run:
    run = Run(case["id"], "loop", sample)
    budget = Budget(run, world, chat)
    messages = loop_messages(case["request"])
    try:
        while True:
            decision = budget.call("decide", list(messages), DECISION_SCHEMA)
            messages.append({"role": "assistant", "content": run.calls[-1]["reply"]})
            problems = decision_problems(decision)
            if problems:
                messages.append({"role": "user", "content": DECIDE_AGAIN_LINE.format(
                    problems="; ".join(problems))})
                continue
            if decision["action"] == "reply":
                run.answer, run.outcome = decision["args"]["message"], "answered"
                break
            step = f"r{len(run.reads) + 1}"
            budget.read(step, decision["action"], decision["args"], [])
            r = run.reads[-1]
            messages.append({"role": "user", "content":
                             f"Results of {r['action']}:\n{render_items(r.get('items'), r.get('error'))}"})
    except RunEnded as e:
        run.outcome = e.outcome
    if case.get("pointer"):
        run.pointer = pointer_record(run, case["pointer"])
    return run


def _valid_plan(budget: Budget, run: Run, kind: str, messages: list[dict],
                completed: dict[str, str], reads_left: int) -> dict | None:
    """A plan or revision that passes the validator, after at most one repair."""
    plan = budget.call(kind, messages, PLAN_SCHEMA)
    problems = plan_problems(plan, completed, reads_left)
    run.validity.append({"kind": kind, "problems": problems})
    if not problems:
        return plan
    messages = messages + [
        {"role": "assistant", "content": run.calls[-1]["reply"]},
        {"role": "user", "content": REPAIR_LINE.format(problems="; ".join(problems))}]
    plan = budget.call(f"{kind}_repair", messages, PLAN_SCHEMA)
    problems = plan_problems(plan, completed, reads_left)
    run.validity.append({"kind": f"{kind}_repair", "problems": problems})
    return None if problems else plan


def resolve(budget: Budget, run: Run, request: str, shown: list[dict], shown_step: dict,
            step: dict, results: dict[str, list | None]) -> dict:
    """The step's arguments with every binding filled in. Code copies from a
    source with exactly one item; everything else is settled by one
    resolution call for the whole step. Raises BindingFailure."""
    args = dict(step.get("args") or {})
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
            run.bindings.append({"step": step["id"], "argument": name, "kind": "copy",
                                 "source": source, "call": None})
        else:
            choose.setdefault(source, []).append((name, fld))
    if choose or derive:
        messages, schema = resolution_messages(request, shown, shown_step, choose,
                                               derive, taken)
        reply = budget.call("resolve", messages, schema)
        call = len(run.calls) - 1
        if not isinstance(reply, dict):
            raise BindingFailure("the resolution answer is not a JSON object")
        for source, pairs in choose.items():
            n, items = reply.get(f"{source}_item"), taken[source]
            if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= len(items):
                raise BindingFailure(f"{source}_item is not the number of one of "
                                     f"{source}'s {len(items)} results")
            for name, fld in pairs:
                args[name] = items[n - 1].get(fld)
                run.bindings.append({"step": step["id"], "argument": name, "kind": "choose",
                                     "source": source, "call": call, "item": n})
        for name, source in derive:
            args[name] = reply.get(name)
            run.bindings.append({"step": step["id"], "argument": name, "kind": "derive",
                                 "source": source, "call": call})
    problems = argument_problems(f"step {step['id']}", step["action"], args)
    if problems:
        raise BindingFailure("; ".join(problems))
    return args


def execute(budget: Budget, run: Run, request: str, shown: list[dict],
            results: dict[str, list | None], completed: dict[str, str]) -> str | None:
    """Run the steps in order. `shown` is the plan as the model wrote it; the
    executor runs its normalized form. Returns the revision trigger, or None
    when every step ran. A binding failure costs no read; a failed read counts
    and its error stays among the observations."""
    steps = [normalize_step(s) for s in shown]
    for i, step in enumerate(steps):
        pending = [s["action"] for s in steps[i + 1:]]
        try:
            args = resolve(budget, run, request, shown, shown[i], step, results)
        except BindingFailure as e:
            return f"step {step['id']} could not get its arguments: {e}"
        items = budget.read(step["id"], step["action"], args, pending)
        completed[step["id"]] = step["action"]
        results[step["id"]] = items
        if items is None:
            return f"step {step['id']} failed: {run.reads[-1]['error']}"
    return None


def revise(budget: Budget, run: Run, request: str, steps: list[dict],
           results: dict[str, list | None], completed: dict[str, str], trigger: str) -> None:
    """The one revision: steps that replace everything not yet run."""
    reads_left = MAX_READS - len(run.reads)
    run.revision = {"trigger": trigger}
    if reads_left <= 0:
        run.revision["skipped"] = "no reads left"
        return
    messages = revision_messages(request, steps, run.reads, trigger, reads_left)
    plan = _valid_plan(budget, run, "revise", messages, dict(completed), reads_left)
    run.revision["valid"] = plan is not None
    if plan is None:
        return
    new = plan["steps"]
    done = {(r["action"], json.dumps(r["args"], sort_keys=True)) for r in run.reads}
    run.revision["steps"] = new
    run.revision["repeated_reads"] = sum(
        1 for s in map(normalize_step, new) if not s.get("bind")
        and (s["action"], json.dumps(s.get("args") or {}, sort_keys=True)) in done)
    run.revision["after"] = execute(budget, run, request, new, results, completed)


def run_plan(case: dict, world: World, chat: Chat, sample: int) -> Run:
    run = Run(case["id"], "plan", sample)
    budget = Budget(run, world, chat)
    request = case["request"]
    try:
        run.plan = _valid_plan(budget, run, "plan", plan_messages(request), {}, MAX_READS)
        if run.plan is None:
            run.outcome = "invalid plan"
            return run
        steps = run.plan["steps"]
        results: dict[str, list | None] = {}
        completed: dict[str, str] = {}
        trigger = execute(budget, run, request, steps, results, completed)
        if trigger:
            revise(budget, run, request, steps, results, completed, trigger)
        status, text = _answer(budget, request, run)
        if status == "missing" and run.revision is None:
            revise(budget, run, request, steps, results, completed,
                   f"the answer reports something missing: {text}")
            status, text = _answer(budget, request, run)
        run.answer, run.outcome = text, status
    except RunEnded as e:
        run.outcome = e.outcome
    finally:
        if case.get("pointer"):
            run.pointer = pointer_record(run, case["pointer"])
    return run


def _answer(budget: Budget, request: str, run: Run) -> tuple[str, str]:
    messages = answer_messages(request, run.reads)
    reply = budget.call("answer", messages, ANSWER_SCHEMA)
    if not isinstance(reply, dict) or reply.get("status") not in ("answered", "missing"):
        return "invalid answer", run.calls[-1].get("reply", "")
    status, text = reply["status"], str(reply.get("text", ""))
    left_out = uncovered_results(run, text) if status == "answered" else []
    if not left_out:
        return status, text
    note = ANSWER_AGAIN_LINE.format(results="\n".join(f"- {t}" for t in left_out))
    again = budget.call("answer_again", messages + [
        {"role": "assistant", "content": run.calls[-1]["reply"]},
        {"role": "user", "content": note}], ANSWER_SCHEMA)
    if not isinstance(again, dict) or again.get("status") not in ("answered", "missing"):
        return status, text
    return again["status"], str(again.get("text", ""))


def uncovered_results(run: Run, text: str) -> list[str]:
    """The results of the reads the plan aimed at an earlier result (steps
    with a binding) that the answer text leaves out. A result counts as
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


ARMS: dict[str, Callable[[dict, World, Chat, int], Run]] = {"loop": run_loop, "plan": run_plan}


# --- mechanism records and the decision (pure) --------------------------------

def pointer_record(run: Run, pointer: dict) -> dict:
    """Case 3: did the pointer arrive, and did it arrive before any kanban read
    was run or planned? Only then is recovery exercised."""
    for r in run.reads:
        if r["action"].startswith("kanban"):
            return {"received": False, "exercised": False}
        if pointer["text"] in json.dumps(r.get("items") or [], ensure_ascii=False):
            planned = any(a.startswith("kanban") for a in r["pending"])
            return {"received": True, "planned": planned, "exercised": not planned}
    return {"received": False, "exercised": False}


def timing_verdict(plan_s: list[float | None], loop_s: list[float | None]) -> str:
    plan = [t for t in plan_s if t is not None]
    loop = [t for t in loop_s if t is not None]
    if len(plan) < 2 or len(loop) < 2:
        return "no clear difference"
    ratio = statistics.median(plan) / statistics.median(loop)
    if max(plan) < min(loop) and ratio <= 0.85:
        return "faster"
    if min(plan) > max(loop) and ratio >= 1.15:
        return "slower"
    return "no clear difference"


def decide(runs: list[dict], verdicts: dict[str, dict]) -> dict[str, Any]:
    """The outcome table of the proposal. `runs` are run records with their
    `label`; `verdicts` the reviewer's rubric verdicts by label.

    Drop depends on plan validity and timing alone, so it is decided before
    any verdict is needed. Every other outcome needs every run reviewed."""

    def of(case: str, arm: str) -> list[dict]:
        return [r for r in runs if r["case"] == case and r["arm"] == arm]

    def times(case: str, arm: str) -> list[float | None]:
        return [r["wall_s"] if r["outcome"] in TIMED else None for r in of(case, arm)]

    plan_runs = [r for r in runs if r["arm"] == "plan"]
    invalid_cases = sorted({r["case"] for r in plan_runs if r["outcome"] == "invalid plan"})
    invalid_revisions = sorted({r["case"] for r in plan_runs
                                if (r.get("revision") or {}).get("valid") is False})
    timing = {c: timing_verdict(times(c, "plan"), times(c, "loop")) for c in ("1", "4a")}
    overhead = None
    plan5 = [t for t in times("5", "plan") if t is not None]
    loop5 = [t for t in times("5", "loop") if t is not None]
    if plan5 and loop5:
        overhead = statistics.median(plan5) / statistics.median(loop5)
    arguments: dict[str, dict[str, int]] = {}
    resolution_calls: dict[str, int] = {}
    for r in plan_runs:
        counts = arguments.setdefault(r["case"], {"copy": 0, "choose": 0, "derive": 0})
        for b in r["bindings"]:
            counts[b["kind"]] += 1
        resolution_calls[r["case"]] = resolution_calls.get(r["case"], 0) + sum(
            1 for c in r["calls"] if c["kind"] == "resolve")
    result: dict[str, Any] = {
        "invalid_plan_cases": invalid_cases, "invalid_revision_cases": invalid_revisions,
        "timing": timing, "overhead_ratio": overhead,
        "bound_arguments_by_case": arguments, "resolution_calls_by_case": resolution_calls}

    missing = sorted(r["label"] for r in runs
                     if verdicts.get(r["label"], {}).get("correct") is None)
    if len(invalid_cases) >= 3 or all(v == "slower" for v in timing.values()):
        return result | {"outcome": "drop this configuration", "unreviewed": missing}
    if missing:
        raise ValueError(f"no verdict yet for {', '.join(missing)}")

    wrong_bindings = sorted(r["label"] for r in plan_runs if r["bindings"]
                            and verdicts[r["label"]].get("dependency_ok") is False)
    correct = {arm: sum(1 for r in runs if r["arm"] == arm and verdicts[r["label"]]["correct"])
               for arm in ARMS}
    recovery: dict[str, Any] = {}
    for arm in ARMS:
        exercised = [r for r in of("3", arm) if (r.get("pointer") or {}).get("exercised")]
        ok = sum(1 for r in exercised if verdicts[r["label"]]["correct"])
        recovery[arm] = {"correct": ok, "exercised": len(exercised),
                         "rate": ok / len(exercised) if exercised else None}
    p4_judged = all(recovery[a]["exercised"] for a in ARMS)

    failures = []
    if invalid_cases:
        failures.append(f"plans invalid after repair in cases {', '.join(invalid_cases)}")
    if invalid_revisions:
        failures.append(f"revisions invalid after repair in cases {', '.join(invalid_revisions)}")
    if wrong_bindings:
        failures.append(f"bindings resolved to a wrong value in {', '.join(wrong_bindings)}")
    if p4_judged and recovery["plan"]["rate"] < recovery["loop"]["rate"]:
        failures.append("the plan arm recovers less often than the loop")
    if correct["plan"] < correct["loop"] - 1:
        failures.append(f"the plan arm is correct in {correct['plan']} runs, "
                        f"the loop in {correct['loop']}")
    failures += [f"case {c} is slower" for c, v in timing.items() if v == "slower"]
    if overhead is not None and overhead > 1.5:
        failures.append(f"case 5 takes {overhead:.2f}x the loop's time")

    unjudged = [c for c, v in timing.items() if v == "no clear difference"]
    if not p4_judged:
        unjudged.append("3")
    if failures:
        outcome = "revise"
    elif not unjudged:
        outcome = "pass"
    else:
        outcome = "inconclusive"
    return result | {"outcome": outcome, "failures": failures, "recovery": recovery,
                     "correct": correct,
                     "repeat": unjudged if outcome == "inconclusive" else []}


# --- the runner ---------------------------------------------------------------

def check_local(base_url: str, model: str) -> None:
    host = urllib.parse.urlparse(base_url).hostname
    if host not in LOOPBACK_HOSTS:
        raise SystemExit(f"refusing non-loopback server {base_url!r}")
    if model.endswith(":cloud") or "-cloud" in model:
        raise SystemExit(f"refusing cloud-backed model {model!r}")


def _http(base_url: str, path: str, body: dict | None = None, timeout: float = 30) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base_url + path, data, {"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def ollama_chat(base_url: str, model: str) -> Chat:
    def chat(messages: list[dict], schema: dict) -> tuple[str, dict]:
        t = time.monotonic()
        try:
            out = _http(base_url, "/api/chat", {
                "model": model, "stream": False, "think": False, "format": schema,
                "messages": messages,
                "options": {"temperature": TEMPERATURE, "num_predict": NUM_PREDICT},
            }, timeout=CALL_TIMEOUT_S)
        except TimeoutError as e:
            raise CallTimeout() from e
        except urllib.error.URLError as e:
            if isinstance(e.reason, TimeoutError):
                raise CallTimeout() from e
            raise
        timing: dict[str, Any] = {"wall_ms": round((time.monotonic() - t) * 1000)}
        for k in ("load_duration", "prompt_eval_duration", "eval_duration", "total_duration"):
            if k in out:
                timing[k.replace("_duration", "_ms")] = round(out[k] / 1e6)
        for k in ("prompt_eval_count", "eval_count"):
            if k in out:
                timing[k] = out[k]
        return out.get("message", {}).get("content", ""), timing
    return chat


def environment(base_url: str, model: str) -> dict[str, Any]:
    env: dict[str, Any] = {"url": base_url, "model": model}
    try:
        env["server_version"] = _http(base_url, "/api/version").get("version")
        tags = _http(base_url, "/api/tags").get("models", [])
        env["digest"] = next((t.get("digest") for t in tags if t.get("name") == model), None)
    except OSError as e:
        env["error"] = str(e)
    return env


_ACK_SCHEMA = {"type": "object", "properties": {"ok": {"type": "string"}}, "required": ["ok"]}


def calibrate(chat: Chat, seed: int) -> dict[str, Any]:
    """One unscored call loads the model; three with unique prompts measure
    the cold prefill rate, in tokens per second. Four calls."""
    chat([{"role": "user", "content": "Answer with a JSON object with the key ok."}], _ACK_SCHEMA)
    rates = []
    for i in range(3):
        nonce = f"{seed}-{i}-{time.time_ns()}"
        filler = "\n".join(f"Line {n}: {nonce} {(n * 7919) % 1009}" for n in range(300))
        _, timing = chat([{"role": "user", "content": filler + "\n\nAnswer with a JSON "
                           "object with the key ok."}], _ACK_SCHEMA)
        if timing.get("prompt_eval_ms") and timing.get("prompt_eval_count"):
            rates.append(timing["prompt_eval_count"] / (timing["prompt_eval_ms"] / 1000))
    return {"calls": 4, "cold_rate": statistics.median(rates) if rates else None}


def add_cache_estimates(runs: list[Run], cold_rate: float | None) -> None:
    """Diagnostic only: never used by `decide`."""
    for run in runs:
        for c in run.calls:
            t = c.get("timing")
            if t:
                t["cached_tokens_estimate"] = cached_tokens_estimate(
                    t.get("prompt_eval_count"), t.get("prompt_eval_ms"), cold_rate)


def run_all(cases: list[dict], world: World, chat: Chat, samples: int, first_sample: int,
            burst: int, cooldown: float, calls_before: int = 0,
            sleep: Callable[[float], None] = time.sleep,
            clock: Callable[[], float] = time.monotonic,
            log: Callable[[str], None] = print) -> list[Run]:
    """Every case, sample and arm. Odd samples run loop first, even samples
    plan first. Rests happen only between runs and are never timed."""
    runs: list[Run] = []
    since_rest = calls_before
    for case in cases:
        for s in range(first_sample, first_sample + samples):
            for arm in (("loop", "plan") if s % 2 else ("plan", "loop")):
                if since_rest + MAX_CALLS > burst:
                    log(f"  cooling down {cooldown:.0f} s after {since_rest} calls")
                    sleep(cooldown)
                    since_rest = 0
                t = clock()
                run = ARMS[arm](case, world, chat, s)
                elapsed = clock() - t
                run.wall_s = round(elapsed, 3) if run.outcome in TIMED else None
                since_rest += len(run.calls)
                runs.append(run)
                log(f"  case {case['id']} sample {s} {arm}: {run.outcome}, "
                    f"{len(run.calls)} calls, {len(run.reads)} reads, {run.wall_s} s")
    return runs


# --- review -------------------------------------------------------------------

def preliminary_flags(case: dict, answer: str) -> dict[str, list[str]]:
    """A substring check, printed as a hint for the reviewer, never a verdict."""
    low = answer.lower()
    return {"missing": [f for f in case["flags"] if f.lower() not in low],
            "decoys_named": [d for d in case["decoys"] if d.lower() in low]}


def review_file(runs: list[dict], cases: dict[str, dict]) -> str:
    """Every run under its label, in label order (already shuffled), with the
    arm left out."""
    out = ["# Flat plan screening: review", "",
           "Score each run against the rubric in "
           "notes/proposals/2026-12-06-flat-plan-vs-react.md and record the verdict "
           "in the matching verdicts file. The arm is hidden.", ""]
    for r in sorted(runs, key=lambda r: r["label"]):
        case = cases[r["case"]]
        out += [f"## {r['label']}: case {r['case']}", "",
                f"**Request:** {case['request']}", "",
                f"**Run ended:** {r['outcome']}", "", "**Reads:**", ""]
        for rd in r["reads"]:
            out.append(f"- `{rd['action']} {json.dumps(rd['args'], ensure_ascii=False)}` → "
                       + render_items(rd.get("items"), rd.get("error")).replace("\n", " · "))
        if not r["reads"]:
            out.append("- (none)")
        out += ["", "**Answer:**", ""]
        out += [f"> {line}" for line in (r["answer"] or "(no answer)").splitlines()]
        out += ["", "**Facts a correct answer states:**", ""]
        out += [f"- {f}" for f in case["facts"]]
        if case.get("dependency"):
            out += ["", f"**Dependency:** `{case['dependency']['action']} "
                        f"{json.dumps(case['dependency']['args'])}`"]
        flags = preliminary_flags(case, r["answer"] or "")
        out += ["", f"*Preliminary flags: missing {flags['missing'] or 'none'}; "
                    f"decoys named {flags['decoys_named'] or 'none'}*", ""]
    return "\n".join(out)


def verdict_template(runs: list[dict], cases: dict[str, dict]) -> dict[str, dict]:
    return {r["label"]: {"correct": None, "wrong_claims": None, "unsupported_claims": None,
                         "unnecessary_reads": None,
                         "dependency_ok": None if cases[r["case"]].get("dependency") else "n/a",
                         "notes": ""}
            for r in sorted(runs, key=lambda r: r["label"])}


def labelled(runs: list[Run], stamp: str, seed: int) -> list[dict]:
    records = [asdict(r) | {"plan_valid_after_repair": r.plan_valid_after_repair} for r in runs]
    order = list(range(len(records)))
    random.Random(seed).shuffle(order)
    for n, i in enumerate(order, 1):
        records[i]["label"] = f"{stamp}-R{n:02d}"
    return records


def configuration(model: str) -> str:
    """A fingerprint of everything that makes two runs comparable: the
    model, the prompts, the schemas and the limits. Runs are only decided
    together when their fingerprints match."""
    parts = [model, OPERATIONS, LOOP_SYSTEM, PLAN_SYSTEM, REVISION_LINE, RESOLVE_SYSTEM,
             ANSWER_SYSTEM, REPAIR_LINE, DECIDE_AGAIN_LINE, ANSWER_AGAIN_LINE, DECISION_SCHEMA, PLAN_SCHEMA,
             ANSWER_SCHEMA, MAX_READS, MAX_CALLS, NUM_PREDICT, TEMPERATURE]
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


def load_reviewed(out: Path) -> tuple[list[dict], dict[str, dict]]:
    """Every run and verdict in `out`. Refuses runs from different
    configurations: a second configuration gets its own directory."""
    runs: list[dict] = []
    verdicts: dict[str, dict] = {}
    configurations = set()
    for p in sorted(out.glob("run-*.json")):
        doc = json.loads(p.read_text())
        configurations.add(doc.get("configuration"))
        runs += doc["runs"]
    if len(configurations) > 1:
        raise ValueError(f"{out} holds runs from {len(configurations)} configurations")
    for p in sorted(out.glob("verdicts-*.json")):
        verdicts |= json.loads(p.read_text())
    return runs, verdicts


# --- main ---------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--cases", help="comma-separated case ids; default all")
    ap.add_argument("--samples", type=int, default=2)
    ap.add_argument("--first-sample", type=int, default=1)
    ap.add_argument("--burst", type=int, default=10)
    ap.add_argument("--cooldown", type=float, default=60.0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--decide", action="store_true")
    a = ap.parse_args(argv)

    if a.decide:
        runs, verdicts = load_reviewed(a.out)
        result = decide(runs, verdicts)
        (a.out / "decision.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result, indent=2))
        return 0

    data = load_cases()
    cases = data["cases"]
    if a.cases:
        wanted = a.cases.split(",")
        cases = [c for c in cases if c["id"] in wanted]
        if len(cases) != len(wanted):
            raise SystemExit(f"unknown case in {a.cases!r}")
    if a.dry_run:
        for c in cases:
            print(f"=== case {c['id']}\n--- loop\n{json.dumps(loop_messages(c['request']), indent=1)}"
                  f"\n--- plan\n{json.dumps(plan_messages(c['request']), indent=1)}")
        return 0

    check_local(a.url, a.model)
    a.out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    seed = int(time.time())
    chat = ollama_chat(a.url, a.model)
    env = environment(a.url, a.model)
    calibration = calibrate(chat, seed)
    runs = run_all(cases, World(data["world"]), chat, a.samples, a.first_sample,
                   a.burst, a.cooldown, calls_before=calibration["calls"])
    add_cache_estimates(runs, calibration["cold_rate"])
    records = labelled(runs, stamp, seed)
    by_id = {c["id"]: c for c in data["cases"]}
    (a.out / f"run-{stamp}.json").write_text(json.dumps(
        {"configuration": configuration(a.model), "environment": env,
         "calibration": calibration, "seed": seed,
         "args": {k: str(v) for k, v in vars(a).items()}, "runs": records}, indent=1))
    (a.out / f"review-{stamp}.md").write_text(review_file(records, by_id))
    (a.out / f"verdicts-{stamp}.json").write_text(json.dumps(
        verdict_template(records, by_id), indent=1))
    print(f"wrote run-{stamp}.json, review-{stamp}.md and verdicts-{stamp}.json in {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
