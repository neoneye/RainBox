"""The plan mode's engine (agents/plan_mode.py) and the pure parts of its
assistant binding (agents/assistant_plan.py): scripted model, fixture reads,
no database."""

import json

import pytest

from agents import plan_mode as pm
from agents.assistant_plan import (
    diary_items, kanban_query_items, kanban_read_items, memory_items,
    production_args, schema_model, top_language)

TASK = "a1b2c3d4-0000-4000-8000-000000000011"
CITE_A = "diary:0f0f0f0f-0000-4000-8000-000000000001:0-40"
CITE_B = "diary:0f0f0f0f-0000-4000-8000-000000000001:41-90"
READS = pm.READS
AREAS = {"reasoning": "a task on the boards",
         "areas": {"memory": 2, "diary": 3, "kanban": 5, "python": 1}}
DRAFT = {"actions": "find the task, then read it", "expected": "the task's column"}
REWRITE = {"retry_score": 1, "clarity_score": 5,
           "about_user": 5, "about_assistant": 1, "about_other": 1,
           "cleaned_prompt": "What are the comments on the shed task?"}


class Script:
    """A chat that answers each call kind from a queue, recording the kinds."""

    def __init__(self, **replies):
        replies.setdefault("rewrite", [REWRITE])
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
    assert chat.kinds == ["rewrite", "areas", "draft", "plan", "answer"]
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
    assert chat.kinds == ["rewrite", "areas", "draft", "plan", "resolve", "answer"]
    assert run.bindings[0]["kind"] == "choose" and run.bindings[0]["item"] == 2


def test_an_invalid_plan_gets_one_repair_and_the_check_is_reported():
    checks = []
    bad = {"steps": [{"id": "web", "action": "web_search",
                      "args": {"query": "shed"}, "expect": "x"}]}
    chat = Script(plan=[bad], plan_repair=["   "])
    run = pm.run_plan(req(), Fixture({}), chat, lambda w, p: checks.append((w, p)))
    assert run.outcome == "invalid plan"
    assert chat.kinds == ["rewrite", "areas", "draft", "plan", "plan_repair"]
    assert checks[:3] == [("rewrite", []), ("areas", []), ("draft", [])]
    assert checks[3][0] == "plan" and checks[3][1]
    assert checks[4] == ("plan_repair", ["the answer is not an object with a steps list"])


def test_the_draft_goes_to_the_plan_call_after_the_request():
    r = req()
    system, user = (m["content"] for m in pm.plan_messages(r, DRAFT))
    assert system.endswith(pm.DRAFT_LINE)
    assert user == (f"{r.framed()}\n<plan_draft>"
                    "actions: find the task, then read it\n"
                    "expected: the task&apos;s column</plan_draft>".replace("&apos;", "'"))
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
    assert checks[2] == ("draft", ["the answer is not an object"])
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
    assert chat.kinds == ["rewrite", "areas", "draft", "plan", "revise", "answer"]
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
    assert chat.kinds == ["rewrite", "areas", "draft", "plan", "answer", "answer_again"]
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


def test_a_call_starts_with_the_head_and_ends_with_its_own_sections():
    head = ("<conversation_history_xml>\n  <message role=\"user\">hi</message>\n"
            "</conversation_history_xml>\n<current_user_request>and then?</current_user_request>")
    r = pm.PlanRequest(request="and then?", reads=READS, head=head,
                       now="Friday 1999-12-31 23:59 CET")
    assert pm.plan_messages(r)[1]["content"] == head
    reads = [{"step": "s", "action": "kanban_query", "args": {"query": "a<b"}, "items": []}]
    assert pm.answer_messages(r, reads)[1]["content"] == (
        head + '\n<read_results>s: kanban_query {"query": "a&lt;b"}\n(no results)</read_results>')
    for messages in (pm.areas_messages(r), pm.draft_messages(r), pm.plan_messages(r),
                     pm.answer_messages(r, [])):
        assert "local time" not in messages[1]["content"]
        assert messages[0]["content"].endswith(
            "\n\nThe user's local time now: Friday 1999-12-31 23:59 CET")
    # Without a head, the request alone, as the section the head would end with.
    assert pm.PlanRequest(request="a & b", reads=READS).framed() == (
        "<current_user_request>a &amp; b</current_user_request>")


AS_WRITTEN = pm.REQUEST_TURN_LINE.format(wording=pm.REQUEST_AS_WRITTEN)
RESTATED = pm.REQUEST_TURN_LINE.format(wording=pm.REQUEST_RESTATED)


def WORLD():
    return Fixture({
        key("kanban_query", {"query": "shed"}): [{"kind": "task", "uuid": TASK, "name": "Paint"}],
        key("kanban_read", {"task_uuid": TASK}): [{"name": "Paint", "column": "Done"}]})


def _sent(request, **replies):
    """Every call of a run that plans one kanban_query: {kind: messages}."""
    chat = Script(plan=[QUERY], answer=[{"status": "answered", "text": "none"}], **replies)
    sent = {}

    def recording(kind, messages, schema):
        sent[kind] = (messages, schema)
        return chat(kind, messages, schema)

    run = pm.run_plan(request, WORLD(), recording)
    return run, sent


