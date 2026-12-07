"""Offline tests for benchmarks/flat_plan.py: the validator, the fixture world,
binding resolution, revision, budget accounting, the mechanism records, the
timing verdict and the outcome table. No database and no model."""
from __future__ import annotations

import json

import pytest

from benchmarks import flat_plan as fp

DATA = fp.load_cases()
WORLD = fp.World(DATA["world"])
CASES = {c["id"]: c for c in DATA["cases"]}
U = "0f1e2d3c-4b5a-4968-8776-655443322110"
TIMEOUT = object()


class FakeChat:
    """Scripted replies, in order. Fails the test if the arm makes a call the
    script did not expect."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen: list[tuple[list[dict], dict]] = []

    def __call__(self, messages, schema):
        self.seen.append((messages, schema))
        assert self.replies, "the arm made a call the script did not expect"
        r = self.replies.pop(0)
        if r is TIMEOUT:
            raise fp.CallTimeout()
        return (r if isinstance(r, str) else json.dumps(r)), {"wall_ms": 1}


def S(*steps):
    return {"steps": list(steps)}


def step(sid, action, args=None, bind=None):
    """A step as the model writes it. `bind` maps an argument to its source
    {"step", "field"}; it is written in the argument's own place in args as
    {"from", "field"}."""
    args = dict(args or {})
    for name, src in (bind or {}).items():
        ref = {"from": src["step"]} if "step" in src else {}
        if "field" in src:
            ref["field"] = src["field"]
        args[name] = ref
    return {"id": sid, "action": action, "args": args, "expect": "results"}


Q = step("s1", "kanban_query", {"query": "shed"})
ANSWERED = {"status": "answered", "text": "done"}
# An answer that quotes every diary entry, so the coverage check passes it
# whatever a bound read returned.
COVERING = {"status": "answered", "text": " ".join(e["text"] for e in DATA["world"]["diary"])}


# --- validator ---------------------------------------------------------------

MALFORMED = {
    "not an object": ["x"],
    "string step": S("s1"),
    "no id": S({"action": "memory_query", "args": {"queries": ["shed"]}}),
    "duplicate id": S(Q, dict(Q)),
    "write operation": S(step("s1", "kanban_task_delete")),
    "timeline without dates": S(step("s1", "diary_query", {"mode": "timeline"})),
    "ends before it starts": S(step("s1", "diary_query", {
        "mode": "timeline", "date_from": "1999-05-20", "date_to": "1999-05-14"})),
    "compact date": S(step("s1", "diary_query", {
        "mode": "timeline", "date_from": "1999-05-20", "date_to": "19990501"})),
    "null query": S(step("s1", "kanban_query", {"query": None})),
    "invalid date": S(step("s1", "diary_query", {
        "mode": "timeline", "date_from": "May 14", "date_to": "1999-05-14"})),
    "unknown argument": S(step("s1", "kanban_query", {"query": "x", "colour": "x"})),
    "unknown argument bound": S(step("s1", "memory_query", {"queries": ["a"]}),
                                step("s2", "kanban_query", {"query": "x"},
                                     {"colour": {"step": "s1", "field": "text"}})),
    "mode on kanban": S(step("s1", "kanban_query", {"query": "x", "mode": "search"})),
    "no diary mode": S(step("s1", "diary_query", {"query": "x"})),
    "bound diary mode": S(Q, step("s2", "diary_query", {"query": "x"},
                                  {"mode": {"step": "s1", "field": "name"}})),
    "object without from": S(Q, step("s2", "kanban_read", {
        "task_uuid": {"step": "s1", "key": "uuid"}})),
    "reference with other keys": S(Q, step("s2", "kanban_read", {
        "task_uuid": {"from": "s1", "field": "uuid", "key": "uuid"}})),
    "query as a list": S(step("s1", "kanban_query", {"query": ["shed", "painting"]})),
    "bind from a later step": S(step("s0", "kanban_read", bind={
        "task_uuid": {"step": "s1", "field": "uuid"}}), Q),
    "field the source lacks": S(Q, step("s2", "kanban_read", bind={
        "task_uuid": {"step": "s1", "field": "date"}})),
    "array source step": S(Q, step("s2", "kanban_read", bind={
        "task_uuid": {"step": ["s1"], "field": "uuid"}})),
    "array field": S(Q, step("s2", "kanban_read", bind={
        "task_uuid": {"step": "s1", "field": ["uuid"]}})),
    "six steps": S(*[step(f"s{i}", "kanban_query", {"query": "x"}) for i in range(6)]),
    "step id in a search text": S(
        step("find_day", "memory_query", {"queries": ["bought paint"]}),
        step("s2", "diary_query", {"mode": "search", "query": "date from find_day"})),
    "step id in a memory query": S(
        step("s1", "diary_query", {"mode": "search", "query": "painted"}),
        step("s2", "memory_query", {"queries": ["the day after the date in s1"]})),
}

VALID = {
    "copy": S(step("s1", "diary_query", {"mode": "search", "query": "planted tomatoes"}),
              step("s2", "diary_query", {"mode": "timeline"},
                   {"date_from": {"step": "s1", "field": "date"},
                    "date_to": {"step": "s1", "field": "date"}})),
    "derive": S(step("s1", "memory_query", {"queries": ["shed painted"]}),
                step("s2", "diary_query", {"mode": "timeline"},
                     {"date_from": {"step": "s1"}, "date_to": {"step": "s1"}})),
    "board read": S(step("s1", "kanban_read", {"board_uuid": U})),
    "day after a cited entry": S(
        step("s1", "diary_query", {"mode": "search", "query": "painted the shed"}),
        step("s2", "diary_query", {"mode": "day", "offset_days": 1},
             {"citation": {"step": "s1", "field": "citation"}})),
    "plain word shared with an id": S(
        step("paint", "memory_query", {"queries": ["paint"]}),
        step("s2", "kanban_query", {"query": "Order paint"})),
}


def test_a_step_id_inside_a_search_text_is_named_in_the_reason():
    problems = fp.plan_problems(MALFORMED["step id in a search text"])
    assert any("find_day" in p and "query" in p for p in problems)


def test_a_revision_may_not_name_a_completed_step_in_its_text():
    plan = S(step("s3", "diary_query", {"mode": "search", "query": "find_day"}))
    assert fp.plan_problems(plan, completed={"find_day": "diary_query"})


@pytest.mark.parametrize("name", MALFORMED)
def test_a_malformed_plan_is_rejected_with_a_reason(name):
    problems = fp.plan_problems(MALFORMED[name])
    assert problems and all(isinstance(p, str) for p in problems)


@pytest.mark.parametrize("name", VALID)
def test_a_valid_plan_passes(name):
    assert fp.plan_problems(VALID[name]) == []


def test_a_reference_moves_from_args_to_bind():
    raw = {"id": "s2", "action": "kanban_read", "expect": "x",
           "args": {"task_uuid": {"from": "s1", "field": "uuid"}}}
    assert fp.normalize_step(raw)["args"] == {}
    assert fp.normalize_step(raw)["bind"] == {"task_uuid": {"step": "s1", "field": "uuid"}}


def test_the_plan_schema_enforces_argument_names_per_operation():
    forms = fp.PLAN_SCHEMA["properties"]["steps"]["items"]["anyOf"]
    kanban = next(f for f in forms if f["properties"]["action"]["enum"] == ["kanban_query"])
    args = kanban["properties"]["args"]
    assert args["additionalProperties"] is False
    assert args["properties"]["query"]["anyOf"][0] == {"type": "string"}
    assert len(fp.DECISION_SCHEMA["anyOf"]) == len(fp.ARG_FORMS) + 1


def _form(schema_forms, action, arg):
    return next(f["properties"]["args"]["properties"][arg] for f in schema_forms
                if f["properties"]["action"]["enum"] == [action]
                and arg in f["properties"]["args"]["properties"])


def test_a_plan_uuid_is_a_reference_and_a_plan_date_is_a_date_or_a_reference():
    forms = fp.PLAN_SCHEMA["properties"]["steps"]["items"]["anyOf"]
    assert _form(forms, "kanban_read", "task_uuid") == fp.REFERENCE_SCHEMA
    assert _form(forms, "kanban_read", "board_uuid") == fp.REFERENCE_SCHEMA
    assert _form(forms, "diary_query", "date_from") == {
        "anyOf": [fp.DATE_SCHEMA, fp.REFERENCE_SCHEMA]}


def test_a_loop_decision_writes_uuids_and_dates_as_literals_of_their_shape():
    forms = fp.DECISION_SCHEMA["anyOf"]
    assert _form(forms, "kanban_read", "task_uuid") == fp.UUID_SCHEMA
    assert _form(forms, "diary_query", "date_to") == fp.DATE_SCHEMA
    assert fp._DATE.match("1999-05-03") and fp._UUID.match(
        "a1b2c3d4-0000-4000-8000-000000000011")


def test_a_diary_search_for_a_date_finds_that_day():
    day = WORLD.run("diary_query", {"mode": "search", "query": "1999-05-10"})
    assert {i["date"] for i in day} == {"1999-05-10"}


def test_a_diary_day_lists_the_entries_offset_from_a_cited_entry():
    same = WORLD.run("diary_query", {"mode": "day", "citation": "diary:1999-05-07#1",
                                     "offset_days": 0})
    after = WORLD.run("diary_query", {"mode": "day", "citation": "diary:1999-05-15#1",
                                      "offset_days": 1})
    assert {i["citation"] for i in same} == {"diary:1999-05-07#1", "diary:1999-05-07#2"}
    assert {i["date"] for i in after} == {"1999-05-16"}


def test_a_diary_day_also_takes_a_written_date():
    day = WORLD.run("diary_query", {"mode": "day", "date": "1999-05-15", "offset_days": 1})
    assert {i["date"] for i in day} == {"1999-05-16"}
    assert fp.argument_problems("s", "diary_query", {
        "mode": "day", "date": "May 15", "offset_days": 0})


def test_in_a_plan_a_day_date_is_written_and_a_day_citation_is_referred():
    forms = fp.PLAN_SCHEMA["properties"]["steps"]["items"]["anyOf"]
    day_forms = [f["properties"]["args"]["properties"] for f in forms
                 if f["properties"]["args"]["properties"].get("mode", {}).get("enum") == ["day"]]
    assert {"date", "citation"} == {k for f in day_forms for k in f if k in ("date", "citation")}
    by_date = next(f for f in day_forms if "date" in f)
    assert by_date["date"] == fp.DATE_SCHEMA


def test_a_diary_day_with_an_unknown_citation_is_an_operation_error():
    with pytest.raises(fp.OperationError):
        WORLD.run("diary_query", {"mode": "day", "citation": "diary:1999-01-01#1",
                                  "offset_days": 0})


def test_a_diary_day_needs_a_citation_and_a_whole_offset():
    assert fp.argument_problems("s", "diary_query", {
        "mode": "day", "citation": "1999-05-07", "offset_days": 0})
    assert fp.argument_problems("s", "diary_query", {
        "mode": "day", "citation": "diary:1999-05-07#1", "offset_days": "1"})
    assert fp.argument_problems("s", "diary_query", {
        "mode": "day", "citation": "diary:1999-05-07#1", "offset_days": True})


def test_a_plan_citation_is_a_reference_and_an_offset_is_written():
    forms = fp.PLAN_SCHEMA["properties"]["steps"]["items"]["anyOf"]
    assert _form(forms, "diary_query", "citation") == fp.REFERENCE_SCHEMA
    assert _form(forms, "diary_query", "offset_days") == {"type": "integer"}


def _run_with(reads, bindings):
    run = fp.Run("4c", "plan", 1)
    run.reads, run.bindings = reads, bindings
    return run


DAY_AFTER = [
    {"step": "s1", "action": "diary_query", "args": {},
     "items": [{"text": "Painted the shed; two coats on the walls."}]},
    {"step": "s2", "action": "diary_query", "args": {}, "items": [{"text": "Washed the brushes and stored the leftover paint tins."},
                             {"text": "Walked to the lake and back."}]},
]


def test_an_answer_that_leaves_out_a_result_of_an_aimed_read_is_caught():
    run = _run_with(DAY_AFTER, [{"step": "s2", "argument": "citation", "kind": "choose"}])
    said = "You washed the brushes and stored the leftover paint tins."
    assert fp.uncovered_results(run, said) == ["Walked to the lake and back."]
    both = said + " You walked to the lake and back."
    assert fp.uncovered_results(run, both) == []


def test_results_of_reads_without_a_binding_are_not_checked():
    run = _run_with(DAY_AFTER, [])
    assert fp.uncovered_results(run, "Nothing relevant.") == []


class _Script:
    """A chat that answers from a fixed list of replies."""
    def __init__(self, *replies):
        self.replies = list(replies)

    def __call__(self, messages, schema):
        return self.replies.pop(0), {}


def test_an_uncovered_answer_gets_one_more_answer_call():
    run = _run_with(DAY_AFTER, [{"step": "s2", "argument": "citation", "kind": "choose"}])
    chat = _Script(
        json.dumps({"status": "answered", "text": "You washed the brushes and stored the leftover paint tins."}),
        json.dumps({"status": "answered", "text": "You washed the brushes, stored the leftover paint tins, and walked to the lake and back."}))
    budget = fp.Budget(run, WORLD, chat)
    status, text = fp._answer(budget, "What did I write?", run)
    assert status == "answered" and "lake" in text
    assert [c["kind"] for c in run.calls] == ["answer", "answer_again"]


def test_a_revision_may_bind_from_a_completed_step():
    revision = S(step("s3", "kanban_read", bind={"task_uuid": {"step": "s1", "field": "uuid"}}))
    assert fp.plan_problems(revision, {"s1": "kanban_query"}, 3) == []


def test_a_revision_may_not_reuse_a_completed_id_or_exceed_the_reads_left():
    reuse = S(step("s1", "memory_query", {"queries": ["a"]}))
    assert fp.plan_problems(reuse, {"s1": "kanban_query"}, 3) == ["step 1 reuses the id s1"]
    four = S(*[step(f"r{i}", "kanban_query", {"query": "x"}) for i in range(4)])
    assert fp.plan_problems(four, {"s1": "kanban_query"}, 3) == [
        "the plan has 4 steps; 3 reads are left"]


def test_resolved_arguments_go_through_the_same_check():
    args = {"mode": "timeline", "date_from": "1999-05-14", "date_to": None}
    assert fp.argument_problems("step s2", "diary_query", args) == [
        "step s2 has an invalid date_to"]


# --- the fixture world ---------------------------------------------------------

def test_kanban_query_matches_every_word_of_the_query():
    names = lambda q: [i["name"] for i in WORLD.run("kanban_query", {"query": q})]
    assert names("shed") == ["Paint the shed", "Fix the shed roof"]
    assert names("shed painting task") == ["Paint the shed"]
    with pytest.raises(fp.OperationError):
        WORLD.run("kanban_query", {"query": "the task"})


def test_diary_search_finds_one_entry_for_4a_and_several_for_4b():
    tomatoes = WORLD.run("diary_query", {"mode": "search", "query": "planted tomatoes"})
    assert [i["date"] for i in tomatoes] == ["1999-05-03"]
    paint = WORLD.run("diary_query", {"mode": "search", "query": "bought shed paint"})
    assert len(paint) > 1 and paint[0]["date"] == "1999-05-07"


def test_a_timeline_is_inclusive_and_memory_ranks_by_shared_words():
    day = WORLD.run("diary_query", {"mode": "timeline", "date_from": "1999-05-16",
                                    "date_to": "1999-05-16"})
    assert len(day) == 2
    assert WORLD.run("memory_query", {"queries": ["shed colour"]})[0]["path"] == "home.shed.colour"
    assert WORLD.run("memory_query", {"queries": ["printer"]}) == []


def test_reading_an_unknown_uuid_fails():
    with pytest.raises(fp.OperationError):
        WORLD.run("kanban_read", {"task_uuid": U})


@pytest.mark.parametrize("cid", [c for c in CASES if CASES[c]["dependency"]])
def test_each_dependency_read_returns_what_the_case_asks_for(cid):
    dep = CASES[cid]["dependency"]
    text = json.dumps(WORLD.run(dep["action"], dep["args"])).lower()
    assert all(f.lower() in text for f in CASES[cid]["flags"])


def test_case_3s_pointer_is_in_memory_and_diary_and_the_task_holds_the_brand():
    pointer = CASES["3"]["pointer"]
    assert pointer["text"] in json.dumps(WORLD.run("memory_query", {"queries": ["paint brand"]}))
    assert pointer["text"] in json.dumps(WORLD.run("diary_query", {"mode": "search", "query": "paint brand"}))
    assert "Larkspur" in json.dumps(WORLD.run("kanban_read", {"task_uuid": pointer["task_uuid"]}))


# --- the plan arm --------------------------------------------------------------

def test_a_single_item_is_copied_by_code_without_a_call():
    chat = FakeChat(VALID["copy"], COVERING)
    run = fp.run_plan(CASES["4a"], WORLD, chat, 1)
    assert [c["kind"] for c in run.calls] == ["plan", "answer"]
    assert [b["kind"] for b in run.bindings] == ["copy", "copy"]
    assert run.reads[1]["args"]["date_from"] == "1999-05-03"
    assert run.outcome == "answered"


def test_several_items_take_one_resolution_call_that_feeds_both_dates():
    plan = S(step("s1", "diary_query", {"mode": "search", "query": "bought shed paint"}),
             step("s2", "diary_query", {"mode": "timeline"},
                  {"date_from": {"step": "s1", "field": "date"},
                   "date_to": {"step": "s1", "field": "date"}}))
    chat = FakeChat(plan, {"s1_item": 1}, COVERING)
    run = fp.run_plan(CASES["4b"], WORLD, chat, 1)
    assert [c["kind"] for c in run.calls] == ["plan", "resolve", "answer"]
    assert {b["kind"] for b in run.bindings} == {"choose"}
    assert run.reads[1]["args"]["date_from"] == run.reads[1]["args"]["date_to"] == "1999-05-07"
    resolve_messages, schema = chat.seen[1]
    assert resolve_messages[-1]["content"].endswith(CASES["4b"]["request"])
    assert schema["required"] == ["s1_item"]


def test_a_derived_value_comes_from_the_resolution_call():
    chat = FakeChat(VALID["derive"], {"date_from": "1999-05-16", "date_to": "1999-05-16"},
                    COVERING)
    run = fp.run_plan(CASES["4c"], WORLD, chat, 1)
    assert [b["kind"] for b in run.bindings] == ["derive", "derive"]
    assert len(run.reads[1]["items"]) == 2


def test_a_binding_failure_costs_no_read_and_triggers_the_revision():
    chat = FakeChat(VALID["derive"], {"date_from": "1999-05-16", "date_to": None},
                    S(step("s3", "diary_query", {"mode": "timeline", "date_from": "1999-05-16",
                                                 "date_to": "1999-05-16"})),
                    ANSWERED)
    run = fp.run_plan(CASES["4c"], WORLD, chat, 1)
    assert [r["step"] for r in run.reads] == ["s1", "s3"]
    assert "could not get its arguments" in run.revision["trigger"]
    assert run.revision["valid"] is True


def test_a_failed_read_counts_and_its_error_stays_observed():
    plan = S(step("s1", "kanban_read", {"task_uuid": U}))
    chat = FakeChat(plan, S(step("s2", "kanban_query", {"query": "shed painting"})), ANSWERED)
    run = fp.run_plan(CASES["2"], WORLD, chat, 1)
    assert len(run.reads) == 2 and "error" in run.reads[0]
    assert "failed" in run.revision["trigger"]
    answer_prompt = chat.seen[-1][0][-1]["content"]
    assert "no task or board has that uuid" in answer_prompt


def test_a_revision_replaces_the_rest_and_binds_from_completed_steps():
    plan = S(step("s1", "memory_query", {"queries": ["paint brand"]}))
    revision = S(step("s2", "kanban_query", {"query": "order paint"}),
                 step("s3", "kanban_read", bind={"task_uuid": {"step": "s2", "field": "uuid"}}))
    chat = FakeChat(plan, {"status": "missing", "text": "see the task"}, revision,
                    {"status": "answered", "text": "Larkspur"})
    run = fp.run_plan(CASES["3"], WORLD, chat, 1)
    assert [r["step"] for r in run.reads] == ["s1", "s2", "s3"]
    assert run.revision["repeated_reads"] == 0
    assert run.pointer == {"received": True, "planned": False, "exercised": True}
    assert run.answer == "Larkspur"


def test_a_revision_that_reuses_a_completed_id_gets_one_repair():
    plan = S(step("s1", "memory_query", {"queries": ["paint brand"]}))
    reuse = S(step("s1", "kanban_query", {"query": "order paint"}))
    chat = FakeChat(plan, {"status": "missing", "text": "?"}, reuse, reuse,
                    {"status": "answered", "text": "unknown"})
    run = fp.run_plan(CASES["3"], WORLD, chat, 1)
    assert [v["kind"] for v in run.validity] == ["plan", "revise", "revise_repair"]
    assert run.revision["valid"] is False
    assert len(run.reads) == 1


def test_a_plan_invalid_after_its_repair_ends_the_run():
    chat = FakeChat(MALFORMED["no id"], MALFORMED["no id"])
    run = fp.run_plan(CASES["5"], WORLD, chat, 1)
    assert run.outcome == "invalid plan" and run.plan_valid_after_repair is False
    assert run.reads == []


def test_a_repaired_plan_runs():
    chat = FakeChat("not json", S(step("s1", "memory_query", {"queries": ["shed colour"]})),
                    ANSWERED)
    run = fp.run_plan(CASES["5"], WORLD, chat, 1)
    assert [v["kind"] for v in run.validity] == ["plan", "plan_repair"]
    assert run.plan_valid_after_repair is True and run.outcome == "answered"


def test_the_read_budget_is_checked_before_dispatch():
    five = S(*[step(f"s{i}", "memory_query", {"queries": [f"shed {i}"]}) for i in range(5)])
    chat = FakeChat(five, {"status": "missing", "text": "?"}, ANSWERED)
    run = fp.run_plan(CASES["5"], WORLD, chat, 1)
    assert len(run.reads) == 5
    assert run.revision == {"trigger": "the answer reports something missing: ?",
                            "skipped": "no reads left"}


def test_a_timeout_counts_as_a_call_and_ends_the_run():
    run = fp.run_plan(CASES["5"], WORLD, FakeChat(TIMEOUT), 1)
    assert run.outcome == "timeout" and len(run.calls) == 1
    assert run.calls[0]["error"] == "timeout"


# --- the loop arm --------------------------------------------------------------

def test_an_invalid_loop_decision_counts_as_a_call_and_costs_no_read():
    chat = FakeChat({"reason": "r", "action": "kanban_query", "args": {"query": None}},
                    {"reason": "r", "action": "memory_query", "args": {"queries": ["shed colour"]}},
                    {"reason": "r", "action": "reply", "args": {"message": "Green."}})
    run = fp.run_loop(CASES["5"], WORLD, chat, 1)
    assert len(run.calls) == 3 and len(run.reads) == 1
    assert "can't run" in chat.seen[1][0][-1]["content"]
    assert run.answer == "Green." and run.outcome == "answered"


def test_the_loop_ends_when_the_call_budget_is_spent():
    bad = {"reason": "r", "action": "nothing", "args": {}}
    chat = FakeChat(*[bad] * fp.MAX_CALLS)
    run = fp.run_loop(CASES["5"], WORLD, chat, 1)
    assert run.outcome == "budget exhausted"
    assert len(run.calls) == fp.MAX_CALLS and run.reads == []


def test_a_loop_that_reads_kanban_first_does_not_exercise_recovery():
    chat = FakeChat({"reason": "r", "action": "kanban_query", "args": {"query": "order paint"}},
                    {"reason": "r", "action": "reply", "args": {"message": "?"}})
    run = fp.run_loop(CASES["3"], WORLD, chat, 1)
    assert run.pointer == {"received": False, "exercised": False}


def test_a_plan_that_already_planned_the_kanban_read_does_not_exercise_recovery():
    plan = S(step("s1", "memory_query", {"queries": ["paint brand"]}),
             step("s2", "kanban_query", {"query": "order paint"}))
    run = fp.run_plan(CASES["3"], WORLD, FakeChat(plan, ANSWERED), 1)
    assert run.pointer == {"received": True, "planned": True, "exercised": False}


# --- timing, outcome, runner ----------------------------------------------------

@pytest.mark.parametrize("plan,loop,verdict", [
    ([1.0, 1.2], [2.0, 2.2], "faster"),
    ([2.0, 2.2], [1.0, 1.2], "slower"),
    ([1.0, 2.5], [2.0, 2.2], "no clear difference"),
    ([1.8, 1.9], [2.0, 2.1], "no clear difference"),
    ([1.0, None], [2.0, 2.2], "no clear difference"),
    ([1.0, 1.1, 1.2, 1.3], [2.0, 2.1, 2.2, 2.3], "faster"),
])
def test_timing_verdict(plan, loop, verdict):
    assert fp.timing_verdict(plan, loop) == verdict


def records(overrides=None):
    """Two samples per case and arm. By default every run is correct, the
    plan arm is clearly faster on 1 and 4a, and case 3 is exercised."""
    overrides = overrides or {}
    runs, verdicts, n = [], {}, 0
    for cid in CASES:
        for arm in ("loop", "plan"):
            for s in (1, 2):
                n += 1
                label = f"R{n:02d}"
                wall = {"plan": 1.0 + s / 10, "loop": 2.0 + s / 10}[arm]
                r = {"label": label, "case": cid, "arm": arm, "sample": s,
                     "wall_s": wall, "outcome": "answered", "bindings": [],
                     "calls": [], "revision": None,
                     "pointer": {"exercised": True} if cid == "3" else None,
                     "plan": {"steps": []} if arm == "plan" else None}
                r.update(overrides.get((cid, arm, s), {}))
                runs.append(r)
                verdicts[label] = {"correct": True, "dependency_ok": None}
                verdicts[label].update(overrides.get(("verdict", cid, arm, s), {}))
    return runs, verdicts


def test_a_clean_run_passes():
    assert fp.decide(*records())["outcome"] == "pass"


def test_an_unexercised_recovery_is_inconclusive_and_repeats_case_3():
    over = {("3", "plan", s): {"pointer": {"exercised": False}} for s in (1, 2)}
    result = fp.decide(*records(over))
    assert result["outcome"] == "inconclusive" and result["repeat"] == ["3"]


def test_a_wrong_binding_means_revise():
    over = {("4b", "plan", 1): {"bindings": [{"kind": "choose"}, {"kind": "choose"}],
                                "calls": [{"kind": "plan"}, {"kind": "resolve"}]},
            ("verdict", "4b", "plan", 1): {"dependency_ok": False}}
    result = fp.decide(*records(over))
    assert result["outcome"] == "revise"
    # Two dates chosen in one call: two bound arguments, one resolution call.
    assert result["bound_arguments_by_case"]["4b"]["choose"] == 2
    assert result["resolution_calls_by_case"]["4b"] == 1


def test_an_invalid_revision_means_revise():
    over = {("3", "plan", 1): {"revision": {"valid": False}}}
    result = fp.decide(*records(over))
    assert result["outcome"] == "revise"
    assert result["invalid_revision_cases"] == ["3"]


def test_three_invalid_cases_drop_the_configuration():
    over = {(c, "plan", 1): {"plan": None, "outcome": "invalid plan"} for c in ("1", "2", "3")}
    assert fp.decide(*records(over))["outcome"] == "drop this configuration"


def test_a_drop_on_validity_needs_no_verdicts():
    runs, verdicts = records({(c, "plan", 1): {"plan": None, "outcome": "invalid plan"}
                              for c in ("1", "2", "3")})
    result = fp.decide(runs, {})
    assert result["outcome"] == "drop this configuration"
    assert len(result["unreviewed"]) == len(runs)


def test_runs_without_an_answer_are_not_timed():
    over = {("1", "plan", s): {"plan": None, "outcome": "invalid plan", "wall_s": 9.0}
            for s in (1, 2)}
    assert fp.decide(*records(over))["timing"]["1"] == "no clear difference"


def test_a_timeout_in_the_plan_call_is_not_an_invalid_plan():
    run = fp.run_plan(CASES["5"], WORLD, FakeChat(TIMEOUT), 1)
    assert run.plan_valid_after_repair is None
    runs, verdicts = records({(c, "plan", 1): {"plan": None, "outcome": "timeout"}
                              for c in ("1", "2", "3")})
    assert fp.decide(runs, verdicts)["invalid_plan_cases"] == []


def test_runs_from_two_configurations_are_not_decided_together(tmp_path):
    for n, config in enumerate(("aaa", "bbb")):
        (tmp_path / f"run-{n}.json").write_text(json.dumps({"configuration": config, "runs": []}))
    with pytest.raises(ValueError, match="2 configurations"):
        fp.load_reviewed(tmp_path)


def test_the_configuration_changes_with_the_model():
    assert fp.configuration("gemma4:e4b-mlx") != fp.configuration("other:model")


def test_decide_refuses_unreviewed_runs():
    runs, verdicts = records()
    verdicts["R01"]["correct"] = None
    with pytest.raises(ValueError, match="R01"):
        fp.decide(runs, verdicts)


def test_runs_alternate_order_and_rest_only_between_runs():
    rests, order = [], []

    def arm(name):
        def run(case, world, chat, sample):
            order.append((sample, name))
            r = fp.Run(case["id"], name, sample, outcome="answered")
            r.calls = [{}, {}, {}]
            return r
        return run

    original = dict(fp.ARMS)
    fp.ARMS.update(loop=arm("loop"), plan=arm("plan"))
    try:
        runs = fp.run_all([CASES["5"]], WORLD, None, 2, 1, burst=10, cooldown=60,
                          sleep=rests.append, clock=iter(range(100)).__next__, log=lambda _: None)
    finally:
        fp.ARMS.update(original)
    assert order == [(1, "loop"), (1, "plan"), (2, "plan"), (2, "loop")]
    # 3 calls per run: 3 + 7 = 10 fits the burst, 6 + 7 does not, so the
    # runner rests once, before the third run.
    assert rests == [60]
    assert all(r.wall_s == 1 for r in runs)
