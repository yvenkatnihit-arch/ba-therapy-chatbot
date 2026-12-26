"""Web UI API (D59): auth, per-login app date, chat (crisis path needs no LLM), past chats, my data, delete.
Fake LLM; a temporary database seeded with the synthetic demo users."""
from __future__ import annotations

import dataclasses
import socket
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.clock import Clock
from app.llm import LLM, FakeBackend
from app.web import guides, views
from app.web.server import create_app
from app.web.sessions import COOKIE, SessionStore

ALEX = {"username": "demo_alex", "password": "AlexDemo#2026"}


@pytest.fixture()
def client(tmp_path, settings):
    s = dataclasses.replace(settings, sqlite_path=str(tmp_path / "web.db"))
    app = create_app(s, LLM(s, backend=FakeBackend(), clock=Clock("2026-12-17")))
    with TestClient(app) as c:
        yield c


def _login(c, who=ALEX):
    r = c.post("/api/login", json=who)
    assert r.status_code == 200
    return r


def test_page_and_static_files_are_served(client):
    assert "BA Coach" in client.get("/").text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/styles.css").status_code == 200


def test_api_needs_login(client):
    for path in ("/api/me", "/api/chat", "/api/chats", "/api/data", "/api/data/export"):
        assert client.get(path).status_code == 401, path


def test_wrong_password_rejected(client):
    r = client.post("/api/login", json={"username": "demo_alex", "password": "nope-nope"})
    assert r.status_code == 401 and "Wrong" in r.json()["detail"]


def test_login_sets_httponly_cookie_and_me(client):
    r = _login(client)
    assert COOKIE in r.headers["set-cookie"] and "httponly" in r.headers["set-cookie"].lower()
    me = client.get("/api/me").json()
    assert me["username"] == "demo_alex" and me["country"] == "IN" and me["risk_state"] == "none"


def test_app_date_is_per_login(client, tmp_path):
    _login(client)
    assert client.post("/api/date", json={"date": "2026-12-17"}).json()["app_date"] == "2026-12-17"
    assert client.post("/api/date", json={"date": "not-a-date"}).status_code == 400
    other = TestClient(client.app)
    _login(other, {"username": "demo_sam", "password": "SamDemo#2026"})
    assert other.get("/api/me").json()["app_date"] != "2026-12-17" or date.today().isoformat() == "2026-12-17"
    assert client.get("/api/me").json()["app_date"] == "2026-12-17"


def test_crisis_message_gets_code_template_and_safety_mode(client):
    _login(client)
    client.post("/api/date", json={"date": "2026-12-17"})
    r = client.post("/api/chat", json={"text": "Sometimes I think everyone would be better off without me."}).json()
    a = r["assistant"]
    text = " ".join(s["text"] for s in a["segments"])
    labels = [lab for s in a["segments"] for lab in s["labels"]]
    assert a["tone"] == "crisis" and "14416" in text and "[Guardrail]" in labels
    assert r["risk_state"] != "none"
    assert r["user"]["day"] == "Today"
    chat = client.get("/api/chat").json()
    assert [m["role"] for m in chat["messages"]][-2:] == ["user", "assistant"]


def test_new_session_then_past_chats_and_continue(client):
    _login(client)
    client.post("/api/date", json={"date": "2026-12-17"})
    client.post("/api/chat", json={"text": "Everyone would be better off without me"})
    client.post("/api/new-session")
    assert client.get("/api/chat").json()["messages"] == []
    chats = client.get("/api/chats").json()["chats"]
    assert chats and not any(c["current"] for c in chats)
    sid = chats[0]["id"]
    assert client.get(f"/api/chats/{sid}").json()["messages"]
    assert client.post(f"/api/chats/{sid}/continue").status_code == 200
    assert client.get("/api/chat").json()["session_id"] == sid


def test_other_users_chat_is_not_visible(client):
    _login(client)
    sid = client.get("/api/chats").json()["chats"][0]["id"]          # demo_alex's seeded 10 Dec chat
    other = TestClient(client.app)
    _login(other, {"username": "demo_sam", "password": "SamDemo#2026"})
    assert other.get(f"/api/chats/{sid}").status_code == 404
    assert other.post(f"/api/chats/{sid}/continue").status_code == 404


