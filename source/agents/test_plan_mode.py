"""The plan mode's engine (agents/plan_mode.py) and the pure parts of its
assistant binding (agents/assistant_plan.py): scripted model, fixture reads,
no database."""

import json

import pytest

from agents import plan_mode as pm
from agents.assistant_plan import (
    diary_items, kanban_query_items, kanban_read_items, memory_items,
    production_args, render_background, render_context, schema_model, top_language)

TASK = "a1b2c3d4-0000-4000-8000-000000000011"
CITE_A = "diary:0f0f0f0f-0000-4000-8000-000000000001:0-40"
CITE_B = "diary:0f0f0f0f-0000-4000-8000-000000000001:41-90"
READS = pm.READS
AREAS = {"reasoning": "a task on the boards",
         "areas": {"memory": 2, "diary": 3, "kanban": 5, "python": 1}}
DRAFT = {"actions": "find the task, then read it", "expected": "the task's column"}


class Script:
    """A chat that answers each call kind from a queue, recording the kinds."""

    def __init__(self, **replies):
        replies.setdefault("areas", [AREAS])
        replies.setdefault("draft", [DRAFT])
        self.replies = {k: list(v) for k, v in replies.items()}
        self.kinds: list[str] = []

    def __call__(self, kind, messages, schema):
        self.kinds.append(kind)
        reply = self.replies[kind].pop(0)
        text = reply if isinstance(reply, str) else json.dumps(reply)
        try:
            return json.loads(text), text
        except ValueError:
            return None, text


class Fixture:
    def __init__(self, results):
        self.results = results
        self.calls: list[tuple[str, dict, str]] = []

    def read(self, step, action, args, note):
        self.calls.append((action, args, note))
        r = self.results[(action, json.dumps(args, sort_keys=True))]
        if isinstance(r, Exception):
            raise r
        return r


def key(action, args):
    return (action, json.dumps(args, sort_keys=True))


def req(text="What are the comments on the shed task?", reads=READS):
    return pm.PlanRequest(request=text, reads=reads)


QUERY = {"steps": [
    {"id": "find", "action": "kanban_query", "args": {"query": "shed"}, "expect": "the task"},
    {"id": "read", "action": "kanban_read",
     "args": {"task_uuid": {"from": "find", "field": "uuid"}}, "expect": "its comments"}]}


def test_a_copy_binding_runs_without_a_resolve_call():
    world = Fixture({
        key("kanban_query", {"query": "shed"}): [{"kind": "task", "uuid": TASK, "name": "Paint"}],
        key("kanban_read", {"task_uuid": TASK}): [{"name": "Paint", "column": "Done"}],
    })
    chat = Script(plan=[QUERY], answer=[{"status": "answered", "text": "Done."}])
    run = pm.run_plan(req(), world, chat)
    assert run.outcome == "answered" and run.answer == "Done."
    assert chat.kinds == ["areas", "draft", "plan", "answer"]
    assert run.bindings == [{"step": "read", "argument": "task_uuid", "kind": "copy",
                             "source": "find"}]
    assert "task_uuid copied from find's uuid" in world.calls[1][2]


def test_several_results_cost_one_resolve_call_that_chooses():
    other = "a1b2c3d4-0000-4000-8000-000000000012"
    world = Fixture({
        key("kanban_query", {"query": "shed"}): [
            {"kind": "task", "uuid": other, "name": "Roof"},
            {"kind": "task", "uuid": TASK, "name": "Paint"}],
        key("kanban_read", {"task_uuid": TASK}): [{"name": "Paint", "column": "Done"}],
    })
    chat = Script(plan=[QUERY], resolve=[{"find_item": 2}],
                  answer=[{"status": "answered", "text": "Done."}])
    run = pm.run_plan(req(), world, chat)
    assert chat.kinds == ["areas", "draft", "plan", "resolve", "answer"]
    assert run.bindings[0]["kind"] == "choose" and run.bindings[0]["item"] == 2


