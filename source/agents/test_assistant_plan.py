"""The room's answer mode: Loop, Plan, or Both (the loop's reply and the plan
mode's alternative). Scripted model, real database (rainbox_claude)."""

import json
from uuid import UUID, uuid4

import pytest

import db
from db import AssistantRun, AssistantStep
from agents.assistant import (
    AssistantActionName, AssistantAgent, AssistantObservation, AssistantStepDecision)
from agents.assistant_fakes import scripted_decisions
from agents.config import ASSISTANT_UUID

FACT = "11111111-2222-4333-8444-555555555555"
MEMORY_TEXT = (f"Recalled memory format\nlegend\n\n<fence>\n"
               f"{FACT}, fact, normal, said: The shed is green.\n</fence>")
PLAN = {"steps": [{"id": "s1", "action": "memory_query",
                   "args": {"queries": ["shed colour"]}, "expect": "the colour"}]}


@pytest.fixture
def app_ctx():
    app = db.make_app()
    db.init_db(app)
    ctx = app.app_context()
    ctx.push()
    try:
        yield app
    finally:
        ctx.pop()


@pytest.fixture
def room(app_ctx):
    human = db.get_human_user()
    chatroom = db.create_chatroom(f"answer-mode-{uuid4().hex[:8]}", human.uuid,
                                  [ASSISTANT_UUID])
    msg = db.post_chat_message(chatroom.uuid, human.uuid, "What colour is the shed?")
    try:
        yield chatroom.uuid, msg.uuid
    finally:
        db.session.rollback()
        db.session.query(AssistantRun).filter(
            AssistantRun.room_uuid == chatroom.uuid).delete()
        db.session.query(db.AnswerPreference).filter(
            db.AnswerPreference.room_uuid == chatroom.uuid).delete()
        db.session.query(db.Chatroom).filter(db.Chatroom.uuid == chatroom.uuid).delete()
        db.session.commit()


def _agent(plan_replies: dict[str, list] | None, *, fail: bool = False) -> AssistantAgent:
    agent = AssistantAgent(agent_uuid=ASSISTANT_UUID, name="assistant", send=lambda _: None)
    agent._plan_slot = lambda: ([uuid4()], None, "decide")
    replies = {k: list(v) for k, v in (plan_replies or {}).items()}

    def completion(*, system_prompt, user_prompt, response_model, purpose,
                   candidate_model_uuids, followup_turns=None, validator=None):
        agent._last_usage = {"input": 10, "output": 5, "ms": 7}
        agent._last_model_uuid = None
        agent._last_reasoning = None
        agent._last_rejected_attempts = []
        if fail:
            agent._last_response_text = None
            raise RuntimeError("no model answered")
        reply = replies[purpose.removeprefix("assistant.")].pop(0)
        agent._last_response_text = json.dumps(reply)
        return response_model.model_validate(reply)

    agent._structured_completion = completion

    def dispatch(ctx, decision):
        assert decision.action is AssistantActionName.MEMORY_QUERY
        return AssistantObservation(
            ok=True, text=MEMORY_TEXT,
            data={"shown_items": [{"link": FACT, "name": "The shed is green."}]})

    agent._dispatch_action = dispatch
    return agent


def _payload(room_uuid, message_uuid):
    return {"room_uuid": str(room_uuid), "message_uuid": str(message_uuid)}


def _agent_rows(room_uuid):
    return [m for m in db.list_room_messages(room_uuid) if m["sender_type"] == "agent"
            and m["kind"] in ("message", "alternative")]


def _reply(text):
    return AssistantStepDecision(reason="done", action=AssistantActionName.REPLY,
                                 args={"message": text})


AREAS = {"reasoning": "a stored fact",
         "areas": {"memory": 5, "diary": 1, "kanban": 1, "python": 1}}
DRAFT = {"actions": "search the facts", "expected": "the colour"}
REWRITE = {"retry_score": 1, "clarity_score": 5,
           "about_user": 1, "about_assistant": 1, "about_other": 1,
           "cleaned_prompt": "What colour is the shed?"}
