"""Tests for webapp/models_views.py.

The form-helper tests are pure (no DB, no HTTP). The /model page tests
need an app + DB and seed real rows; each cleans up after itself.
"""

from unittest.mock import patch

import pytest

from db import ModelConfig, db, init_db, make_app
from webapp.core import app
from webapp.models_views import (
    DASHBOARD_LINKS,
    _build_overrides_dict,
    _new_override_form_data,
)


@pytest.fixture
def seeded_two_providers():
    """Seed one LM Studio row + one Jan row, then yield. Cleans up."""
    a = make_app()
    init_db(a)
    with a.app_context():
        lm = ModelConfig(
            provider="lm_studio",
            model_name="pp3-uitest-lm",
            arguments={"api_base": "http://x/v1", "api_key": "k"},
        )
        ja = ModelConfig(
            provider="jan",
            model_name="pp3-uitest-jan",
            arguments={"api_base": "http://y/v1", "api_key": "jan"},
        )
        db.session.add_all([lm, ja])
        db.session.commit()
        try:
            yield
        finally:
            for r in (lm, ja):
                db.session.delete(r)
            db.session.commit()


def test_models_tree_rows_carry_provider_badges(seeded_two_providers):
    """Both LM Studio and Jan rows render in the tree with the provider
    display name visible (via the badge text)."""
    client = app.test_client()
    resp = client.get("/model")
    body = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "pp3-uitest-lm" in body
    assert "pp3-uitest-jan" in body
    assert "LM Studio" in body
    assert "Jan" in body


def test_the_dashboard_shows_when_no_model_is_selected(seeded_two_providers):
    client = app.test_client()
    body = client.get("/model").get_data(as_text=True)
    assert '<a href="/model" class="pp-dashboard-btn selected">Dashboard</a>' in body
    for _heading, links in DASHBOARD_LINKS:
        for _label, url, _note in links:
            assert f'<a href="{url}" target="_blank"' in body

    cfg = ModelConfig.query.filter_by(model_name="pp3-uitest-lm").one()
    body = client.get(f"/model?new_override={cfg.uuid}").get_data(as_text=True)
    assert '<a href="/model" class="pp-dashboard-btn">Dashboard</a>' in body
    assert "Status pages" not in body


def test_legacy_plural_path_redirects_to_singular():
    # The page moved from /models to /model (singular, like /cron and
    # /kanban); old links redirect and keep their ?id= selection.
    resp = app.test_client().get("/models?id=abc")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/model?id=abc")


def test_reload_returns_per_provider_summary():
    """The reload endpoint always returns ok=True with a per-provider
    summary dict; unreachable providers come back as None."""
    a = make_app()
    init_db(a)
    fake_summary = {
        "lm_studio": {"created": 0, "re_enabled": 0, "disabled": 0,
                      "function_calling_updated": 0},
        "jan": None,
    }
    with a.app_context():
        client = app.test_client()
        with patch("webapp.models_views.sync_models_from_providers",
                   return_value=fake_summary):
            resp = client.post("/model/api/reload")
        payload = resp.get_json()
        assert payload["ok"] is True
        assert payload["summary"]["lm_studio"]["created"] == 0
        assert payload["summary"]["jan"] is None


def _base_form(**overrides):
    form = {
        "display_name": "",
        "temperature": "0.5",
        "reasoning_effort": "none",
        "should_use_structured_outputs": "1",
        "context_window": "4096",
    }
    form.update(overrides)
    return form


def test_form_data_parses_context_window():
    fd = _new_override_form_data(_base_form(context_window="8192"))
    assert fd["context_window"] == 8192


def test_form_data_context_window_defaults_when_missing():
    form = _base_form()
    form.pop("context_window")
    fd = _new_override_form_data(form)
    # Default mirrors OpenAILike's default of 3900.
    assert fd["context_window"] == 3900


def test_form_data_context_window_invalid_falls_back():
    fd = _new_override_form_data(_base_form(context_window="not a number"))
    assert fd["context_window"] == 3900


def test_form_data_context_window_clamped_to_positive():
    fd = _new_override_form_data(_base_form(context_window="0"))
    assert fd["context_window"] == 1


def test_overrides_dict_includes_context_window():
    fd = _new_override_form_data(_base_form(context_window="16384"))
    ov = _build_overrides_dict(fd, "lm_studio")
    assert ov["context_window"] == 16384


def test_rename_goes_through_confirm_modal(seeded_two_providers):
    """Renaming is modal-confirmed (notes/ui-modal-rename.md): the detail pane
    shows the display name as a click-to-rename control whose modal submits
    the rename form, so a typed-but-unconfirmed name can't be silently lost."""
    from db import ModelConfig, db as _db
    client = app.test_client()
    cfg = (
        _db.session.query(ModelConfig)
        .filter(ModelConfig.model_name == "pp3-uitest-lm").one()
    )
    body = client.get(f"/model?id={cfg.uuid}").get_data(as_text=True)
    assert 'class="pp-rename-display"' in body
    assert 'id="pp-rename-modal"' in body
    assert 'id="pp-rename-input"' in body
    assert "function ppOpenRenameModal" in body
    assert "function ppConfirmRenameModal" in body
    # The old always-visible rename field + submit button are gone.
    assert '<button type="submit">Rename</button>' not in body


@pytest.fixture
def deleted_model():
    """One model its provider no longer has. Yields its uuid. Cleans up."""
    a = make_app()
    init_db(a)
    with a.app_context():
        row = ModelConfig(
            provider="jan",
            model_name="pp3-uitest-deleted",
            arguments={"api_base": "http://y/v1", "api_key": "jan"},
            available=False,
        )
        db.session.add(row)
        db.session.commit()
        try:
            yield row.uuid
        finally:
            db.session.delete(row)
            db.session.commit()


def _tree_item(body: str, model_name: str) -> str:
    """The opening <li> tag of the tree row that shows `model_name`."""
    head = body[:body.index(f"<b>{model_name}</b>")]
    return head[head.rindex("<li"):].split(">", 1)[0] + ">"


def test_a_deleted_model_is_left_out_until_the_box_is_ticked(
        seeded_two_providers, deleted_model):
    body = app.test_client().get("/model").get_data(as_text=True)
    assert 'id="pp-show-deleted"' in body
    # The box starts unticked: nothing in the markup ticks it.
    assert 'id="pp-show-deleted" onchange="ppShowDeleted(this.checked)">' in body
    assert _tree_item(body, "pp3-uitest-deleted") == '<li class="pp-deleted">'
    assert _tree_item(body, "pp3-uitest-jan") == "<li>"


def test_the_selected_model_stays_in_the_tree_when_deleted(deleted_model):
    body = app.test_client().get(
        f"/model?new_override={deleted_model}").get_data(as_text=True)
    assert _tree_item(body, "pp3-uitest-deleted") == "<li>"