def test_the_rewrite_runs_first_and_its_cleaned_prompt_is_the_request_after_it():
    turns = ({"role": "assistant", "content": "Context received."},
             {"role": "user", "content": "anything about the shed?"},
             {"role": "assistant", "content": "One task."},
             {"role": "user", "content": "try again"})
    rewrite = {"retry_score": 5, "clarity_score": 4,
               "about_user": 2, "about_assistant": 1, "about_other": 1,
               "cleaned_prompt": " Tell me what the boards hold about the shed. "}
    run, sent = _sent(pm.PlanRequest(request="try again", reads=READS, head="<h/>", turns=turns),
                      rewrite=[rewrite])
    assert list(sent) == ["rewrite", "areas", "draft", "plan", "answer"]
    assert run.rewrite == {"retry_score": 5, "clarity_score": 4,
                           "about_user": 2, "about_assistant": 1, "about_other": 1,
                           "cleaned_prompt": "Tell me what the boards hold about the shed.",
                           "about_people": ()}
    messages, schema = sent["rewrite"]
    assert schema == pm.REWRITE_SCHEMA
    # The scores come before the prompt they were decided ahead of.
    assert list(schema["properties"]) == [
        "retry_score", "clarity_score", "about_user", "about_assistant",
        "about_other", "cleaned_prompt"]
    assert messages[0]["content"] == f"{pm.REWRITE_SYSTEM}\n\n{AS_WRITTEN} {pm.EXCHANGE_LINE}"
    assert messages[2:] == list(turns)
    for kind in ("areas", "draft", "plan", "answer"):
        messages, _ = sent[kind]
        assert messages[2:5] == list(turns[:3])
        assert messages[5] == {"role": "user",
                               "content": "Tell me what the boards hold about the shed."}
        assert RESTATED in messages[0]["content"] and AS_WRITTEN not in messages[0]["content"]
        assert "try again" not in json.dumps(messages)


def test_without_turns_the_cleaned_prompt_is_the_request_section():
    _, sent = _sent(pm.PlanRequest(request="again", reads=READS), rewrite=[
        {**REWRITE, "retry_score": 4, "clarity_score": 3,
         "cleaned_prompt": "List the shed tasks."}])
    assert sent["rewrite"][0][1]["content"] == "<current_user_request>again</current_user_request>"
    assert sent["areas"][0][1]["content"] == (
        "<current_user_request>List the shed tasks.</current_user_request>")


def test_an_unusable_rewrite_is_reported_and_the_request_stays_as_written():
    turns = ({"role": "assistant", "content": "Context received."},
             {"role": "user", "content": "try again"})
    checks = []
    chat = Script(rewrite=[{**REWRITE, "retry_score": 9, "clarity_score": True,
                            "cleaned_prompt": " "}],
                  plan=[QUERY], answer=[{"status": "answered", "text": "none"}])
    sent = {}

    def recording(kind, messages, schema):
        sent[kind] = messages
        return chat(kind, messages, schema)

    run = pm.run_plan(pm.PlanRequest(request="try again", reads=READS, turns=turns),
                      WORLD(), recording, lambda w, p: checks.append((w, p)))
    assert checks[0] == ("rewrite", ["retry_score is not a score from 1 to 5",
                                     "clarity_score is not a score from 1 to 5",
                                     "cleaned_prompt is empty"])
    assert run.rewrite is None
    assert sent["answer"][2:] == list(turns)
    assert AS_WRITTEN in sent["answer"][0]["content"]
    assert pm.rewrite_problems("  ") == ["the answer is not an object"]


def test_a_request_rendered_into_the_head_is_not_rewritten():
    head = "<current_user_request>again</current_user_request>"
    run, sent = _sent(pm.PlanRequest(request="again", reads=READS, head=head))
    assert "rewrite" not in sent and run.rewrite is None
    assert sent["areas"][0][1]["content"] == head


def test_the_request_as_its_own_message_ends_every_call():
    ack = {"role": "assistant", "content": "Context received."}
    request = {"role": "user", "content": "try again"}
    head = "<conversation_history_xml>\n  <none />\n</conversation_history_xml>"
    r = pm.PlanRequest(request="try again", reads=READS, head=head, turns=(ack, request),
                       now="Friday 1999-12-31 23:59 CET")
    reads = [{"step": "s", "action": "kanban_query", "args": {"query": "a"}, "items": []}]
    resolve, _schema = pm.resolution_messages(
        r, [], {"id": "s2"}, {"s": [{}, {}]}, [], {"s": [{"uuid": "u", "name": "n"}] * 2})
    for messages in (pm.areas_messages(r), pm.draft_messages(r), pm.plan_messages(r),
                     pm.plan_messages(r, {"actions": "a", "expected": "e"}),
                     pm.revision_messages(r, [], reads, "why", 2), resolve,
                     pm.answer_messages(r, reads)):
        assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
        assert messages[1]["content"].startswith(head)
        assert "current_user_request" not in messages[1]["content"]
        assert messages[2:] == [ack, request]
        system = messages[0]["content"]
        assert AS_WRITTEN in system and pm.EXCHANGE_LINE not in system
        assert system.endswith("\n\nThe user's local time now: Friday 1999-12-31 23:59 CET")
    exchange = (ack, {"role": "user", "content": "where?"},
                {"role": "assistant", "content": "there"}, request)
    r = pm.PlanRequest(request="try again", reads=READS, head=head, turns=exchange)
    messages = pm.answer_messages(r, reads)
    assert messages[2:] == list(exchange)
    assert messages[0]["content"].endswith(f"{AS_WRITTEN} {pm.EXCHANGE_LINE}")