GOOD = {"rewrite_prompt": [REWRITE], "plan_identify_areas": [AREAS], "plan_create_draft": [DRAFT], "plan_from_draft": [PLAN], "plan_answer": [{"status": "answered", "text": "It is green."}]}


def test_loop_is_the_default_and_runs_no_plan(room):
    room_uuid, message_uuid = room
    agent = _agent(None)
    agent._decide_next_step = scripted_decisions(_reply("Green."))
    agent.handle(uuid4(), _payload(room_uuid, message_uuid))
    assert [m["kind"] for m in _agent_rows(room_uuid)] == ["message"]
    run = db.session.query(AssistantRun).filter_by(room_uuid=room_uuid).one()
    assert "answer_mode" not in run.metadata_


def test_plan_mode_answers_with_a_reply_and_records_every_call_and_read(room):
    room_uuid, message_uuid = room
    db.set_member_answer_mode(room_uuid, ASSISTANT_UUID, "plan")
    agent = _agent(GOOD)
    result = agent.handle(uuid4(), _payload(room_uuid, message_uuid))
    rows = _agent_rows(room_uuid)
    assert [(m["kind"], m["text"]) for m in rows] == [("message", "It is green.")]
    assert rows[0]["meta"]["answer_mode"] == "plan"
    assert result["status"] == "finished"
    run = db.session.query(AssistantRun).filter_by(room_uuid=room_uuid).one()
    assert run.metadata_["answer_mode"] == "plan"
    assert run.status == "finished"
    steps = (db.session.query(AssistantStep).filter_by(run_uuid=run.uuid)
             .order_by(AssistantStep.step_index).all())
    assert [s.action for s in steps] == [
        "response_language_classifier", "plan_identify_areas", "plan_check",
        "plan_create_draft", "plan_check", "plan_from_draft", "plan_check", "memory_query",
        "plan_answer"]
    assert steps[7].args == {"queries": ["shed colour"]}
    assert "plan step s1" in steps[7].reason
    # The code check makes no call, and is still on /assistant.
    events = db.run_events(run, steps)
    assert any(e["kind"] == "action" and e["label"] == "plan_check" for e in events)


def test_a_python_step_runs_the_program_the_loops_writer_wrote(room):
    room_uuid, message_uuid = room
    db.set_member_answer_mode(room_uuid, ASSISTANT_UUID, "plan")
    plan = {"steps": [{"id": "p", "action": "python_run",
                       "args": {"description": "525 feet in meters"}, "expect": "meters"}]}
    agent = _agent(GOOD | {"plan_from_draft": [plan]})
    written, ran = [], []

    def write(decision, *, step_index, messages):
        written.append((decision.args, messages[-1]["text"]))
        return {**decision.args, "code": "print(525 * 0.3048)\n"}

    def dispatch(ctx, decision):
        ran.append((decision.action, decision.args))
        return AssistantObservation(ok=True, text="160.02")

    agent._write_python_program = write
    agent._dispatch_action = dispatch
    agent.handle(uuid4(), _payload(room_uuid, message_uuid))
    assert written == [({"description": "525 feet in meters"}, "What colour is the shed?")]
    assert ran == [(AssistantActionName.PYTHON_RUN,
                    {"description": "525 feet in meters", "code": "print(525 * 0.3048)\n"})]


def test_the_classified_language_reaches_the_answer_call(room):
    """Results in another language than the request pulled the answer into
    theirs; the loop's classifier decides the reply language for the plan
    mode too, and its top tag is the answer call's."""
    from agents.assistant import (
        ResponseLanguageClassification, ResponseLanguageItem)
    room_uuid, message_uuid = room
    db.set_member_answer_mode(room_uuid, ASSISTANT_UUID, "plan")
    agent = _agent(GOOD)
    agent._response_language_gate_enabled = lambda: False
    agent._request_response_language_classification = (
        lambda **_: ResponseLanguageClassification(reason="English request.", languages=[
            ResponseLanguageItem(code="da-DK", score=2),
            ResponseLanguageItem(code="en-GB", score=5)]))
    seen = {}
    completion = agent._structured_completion

    def recording(**kw):
        seen[kw["purpose"]] = kw["system_prompt"]
        return completion(**kw)

    agent._structured_completion = recording
    agent.handle(uuid4(), _payload(room_uuid, message_uuid))
    assert "BCP 47 tag en-GB," in seen["assistant.plan_answer"]
    run = db.session.query(AssistantRun).filter_by(room_uuid=room_uuid).one()
    first = (db.session.query(AssistantStep).filter_by(run_uuid=run.uuid)
             .order_by(AssistantStep.step_index).first())
    assert (first.action, first.phase) == ("response_language_classifier", "observed")