def test_an_invalid_plan_gets_one_repair_and_the_check_is_reported():
    checks = []
    bad = {"steps": [{"id": "web", "action": "web_search",
                      "args": {"query": "shed"}, "expect": "x"}]}
    chat = Script(plan=[bad], plan_repair=["   "])
    run = pm.run_plan(req(), Fixture({}), chat, lambda w, p: checks.append((w, p)))
    assert run.outcome == "invalid plan"
    assert chat.kinds == ["areas", "draft", "plan", "plan_repair"]
    assert checks[:2] == [("areas", []), ("draft", [])]
    assert checks[2][0] == "plan" and checks[2][1]
    assert checks[3] == ("plan_repair", ["the answer is not an object with a steps list"])


def test_the_draft_goes_to_the_plan_call_after_the_request():
    r = req()
    system, user = (m["content"] for m in pm.plan_messages(r, DRAFT))
    assert system.endswith(pm.DRAFT_LINE)
    assert user == (f"{r.framed()}\n\nThe draft of the plan:\n"
                    "actions: find the task, then read it\n"
                    "expected: the task's column")
    assert pm.plan_messages(r) == [
        {"role": "system", "content": pm.PLAN_SYSTEM.format(
            operations=r.operations, reads=pm.MAX_READS)},
        {"role": "user", "content": r.framed()}]


def test_an_unusable_draft_is_reported_and_the_plan_is_made_without_it():
    checks, prompts = [], []
    chat = Script(draft=["   "], plan=[QUERY], answer=[{"status": "missing", "text": "?"}],
                  revise=[QUERY], revise_repair=[QUERY])

    def recording(kind, messages, schema):
        prompts.append((kind, messages[0]["content"]))
        return chat(kind, messages, schema)

    pm.run_plan(req(), Fixture({key("kanban_query", {"query": "shed"}): []}),
                recording, lambda w, p: checks.append((w, p)))
    assert checks[1] == ("draft", ["the answer is not an object"])
    assert pm.DRAFT_LINE not in dict(prompts)["plan"]
    assert pm.draft_problems({"actions": " ", "expected": 3}) == [
        "actions is missing or empty", "expected is missing or empty"]


def _draft_prompt(areas_reply, reads=READS):
    prompts = {}
    chat = Script(areas=[areas_reply], plan=["   "], plan_repair=["   "])

    def recording(kind, messages, schema):
        prompts[kind] = (messages[0]["content"], schema)
        return chat(kind, messages, schema)

    run = pm.run_plan(req(reads=reads), Fixture({}), recording)
    return run, prompts


def test_the_areas_call_sees_the_areas_and_no_reads():
    run, prompts = _draft_prompt(AREAS)
    system, schema = prompts["areas"]
    assert all(pm.AREA_TEXT[a] in system for a in pm.AREAS)
    assert not any(r in system for r in READS)
    assert schema["properties"]["areas"]["required"] == ["memory", "diary", "kanban", "python"]
    assert run.areas == {"memory": 2, "diary": 3, "kanban": 5, "python": 1}


def test_an_area_scored_1_is_left_out_of_the_draft():
    _, prompts = _draft_prompt({"reasoning": "r", "areas": {
        "memory": 4, "diary": 5, "kanban": 1, "python": 1}})
    draft = prompts["draft"][0]
    assert pm.OPERATION_TEXT["memory_query"] in draft
    assert pm.OPERATION_TEXT["diary_query"] in draft
    assert not any(r in draft for r in ("kanban_query", "kanban_read", "python_run"))
    # The plan call is still offered every read.
    assert pm.OPERATION_TEXT["kanban_read"] in prompts["plan"][0]


def test_the_draft_sees_every_read_when_the_scores_cant_be_used():
    for reply in ({"reasoning": "r", "areas": {"memory": 1, "diary": 1, "kanban": 1, "python": 1}},
                  {"reasoning": "r", "areas": {"memory": 4, "kanban": 7}},
                  "   "):
        _, prompts = _draft_prompt(reply)
        assert all(pm.OPERATION_TEXT[r] in prompts["draft"][0] for r in READS)


def test_only_the_offered_areas_are_scored():
    run, prompts = _draft_prompt({"reasoning": "r", "areas": {"memory": 5, "kanban": 1}},
                                 reads=("memory_query", "kanban_query", "kanban_read"))
    assert "diary" not in prompts["areas"][0]
    assert run.areas == {"memory": 5, "kanban": 1}
    assert pm.areas_problems({"areas": {"memory": True, "kanban": 3}},
                             ("memory", "kanban")) == ["memory has no score from 1 to 5"]


