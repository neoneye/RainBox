"""memory_query returns the user's own facts and those of the people the
request is about; another person's facts leave before anything is scored
(seed_memory.PersonScope, _filter_recalled_candidates)."""

from dataclasses import replace

import db
from agents.assistant import _action_query_memory
from agents.test_assistant_actions import (  # noqa: F401 — fixtures
    _ctx,
    _seed_entries,
    _stub_seed_kb,
    _use_reranker,
    app_ctx,
)
from memory import seed_memory as qkb
from memory.seed_memory import Match, PersonScope


def _entry(path, answer, **more):
    return {"kind": "static", "path": path, "_source": "upstream",
            "answer": answer, **more}


ENTRIES = {
    "ada-card": _entry("human.ada.identity", "Ada Quist (b. 1950). Mother of Cleo."),
    "ada-films": _entry("human.ada.films", "Ada likes westerns."),
    "ben-card": _entry("human.ben.identity", "Ben Quist (b. 1948). Father of Cleo.",
                       shield="family.ben"),
    "ben-films": _entry("human.ben.films", "Ben likes musicals."),
    "cleo-films": _entry("human.cleo.films", "Cleo likes heist films."),
    "house-films": _entry("human.household.films", "The household owns a projector."),
    "cinema": _entry("town.cinema", "The cinema opens at noon."),
}


def _world(monkeypatch, scores):
    """Every entry is a candidate of every search, scored by a fake reranker
    from `scores`; returns the documents it was asked to score."""
    import agents.recall_filter as rf
    import agents.recall_reranker as rr

    _stub_seed_kb(monkeypatch, qkb)
    _use_reranker(monkeypatch)
    _seed_entries(monkeypatch, qkb, ENTRIES)
    monkeypatch.setattr(qkb, "_entries_by_id", ENTRIES)
    monkeypatch.setattr(rf, "get_entry", qkb.get_entry)
    monkeypatch.setattr(qkb, "_hybrid_seed_ranked", lambda q, vs, **_: [
        Match(qa_id=qa_id, method="semantic", score=0.8, matched_question=q)
        for qa_id in ENTRIES if not qa_id.endswith("-card")])
    monkeypatch.setattr(db, "get_agent_model_binding", lambda agent_uuid: None)
    scored = []

    def fake_rerank(query, documents, *, model, **_):
        scored.append([d["id"] for d in documents])
        return rr.RerankResult(
            scores={d["id"]: scores.get(d["id"], 0.0) for d in documents},
            service_ms=1, max_length=512, tokens={})

    monkeypatch.setattr(rr, "rerank", fake_rerank)
    return scored


SCORES = {"ada-films": 0.9, "ben-films": 0.9, "cleo-films": 0.8,
          "house-films": 0.7, "cinema": 0.6}


def _search(scope):
    return _action_query_memory(replace(_ctx(), person_scope=scope),
                                {"query": "liked films"})


def test_an_identity_card_makes_a_subtree_a_person(monkeypatch):
    monkeypatch.setattr(qkb, "_load_kb", lambda: None)
    monkeypatch.setattr(qkb, "_entries_by_id", ENTRIES)
    assert qkb.people(set()) == [("human.ada", "Ada Quist (b. 1950). Mother of Cleo.")]
    assert [p for p, _ in qkb.people({"family.ben"})] == ["human.ada", "human.ben"]
    scope = PersonScope(user="human.cleo")
    assert scope.owner("human.ada.films") == "human.ada"
    # A locked card still makes its subtree that person's.
    assert scope.owner("human.ben.films") == "human.ben"
    assert scope.owner("human.household.films") == ""
    assert scope.owner("town.cinema") == ""
    assert not PersonScope() and scope and PersonScope(about=("human.ada",))


def test_without_a_scope_every_candidate_is_scored(app_ctx, monkeypatch):
    scored = _world(monkeypatch, SCORES)
    obs = _search(None)
    assert len(scored[0]) == 5
    assert "Ada likes westerns." in obs.text and "Ben likes musicals." in obs.text
    assert "scope" not in obs.data["recall_filter"]


def test_the_user_alone_keeps_their_own_and_nobody_s_facts(app_ctx, monkeypatch):
    scored = _world(monkeypatch, SCORES)
    obs = _search(PersonScope(user="human.cleo"))
    assert scored[0] == ["cleo-films", "house-films", "cinema"]
    assert "Ada likes westerns." not in obs.text
    assert "Ben likes musicals." not in obs.text
    assert "Cleo likes heist films." in obs.text
    scope = obs.data["recall_filter"]["scope"]
    assert scope["user"] == "human.cleo" and scope["about"] == []
    assert [d["path"] for d in scope["dropped"]] == ["human.ada.films", "human.ben.films"]
    assert all(c["qa_id"] not in ("ada-films", "ben-films")
               for c in obs.data["recall_filter"]["candidates"])


def test_the_people_the_request_is_about_are_kept_and_lead(app_ctx, monkeypatch):
    scored = _world(monkeypatch, {**SCORES, "cleo-films": 0.95, "ada-films": 0.9})
    obs = _search(PersonScope(user="human.cleo", about=("human.ada",)))
    assert scored[0] == ["ada-films", "cleo-films", "house-films", "cinema"]
    assert "Ben likes musicals." not in obs.text
    assert obs.text.index("Ada likes westerns.") < obs.text.index("Cleo likes heist films.")
    dropped = obs.data["recall_filter"]["scope"]["dropped"]
    assert [d["qa_id"] for d in dropped] == ["ben-films"]