def test_the_plan_call_sees_the_loops_window_and_the_time_in_its_system_prompt(room):
    room_uuid, _ = room
    db.set_member_answer_mode(room_uuid, ASSISTANT_UUID, "plan")
    human = db.get_human_user()
    for n in range(6):
        db.post_chat_message(room_uuid, human.uuid, f"earlier message {n}")
    request = db.post_chat_message(room_uuid, human.uuid, "What colour is the shed?")
    agent = _agent(GOOD)
    seen, seen_system = {}, {}
    completion = agent._structured_completion

    def recording(**kw):
        seen.setdefault(kw["purpose"], kw["user_prompt"])
        seen_system.setdefault(kw["purpose"], kw["system_prompt"])
        return completion(**kw)

    agent._structured_completion = recording
    agent.handle(uuid4(), _payload(room_uuid, request.uuid))
    prompt = seen["assistant.plan_from_draft"]
    # The loop's builder: the request leads in the single_turn layout (this
    # test's), and follows the history in the layouts that send it last.
    assert ">earlier message 0</message>" in prompt
    assert prompt.index("earlier message 5") < prompt.index("</conversation_history_xml>") \
        < prompt.index("<plan_draft>")
    assert prompt.index("<current_user_request>What colour is the shed?</current_user_request>") \
        < prompt.index("<plan_draft>")
    assert "local time" not in prompt
    assert "\n\nThe user's local time now: " in seen_system["assistant.plan_from_draft"]


def test_in_the_exchange_turns_layout_the_request_is_the_final_message(room, monkeypatch):
    import agents.assistant as assistant_module
    from chat.prompt_layout import (
        EXCHANGE_TURNS_ACKNOWLEDGEMENT, REQUEST_TURN_ACKNOWLEDGEMENT)
    room_uuid, message_uuid = room
    db.set_member_answer_mode(room_uuid, ASSISTANT_UUID, "plan")
    monkeypatch.setattr(assistant_module, "current_prompt_layout",
                        lambda: assistant_module.EXCHANGE_TURNS)

    def run(request_uuid):
        agent = _agent(GOOD)
        seen = {}
        completion = agent._structured_completion

        def recording(**kw):
            seen.setdefault(kw["purpose"], kw)
            return completion(**kw)

        agent._structured_completion = recording
        agent.handle(uuid4(), _payload(room_uuid, request_uuid))
        return seen

    # No exchange before the request: the acknowledgement, then the request.
    seen = run(message_uuid)
    assert len(seen) > 1
    for call in seen.values():
        assert call["user_prompt"].startswith("<conversation_history_xml>")
        assert "<current_user_request>" not in call["user_prompt"]
        assert call["followup_turns"] == [
            {"role": "assistant", "content": REQUEST_TURN_ACKNOWLEDGEMENT},
            {"role": "user", "content": "What colour is the shed?"}]
        assert "follows as a user message of its own" in call["system_prompt"]
        assert "latest exchange" not in call["system_prompt"]
    answer = seen["assistant.plan_answer"]["user_prompt"]
    assert answer.index("</conversation_history_xml>") < answer.index("<read_results>")

    # The user's previous message and this agent's reply to it (the first
    # run's answer) stand before the next request.
    replied = db.list_room_messages(room_uuid)[-1]["text"]
    again = db.post_chat_message(room_uuid, db.get_human_user().uuid, "try again")
    seen = run(again.uuid)
    assert list(seen)[:2] == ["assistant.rewrite_prompt", "assistant.plan_identify_areas"]
    for purpose, call in seen.items():
        # The rewrite reads the request as written; its cleaned_prompt is the
        # request of every call after it.
        rewrite = purpose == "assistant.rewrite_prompt"
        assert call["followup_turns"] == [
            {"role": "assistant", "content": EXCHANGE_TURNS_ACKNOWLEDGEMENT},
            {"role": "user", "content": "What colour is the shed?"},
            {"role": "assistant", "content": replied},
            {"role": "user", "content": "try again" if rewrite else "What colour is the shed?"}]
        assert "latest exchange is repeated as turns of its own" in call["system_prompt"]
        assert ("in the user's own words" in call["system_prompt"]) is rewrite
        assert ("restated from the user's words" in call["system_prompt"]) is not rewrite
    actions = [s.action for s in db.session.query(AssistantStep)
               .filter(AssistantStep.action.like("%_prompt")).order_by(AssistantStep.id.desc())
               .limit(40)]
    assert "rewrite_prompt" in actions
    step = (db.session.query(AssistantStep)
            .filter_by(action="plan_answer").order_by(AssistantStep.id.desc()).first())
    assert step.followup_turns == seen["assistant.plan_answer"]["followup_turns"]