def test_a_python_step_runs_on_a_description_that_may_come_from_an_earlier_step():
    plan = {"steps": [
        {"id": "d", "action": "diary_query", "args": {"mode": "search", "query": "shed"},
         "expect": "the day"},
        {"id": "p", "action": "python_run", "args": {"description": {"from": "d"}},
         "expect": "the days since"}]}
    assert pm.plan_problems(plan, READS) == []
    assert pm.plan_problems({"steps": [{"id": "p", "action": "python_run", "args": {},
                                        "expect": "x"}]}, READS) == ["step 1 is missing description"]
    forms = pm.plan_schema(("python_run",))["properties"]["steps"]["items"]["anyOf"]
    assert forms[0]["properties"]["args"]["properties"]["description"] == {
        "anyOf": [{"type": "string"}, pm.REFERENCE_SCHEMA]}
    world = Fixture({
        key("diary_query", {"mode": "search", "query": "shed"}): [
            {"date": "1999-05-15", "citation": CITE_A, "text": "Painted the shed."}],
        key("python_run", {"description": "days from 1999-05-15 to 1999-06-01"}): [
            {"output": "17"}]})
    chat = Script(plan=[plan], resolve=[{"description": "days from 1999-05-15 to 1999-06-01"}],
                  answer=[{"status": "answered", "text": "17 days."}])
    run = pm.run_plan(req("how long since I painted the shed?"), world, chat)
    assert run.outcome == "answered" and world.calls[1][0] == "python_run"


def test_a_read_offered_nowhere_is_a_plan_problem():
    plan = {"steps": [{"id": "d", "action": "diary_query",
                       "args": {"mode": "search", "query": "x"}, "expect": "x"}]}
    assert pm.plan_problems(plan, ("memory_query",)) == [
        "step 1 uses 'diary_query', which is not one of memory_query"]


def test_the_plan_schema_offers_only_the_reads_given():
    schema = pm.plan_schema(("memory_query",))
    forms = schema["properties"]["steps"]["items"]["anyOf"]
    assert [f["properties"]["action"]["enum"] for f in forms] == [["memory_query"]]


def test_a_failed_read_triggers_the_one_revision():
    world = Fixture({
        key("kanban_query", {"query": "shed"}): pm.OperationError("boom"),
        key("kanban_query", {"query": "paint shed"}): [
            {"kind": "task", "uuid": TASK, "name": "Paint"}],
    })
    revision = {"steps": [{"id": "again", "action": "kanban_query",
                           "args": {"query": "paint shed"}, "expect": "x"}]}
    chat = Script(plan=[QUERY], revise=[revision],
                  answer=[{"status": "answered", "text": "Found it."}])
    run = pm.run_plan(req(), world, chat)
    assert run.revision["trigger"] == "step find failed: boom"
    assert chat.kinds == ["areas", "draft", "plan", "revise", "answer"]
    assert run.outcome == "answered"


def test_an_answer_that_leaves_out_an_aimed_result_is_sent_back_once():
    plan = {"steps": [
        {"id": "s", "action": "diary_query", "args": {"mode": "search", "query": "shed"},
         "expect": "x"},
        {"id": "d", "action": "diary_query",
         "args": {"mode": "day", "citation": {"from": "s", "field": "citation"},
                  "offset_days": 1}, "expect": "x"}]}
    world = Fixture({
        key("diary_query", {"mode": "search", "query": "shed"}): [
            {"date": "1999-05-15", "citation": CITE_A, "text": "Painted the shed."}],
        key("diary_query", {"mode": "day", "citation": CITE_A, "offset_days": 1}): [
            {"date": "1999-05-16", "citation": CITE_B, "text": "Washed the brushes."},
            {"date": "1999-05-16", "citation": CITE_B, "text": "Walked to the lake."}],
    })
    checks = []
    chat = Script(plan=[plan],
                  answer=[{"status": "answered", "text": "You washed the brushes."}],
                  answer_again=[{"status": "answered",
                                 "text": "You washed the brushes and walked to the lake."}])
    run = pm.run_plan(req("the day after I painted the shed?"), world, chat,
                      lambda w, p: checks.append((w, p)))
    assert chat.kinds == ["areas", "draft", "plan", "answer", "answer_again"]
    assert run.answer.endswith("lake.")
    assert checks[-1] == ("coverage", ["leaves out: Walked to the lake."])