def test_a_repair_follows_the_request_message():
    turns = ({"role": "assistant", "content": "Context received."},
             {"role": "user", "content": "anything about the shed?"})
    bad = {"steps": [{"id": "s1", "action": "nope", "args": {}, "expect": "x"}]}
    sent = []

    def chat(kind, messages, schema):
        sent.append((kind, messages))
        return bad, json.dumps(bad)

    pm.run_plan(pm.PlanRequest(request="anything about the shed?", reads=("kanban_query",),
                               turns=turns), None, chat)
    kind, messages = sent[-1]
    assert kind.endswith("_repair")
    assert [m["role"] for m in messages] == [
        "system", "user", "assistant", "user", "assistant", "user"]
    assert messages[2:4] == list(turns)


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




PEOPLE = (("human.ada", "Ada Quist (b. 1950). Mother of Cleo."), ("human.ben", ""))


class Scoped(Fixture):
    """A world that records whose facts its reads were scoped to."""

    def about(self, people):
        self.scoped = people


def _scoped(request, rewrite):
    world = Scoped(WORLD().results)
    chat = Script(plan=[QUERY], answer=[{"status": "answered", "text": "none"}],
                  rewrite=[rewrite])
    sent, checks = {}, []

    def recording(kind, messages, schema):
        sent[kind] = (messages, schema)
        return chat(kind, messages, schema)

    run = pm.run_plan(request, world, recording, lambda what, problems: checks.append((what, problems)))
    return run, sent, world, checks


def test_with_people_the_rewrite_chooses_whose_facts_the_request_asks_for():
    req = pm.PlanRequest(request="what films does my mother like", reads=READS,
                         people=PEOPLE, user_person="human.cleo")
    run, sent, world, _ = _scoped(req, {**REWRITE, "about_people": ["human.ada", "human.ada"]})
    assert run.rewrite["about_people"] == ("human.ada",) and world.scoped == ("human.ada",)
    messages, schema = sent["rewrite"]
    assert list(schema["properties"]) == [*pm.REWRITE_KEYS, "about_people"]
    assert schema["properties"]["about_people"]["items"]["enum"] == ["human.ada", "human.ben"]
    assert schema["required"] == [*pm.REWRITE_KEYS, "about_people"]
    assert pm.ABOUT_LINE in messages[0]["content"]
    # The user has no line of their own in people, so nothing points at one.
    assert "The user is" not in messages[0]["content"]
    assert messages[1]["content"].endswith(
        "<people>human.ada: Ada Quist (b. 1950). Mother of Cleo.\nhuman.ben</people>")
    for kind in ("areas", "draft", "plan", "answer"):
        assert "<people>" not in sent[kind][0][1]["content"]


def test_a_user_listed_in_people_is_pointed_at():
    req = pm.PlanRequest(request="my films", reads=READS,
                         people=PEOPLE, user_person="human.ada")
    _, sent, world, _ = _scoped(req, {**REWRITE, "about_people": []})
    assert pm.USER_PERSON_LINE.format(person="human.ada") in sent["rewrite"][0][0]["content"]
    assert world.scoped == ()


def test_an_about_outside_people_makes_the_rewrite_unusable():
    req = pm.PlanRequest(request="my films", reads=READS, people=PEOPLE)
    run, _, world, checks = _scoped(req, {**REWRITE, "about_people": ["human.zed"]})
    assert run.rewrite is None and world.scoped == ()
    assert checks[0] == ("rewrite", ["about_people names 'human.zed', which is not in people"])
    assert pm.rewrite_problems(REWRITE, ("human.ada",)) == ["about_people is not a list"]


def test_without_people_the_rewrite_names_nobody_and_the_reads_are_the_user_s():
    run, sent, world, _ = _scoped(pm.PlanRequest(request="my films", reads=READS), REWRITE)
    assert sent["rewrite"][1] == pm.REWRITE_SCHEMA
    assert pm.ABOUT_LINE not in sent["rewrite"][0][0]["content"]
    assert run.rewrite["about_people"] == () and world.scoped == ()


def test_a_who_score_outside_the_scale_makes_the_rewrite_unusable():
    assert pm.rewrite_problems({**REWRITE, "about_other": 6}) == [
        "about_other is not a score from 1 to 5"]
    assert pm.rewrite_problems({k: v for k, v in REWRITE.items() if k != "about_user"}) == [
        "about_user is not a score from 1 to 5"]