def test_both_posts_the_plan_answer_as_an_alternative_to_the_loop_reply(room):
    room_uuid, message_uuid = room
    db.set_member_answer_mode(room_uuid, ASSISTANT_UUID, "both")
    agent = _agent(GOOD)
    agent._decide_next_step = scripted_decisions(_reply("Green."))
    result = agent.handle(uuid4(), _payload(room_uuid, message_uuid))
    loop, alt = _agent_rows(room_uuid)
    assert (loop["kind"], loop["text"]) == ("message", "Green.")
    assert (alt["kind"], alt["text"]) == ("alternative", "It is green.")
    assert alt["meta"]["alternative_of"] == loop["uuid"]
    assert alt["meta"]["preference"] is None
    runs = {r.metadata_.get("answer_mode"): r for r in
            db.session.query(AssistantRun).filter_by(room_uuid=room_uuid).all()}
    assert runs["plan"].metadata_["paired_run"] == str(runs["loop"].uuid)
    assert db.paired_plan_run(runs["loop"].uuid).uuid == runs["plan"].uuid
    # The journal result is the loop's: it is the turn's reply.
    assert result["assistant_run_uuid"] == str(runs["loop"].uuid)
    assert db.get_run_final_reply(runs["plan"])["uuid"] == alt["uuid"]
    # The alternative is not conversation.
    history = [m for m in db.list_room_messages(room_uuid) if m["kind"] == "message"]
    assert "It is green." not in [m["text"] for m in history]


def test_a_plan_run_that_fails_still_completes_the_pair(room):
    room_uuid, message_uuid = room
    db.set_member_answer_mode(room_uuid, ASSISTANT_UUID, "both")
    agent = _agent(None, fail=True)
    agent._decide_next_step = scripted_decisions(_reply("Green."))
    agent.handle(uuid4(), _payload(room_uuid, message_uuid))
    loop, alt = _agent_rows(room_uuid)
    assert alt["kind"] == "alternative"
    assert alt["text"].startswith("The plan mode could not answer: model call failed")
    plan_run = db.session.query(AssistantRun).filter(
        AssistantRun.room_uuid == room_uuid,
        AssistantRun.metadata_["answer_mode"].astext == "plan").one()
    assert plan_run.status == "failed"


@pytest.fixture
def client(app_ctx):
    import webapp.core as webapp_core
    return webapp_core.app.test_client()