def test_the_call_budget_ends_the_run():
    chat = Script(plan=[QUERY], answer=[{"status": "missing", "text": "?"}] * 3,
                  revise=[QUERY | {"steps": [dict(QUERY["steps"][0], id="f2")]}],
                  revise_repair=[QUERY | {"steps": [dict(QUERY["steps"][0], id="f3")]}],
                  resolve=[{"find_item": 1}] * 5)
    world = Fixture({
        key("kanban_query", {"query": "shed"}): [],
    })
    run = pm.run_plan(req(), world, chat)
    # The read finds nothing, so the copy fails; the revision repeats the
    # read, which the check refuses, and so does the repair.
    assert run.outcome in ("missing", "budget exhausted")
    assert len(run.calls) <= pm.MAX_CALLS
    assert run.revision["valid"] is False
    assert len(run.reads) == 1


def test_the_request_is_framed_after_the_conversation():
    r = pm.PlanRequest(request="and the day after?", reads=READS,
                       context="user: when did I paint the shed?")
    assert pm.plan_messages(r)[1]["content"] == (
        "Earlier in the conversation:\nuser: when did I paint the shed?\n\n"
        "The request:\nand the day after?")


def test_the_frame_puts_summaries_then_messages_then_the_request_then_the_time():
    r = pm.PlanRequest(request="and then?", reads=READS, context="user: hi",
                       background="topics", now="Friday 1999-12-31 23:59 CET")
    framed = r.framed()
    assert "local time" not in framed
    assert framed.index(pm.BACKGROUND_LINE) < framed.index("Earlier in the conversation:\nuser: hi") \
        < framed.index("The request:\nand then?")
    assert framed.endswith("The request:\nand then?")
    for messages in (pm.areas_messages(r), pm.draft_messages(r), pm.plan_messages(r),
                     pm.answer_messages(r, [])):
        assert messages[0]["content"].endswith(
            "\n\nThe user's local time now: Friday 1999-12-31 23:59 CET")
    assert pm.PlanRequest(request="hi", reads=READS).framed() == "hi"


def test_a_revision_may_not_repeat_a_read_that_ran():
    ran = {pm.read_key("kanban_query", {"query": "Shed"})}
    step = {"id": "again", "action": "kanban_query", "args": {"query": "shed"},
            "expect": "x"}
    problems = pm.plan_problems({"steps": [step]}, READS, {"s1": "kanban_query"}, 4, ran)
    assert problems == ["step 1 runs kanban_query with the same arguments as a "
                        "read that already ran; its results are already in"]
    other = {**step, "args": {"query": "roof"}}
    assert pm.plan_problems({"steps": [other]}, READS, {"s1": "kanban_query"}, 4, ran) == []


def test_the_answer_speaks_with_the_persona():
    r = pm.PlanRequest(request="hi", reads=READS, persona="Terse.")
    assert pm.answer_messages(r, [])[0]["content"].endswith(
        "Write text in the voice of this persona:\nTerse.")


def test_the_answer_takes_the_request_language_unless_a_tag_is_decided():
    untagged = pm.answer_messages(pm.PlanRequest(request="hi", reads=READS), [])
    assert "in the language the request is written in." in untagged[0]["content"]
    tagged = pm.answer_messages(
        pm.PlanRequest(request="hi", reads=READS, language="en-US"), [])
    assert ("written in the language with the BCP 47 tag en-US, whatever "
            "language the results are written in.") in tagged[0]["content"]
    assert "the request is written in" not in tagged[0]["content"]


def test_top_language_takes_the_highest_score_and_the_first_of_a_tie():
    from agents.assistant import ResponseLanguageClassification as C
    from agents.assistant import ResponseLanguageItem as I
    assert top_language(None) == ""
    assert top_language(C(reason="r", languages=[
        I(code="da-DK", score=2), I(code="en-US", score=5)])) == "en-US"
    assert top_language(C(reason="r", languages=[
        I(code="en-US", score=4), I(code="da-DK", score=4)])) == "en-US"