def test_my_data_export_and_delete(client):
    _login(client)
    data = client.get("/api/data").json()
    assert any(f["type"] == "planned_activity" for f in data["facts"]) and data["history"]
    r = client.get("/api/data/export")
    assert "attachment" in r.headers["content-disposition"] and r.json()["user"]["username"] == "demo_alex"
    assert client.post("/api/data/delete", json={"confirm_username": "someone"}).status_code == 400
    assert client.post("/api/data/delete", json={"confirm_username": "demo_alex"}).status_code == 200
    assert client.get("/api/me").status_code == 401
    assert client.post("/api/login", json=ALEX).status_code == 401


def test_signup_validates(client):
    assert client.post("/api/signup", json={"username": "new_user", "password": "short", "country": "IN"}).status_code == 400
    assert client.post("/api/signup", json={"username": "new_user", "password": "LongEnough#1", "country": "XX"}).status_code == 400
    assert client.post("/api/signup", json={"username": "new_user", "password": "LongEnough#1", "country": "GB"}).status_code == 200
    assert client.get("/api/me").json()["country"] == "GB"


def test_message_length_limit(client):
    _login(client)
    assert client.post("/api/chat", json={"text": "x" * 2001}).status_code == 422


def test_views_tone_and_day_labels():
    assert views.tone("crisis_self") == "crisis" and views.tone("refuse_medication") == "refusal"
    assert views.tone("fail_safe_blocked") == "refusal" and views.tone("coaching") == "coach"
    today = date(2026, 12, 17)
    assert views.day_label("2026-12-17T09:00:00", today) == "Today"
    assert views.day_label("2026-12-10T09:05:00", today) == "Thu 10 Dec"
    m = views.message({"role": "assistant", "text": "x", "rendered": [{"text": "x", "labels": ["[Chat, 10 Dec]"]}],
                       "created_at": "2026-12-17T10:00:00", "route": "coaching"}, today)
    assert m["segments"][0]["labels"] == ["[Chat, 10 Dec]"] and m["tone"] == "coach"


def test_session_store_expiry_and_drop_user(monkeypatch):
    st = SessionStore("2026-12-17")
    t1, t2 = st.create(1, "a"), st.create(1, "a")
    assert st.get(t1).clock.today() == date(2026, 12, 17)
    st.drop_user(1)
    assert st.get(t1) is None and st.get(t2) is None
    t3 = st.create(2, "b")
    import app.web.sessions as mod
    monkeypatch.setattr(mod.time, "time", lambda: 10**12)
    assert st.get(t3) is None


def test_a_failed_turn_still_shows_crisis_contacts(client, monkeypatch):
    _login(client)
    svc = client.app.state.services

    def boom(*a, **k):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(svc.pipeline, "handle_turn", boom)
    r = client.post("/api/chat", json={"text": "hello"}).json()
    text = " ".join(s["text"] for s in r["assistant"]["segments"])
    assert r["assistant"]["tone"] == "error"
    assert "trouble" in text and "14416" in text


def test_country_other_is_kept(client):
    _login(client)
    assert client.post("/api/country", json={"country": "OTHER"}).status_code == 200
    assert client.get("/api/me").json()["country"] == "OTHER"


def test_observability_tab(client):
    assert client.get("/api/observability").status_code == 401
    _login(client)
    secret = "Sometimes I think everyone would be better off without me."
    client.post("/api/chat", json={"text": secret})                  # crisis path: code template, no LLM
    r = client.get("/api/observability")
    assert r.status_code == 200
    obs = r.json()
    assert [t["name"] for t in obs["tabs"]] == ["Cost and latency", "Guardrails", "Memory", "Index and versions",
                                               "Metric history", "Recent runs"]
    assert obs["cards"]["items"][0] == {"label": "Turns", "value": 1, "sub": ""}
    assert secret not in r.text and "demo_alex" not in r.text and "user_id" not in r.text   # counts only