def test_a_preference_is_stored_by_arm_and_shown_on_reload(room, client):
    room_uuid, message_uuid = room
    db.set_member_answer_mode(room_uuid, ASSISTANT_UUID, "both")
    agent = _agent(GOOD)
    agent._decide_next_step = scripted_decisions(_reply("Green."))
    agent.handle(uuid4(), _payload(room_uuid, message_uuid))
    loop, alt = _agent_rows(room_uuid)
    r = client.post(f"/chat/api/messages/{alt['uuid']}/preference",
                    json={"choice": "plan", "shown_first": "loop"})
    assert r.status_code == 200
    assert r.get_json()["tally"] == {"loop": 0, "plan": 1, "tie": 0, "both_bad": 0}
    r = client.post(f"/chat/api/messages/{alt['uuid']}/preference",
                    json={"choice": "tie", "shown_first": "loop"})
    assert r.get_json()["tally"]["tie"] == 1 and r.get_json()["tally"]["plan"] == 0
    assert _agent_rows(room_uuid)[1]["meta"]["preference"] == "tie"
    row = db.session.query(db.AnswerPreference).filter_by(choice="plan").one()
    assert row.loop_message_uuid == UUID(loop["uuid"])
    assert row.plan_run_uuid == UUID(alt["meta"]["assistant_run_uuid"])
    # Only an alternative takes a preference.
    bad = client.post(f"/chat/api/messages/{loop['uuid']}/preference",
                      json={"choice": "plan", "shown_first": "loop"})
    assert bad.status_code == 400


def test_the_answer_mode_api(room, client):
    room_uuid, _ = room
    got = client.get(f"/chat/api/rooms/{room_uuid}/answer-mode").get_json()
    assert got["mode"] == "loop" and got["modes"] == ["loop", "plan", "both"]
    put = client.put(f"/chat/api/rooms/{room_uuid}/answer-mode", json={"mode": "both"})
    assert put.get_json()["mode"] == "both"
    assert db.member_answer_mode(room_uuid, ASSISTANT_UUID) == "both"
    assert client.put(f"/chat/api/rooms/{room_uuid}/answer-mode",
                      json={"mode": "fast"}).status_code == 400


def test_a_wake_up_runs_the_loop_whatever_the_mode(room):
    room_uuid, _ = room
    db.set_member_answer_mode(room_uuid, ASSISTANT_UUID, "plan")
    human = db.get_human_user()
    wake = db.post_chat_message(room_uuid, human.uuid, "", kind="wake")
    agent = _agent(None)
    assert agent._turn_answer_mode(room_uuid, wake.uuid) == "loop"


def test_the_memory_reads_are_scoped_to_the_user_and_the_people_chosen(room, monkeypatch):
    import agents.assistant as assistant_module
    from memory.seed_memory import PersonScope

    room_uuid, message_uuid = room
    db.set_member_answer_mode(room_uuid, ASSISTANT_UUID, "plan")
    monkeypatch.setattr(assistant_module, "current_prompt_layout",
                        lambda: assistant_module.EXCHANGE_TURNS)
    agent = _agent({**GOOD, "rewrite_prompt": [{**REWRITE, "about_people": ["human.ada"]}]})
    agent._plan_people = lambda: ((("human.ada", "Ada Quist (b. 1950)."),), "human.cleo")
    dispatch, scopes, seen = agent._dispatch_action, [], {}
    completion = agent._structured_completion

    def recording(**kw):
        seen.setdefault(kw["purpose"], kw)
        return completion(**kw)

    def scoped(ctx, decision):
        scopes.append(ctx.person_scope)
        return dispatch(ctx, decision)

    agent._structured_completion, agent._dispatch_action = recording, scoped
    agent.handle(uuid4(), _payload(room_uuid, message_uuid))
    assert scopes == [PersonScope(user="human.cleo", about=("human.ada",))]
    assert "<people>human.ada: Ada Quist (b. 1950).</people>" in \
        seen["assistant.rewrite_prompt"]["user_prompt"]
    assert "<people>" not in seen["assistant.plan_answer"]["user_prompt"]


def test_the_users_own_person_is_the_profiles_qa_person(room):
    agent = _agent(GOOD)
    agent._plan_profile = {"qa_person": " human.cleo "}
    people, user_person = agent._plan_people()
    assert user_person == "human.cleo" and isinstance(people, tuple)
    agent._plan_profile = None
    assert agent._plan_people()[1] == ""