# --- the assistant binding's pure parts ----------------------------------------

def test_schema_model_sends_the_schema_exactly_and_accepts_any_object():
    schema = pm.plan_schema(READS)
    model = schema_model(schema)
    assert model.model_json_schema() == schema
    assert model.model_validate({"steps": [{"a": 1}]}).model_dump() == {"steps": [{"a": 1}]}


def test_memory_items_take_the_text_after_the_tags():
    uuid = "11111111-2222-4333-8444-555555555555"
    text = f"Recalled memory format\nlegend\n\n<fence>\n{uuid}, fact, normal, said: The shed is green.\n</fence>"
    data = {"shown_items": [{"link": uuid, "name": "The shed is gre"}]}
    assert memory_items(text, data) == [{"uuid": uuid, "text": "The shed is green."}]


def test_diary_items_split_the_observation_by_citation():
    text = ("diary_query timeline: 2 excerpts\n"
            "source Diary · snapshot 1999-06-01\n"
            f"--- 1999/05 · 1999-05-16 · {CITE_A}\nWashed the brushes.\n"
            f"--- 1999/05 · 1999-05-16 · {CITE_B}\nWalked to the lake.\n")
    data = {"injected": [CITE_A, CITE_B],
            "returned": [{"citation": CITE_A, "date_local": "1999-05-16"},
                         {"citation": CITE_B, "date_local": "1999-05-16"}]}
    assert diary_items(text, data) == [
        {"date": "1999-05-16", "citation": CITE_A, "text": "Washed the brushes."},
        {"date": "1999-05-16", "citation": CITE_B, "text": "Walked to the lake."}]


def test_kanban_items():
    text = json.dumps({"candidates": [{"kind": "task", "uuid": TASK, "name": "Paint",
                                       "match": "exact"}]})
    assert kanban_query_items(text, {"count": 1}) == [
        {"kind": "task", "uuid": TASK, "name": "Paint"}]
    assert kanban_query_items("No kanban board...", {"count": 0}) == []
    task = json.dumps({"taskId": TASK, "title": "Paint", "columnName": "Done",
                       "boardName": "Home", "description": "Two coats."})
    assert kanban_read_items(task) == [{"name": "Paint", "column": "Done",
                                        "board": "Home", "description": "Two coats."}]
    board = json.dumps({"boardId": TASK, "name": "Home", "columns": [
        {"name": "To do", "tasks": [{"title": "Roof"}]}, {"name": "Done", "tasks": []}]})
    assert kanban_read_items(board) == [{"name": "Home", "columns": ["To do", "Done"],
                                         "tasks": ["Roof (To do)"]}]


def test_a_diary_day_runs_as_a_one_day_timeline_from_a_read_entry():
    args = {"mode": "day", "citation": CITE_A, "offset_days": -1}
    assert production_args("diary_query", args, {CITE_A: "1999-05-08"}) == {
        "mode": "timeline", "date_from": "1999-05-07", "date_to": "1999-05-07"}
    with pytest.raises(pm.OperationError):
        production_args("diary_query", args, {})
    assert production_args("kanban_query", {"query": "x"}, {}) == {"query": "x"}


def test_render_context_keeps_the_window_and_caps_by_age():
    agent = "a0000000-0000-4000-8000-000000000000"
    msgs = ([{"sender_uuid": "h", "text": f"old {i}"} for i in range(3)]
            + [{"sender_uuid": "h", "text": "x" * 700}, {"sender_uuid": agent, "text": "ok"}])
    lines = render_context(msgs, agent, count=2,
                           limit=lambda age: 600 if age else 50).splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("user: x") and lines[0].count("x") <= 600
    assert lines[1] == "assistant: ok"


def test_render_background_labels_topics_and_the_earlier_stretch():
    from types import SimpleNamespace as B
    assert render_background(None) == ""
    text = render_background(B(topics="garden", earlier="the shed came up"))
    assert text == ("What the conversation keeps coming back to:\ngarden\n\n"
                    "The stretch just before the messages below:\nthe shed came up")
    assert render_background(B(topics="", earlier="e")).startswith("The stretch")