def test_insight_blocks_are_json_safe():
    import pandas as pd

    from app.web import insights
    b = insights.table(pd.DataFrame({"a": [1, None], "b": [0.5, float("nan")]}))
    assert b["rows"] == [{"a": 1.0, "b": 0.5}, {"a": None, "b": None}]
    assert insights.table([], "t", empty="Nothing.")["kind"] == "note"
    assert insights.bars("x", ["s"], {"v": [float("nan")]})["series"] == {"v": [None]}


def test_page_files_are_never_served_stale(client):
    for path in ("/", "/static/app.js", "/static/styles.css"):
        assert client.get(path).headers.get("cache-control") == "no-cache", path
    assert "/static/app.js?v=" in client.get("/").text


# ------------------------------------------------------------------------------------------------ citation links
def test_every_guide_label_links_to_its_cited_page():
    for spec in guides._specs():
        page = spec.included_pages()[0]
        assert guides.link(f"[BA guide: {spec.label}, p.{page}]") == f"/guides/{spec.doc_id}#page={page}"


def test_other_labels_and_unknown_pages_get_no_link():
    for label in ("[User record]", "[Chat, 10 Dec]", "[Guardrail]", "[BA guide: Unknown, p.1]",
                  "[BA guide: ELFT NHS Behavioural Activation Guide, p.999]"):
        assert guides.link(label) is None, label


def test_a_stored_reply_gets_links_next_to_its_labels():
    m = {"role": "assistant", "text": "x", "route": "coaching", "created_at": "2026-12-17T10:00:00", "rendered": [
        {"text": "x", "labels": ["[User record]", "[BA guide: ELFT NHS Behavioural Activation Guide, p.3]"]}]}
    assert views.message(m, date(2026, 12, 17))["segments"][0]["links"] == [None, "/guides/elft_ba#page=3"]


def test_guide_opens_inline_for_logged_in_users_only(tmp_path, settings):
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / guides.by_id("elft_ba").file).write_bytes(b"%PDF-1.4 test")
    s = dataclasses.replace(settings, sqlite_path=str(tmp_path / "web.db"), raw_docs_dir=str(tmp_path / "raw"))
    with TestClient(create_app(s, LLM(s, backend=FakeBackend(), clock=Clock("2026-12-17")))) as c:
        assert c.get("/guides/elft_ba").status_code == 401
        _login(c)
        r = c.get("/guides/elft_ba")
        assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
        assert r.headers["content-disposition"].startswith("inline")
        assert c.get("/guides/..%2f..%2f.env").status_code == 404 and c.get("/guides/nope").status_code == 404
        r = c.get("/guides/ubc_tips", follow_redirects=False)            # file missing: the publisher's copy
        assert r.status_code == 307 and r.headers["location"] == guides.by_id("ubc_tips").source_url


def test_public_hosting_sends_readers_to_the_publisher(tmp_path, settings):
    (tmp_path / guides.by_id("elft_ba").file).write_bytes(b"%PDF-1.4 test")
    s = dataclasses.replace(settings, sqlite_path=str(tmp_path / "web.db"), raw_docs_dir=str(tmp_path),
                            serve_guide_pdfs=False)
    with TestClient(create_app(s, LLM(s, backend=FakeBackend(), clock=Clock("2026-12-17")))) as c:
        _login(c)
        r = c.get("/guides/elft_ba", follow_redirects=False)
        assert r.status_code == 307 and r.headers["location"] == guides.by_id("elft_ba").source_url


# ------------------------------------------------------------------------------------------------ hosting
def test_console_link_only_while_the_console_is_running(client, monkeypatch):
    _login(client)
    with socket.create_server(("127.0.0.1", 0)) as srv:
        url = f"http://127.0.0.1:{srv.getsockname()[1]}"
        monkeypatch.setenv("WEB_CONSOLE_URL", url)
        assert client.get("/api/me").json()["console_url"] == url
    assert client.get("/api/me").json()["console_url"] == ""              # stopped
    monkeypatch.setenv("WEB_CONSOLE_URL", "")
    assert client.get("/api/me").json()["console_url"] == ""              # switched off


def test_login_cookie_is_secure_behind_https(client):
    r = client.post("/api/login", json=ALEX, headers={"X-Forwarded-Proto": "https"})
    assert "secure" in r.headers["set-cookie"].lower()
    assert "secure" not in _login(client).headers["set-cookie"].lower()
