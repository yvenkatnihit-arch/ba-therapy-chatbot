"""Streamlit smoke tests with AppTest (no browser). Fake LLM; crisis path needs no LLM at all."""
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from app.config import ROOT
from app.ui.render_segments import badge, segments_markdown


@pytest.fixture()
def app_test(tmp_path, monkeypatch):
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "ui.db"))
    monkeypatch.setenv("LLM_FAKE", "1")
    monkeypatch.setenv("GOOGLE_API_KEY", "")
    st.cache_resource.clear()
    at = AppTest.from_file(str(ROOT / "app" / "ui" / "streamlit_app.py"), default_timeout=30)
    at.run()
    return at


def test_login_screen_has_banner_and_no_chat(app_test):
    assert not app_test.exception
    assert any("not a therapist" in w.value for w in app_test.warning)
    assert len(app_test.chat_input) == 0


def test_demo_login_then_crisis_message_gives_template(app_test):
    at = app_test
    at.sidebar.text_input(key="li_u").set_value("demo_alex")
    at.sidebar.text_input(key="li_p").set_value("AlexDemo#2026")
    at.sidebar.button[0].click().run()
    assert not at.exception and len(at.chat_input) == 1
    at.chat_input[0].set_value("Everyone would be better off without me").run()
    assert not at.exception
    texts = " ".join(m.markdown[0].value for m in at.chat_message if m.markdown)
    assert "14416" in texts and "Guardrail" in texts


def test_wrong_password_rejected(app_test):
    at = app_test
    at.sidebar.text_input(key="li_u").set_value("demo_alex")
    at.sidebar.text_input(key="li_p").set_value("nope")
    at.sidebar.button[0].click().run()
    assert any("Wrong username" in e.value for e in at.sidebar.error)


def test_badges_and_markdown():
    assert badge("[BA guide: Leeds, p.12]") == ":blue-badge[BA guide: Leeds, p.12]"
    assert badge("[Chat, 10 Dec]").startswith(":orange-badge")
    md = segments_markdown([{"text": "Hi.", "labels": []}, {"text": "Do X.", "labels": ["[User record]"]}])
    assert "Hi." in md and ":green-badge[User record]" in md
