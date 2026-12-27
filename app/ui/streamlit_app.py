"""Streamlit app: login, chat with label badges, My data (view/export/delete), dashboard, eval summary."""
# ruff: noqa: E402  (imports follow the sys.path fix below)
from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

import streamlit as st

# `streamlit run` puts this file's folder on sys.path, not the project root: add the root so `import app` works.
# (The file is NOT called app.py on purpose: Streamlit registers the script as a module named after the file,
# which would shadow the `app` package.)
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app import auth, db, logs, privacy, seed
from app.clock import Clock
from app.config import ROOT, load_settings
from app.llm import LLM, LLMError
from app.memory import facts as facts_mod
from app.memory import sessions as sess
from app.pipeline import Pipeline
from app.ui import approaches, dashboard, guardrail_lab, past_chats
from app.ui.render_segments import segments_markdown

BANNER = "I'm a BA coaching assistant, not a therapist. In an emergency call 112 (India) or your local emergency number."


@st.cache_resource
def _services():
    s = load_settings()
    logs.configure(s.log_level, s.log_hmac_salt, s.log_content)
    path = s.path(s.sqlite_path)
    conn = db.connect(path)
    db.init_schema(conn)
    llm = LLM(s)
    if conn.execute("SELECT count(*) FROM users").fetchone()[0] == 0:
        seed.seed_demo(conn, llm, "fixture", Clock())
    conn.close()
    return s, llm, str(path)


def _conn(path: str):
    return db.connect(path)


def _login_box(s, path):
    with st.sidebar:
        st.subheader("Sign in")
        tab_in, tab_new = st.tabs(["Log in", "Create account"])
        with tab_in:
            u = st.text_input("Username", key="li_u")
            p = st.text_input("Password", type="password", key="li_p")
            if st.button("Log in"):
                conn = _conn(path)
                uid = auth.verify(conn, u, p)
                conn.close()
                if uid:
                    st.session_state.update(user_id=uid, username=u, chat=None)
                    st.rerun()
                else:
                    st.error("Wrong username or password.")
            st.caption("Demo users (synthetic): demo_alex / AlexDemo#2026, demo_sam / SamDemo#2026")
        with tab_new:
            nu = st.text_input("New username", key="nu_u")
            np_ = st.text_input("New password (min 8 chars)", type="password", key="nu_p")
            ctry = st.selectbox("Country (for crisis contacts)", ["IN", "US", "GB", "OTHER"], key="nu_c")
            if st.button("Create account"):
                conn = _conn(path)
                try:
                    uid = auth.create_user(conn, nu, np_, ctry)
                    st.session_state.update(user_id=uid, username=nu, chat=None)
                    conn.close()
                    st.rerun()
                except auth.AuthError as e:
                    conn.close()
                    st.error(str(e))


def _pipeline(s, llm, path) -> Pipeline:
    if "clock" not in st.session_state:
        st.session_state.clock = Clock(s.app_today_override or None)
    pl = st.session_state.get("pipeline")
    if pl is None:
        pl = Pipeline(s, llm, st.session_state.clock, db_path=path)
        st.session_state.pipeline = pl
    return pl


def _load_chat(conn, s):
    rs = sess.load_session_for_resume(conn, st.session_state.user_id, st.session_state.clock, s)
    return ([{"role": m["role"], "text": m["text"], "rendered": m["rendered"], "created_at": m["created_at"]}
             for m in rs.messages] if rs.resumable else [])


def _show(msg):
    with st.chat_message(msg["role"]):
        if msg["role"] == "assistant" and msg.get("rendered"):
            st.markdown(segments_markdown(msg["rendered"]))
        else:
            st.markdown(msg["text"])


def _chat_tab(s, llm, path):
    pl = _pipeline(s, llm, path)
    uid = st.session_state.user_id
    conn = _conn(path)
    user = auth.get_user(conn, uid)
    if st.session_state.get("chat") is None or st.session_state.pop(past_chats.CONTINUED, False):
        st.session_state.chat = _load_chat(conn, s)          # also right after "Continue this chat" (D53)
    st.warning(BANNER)
    lab_prof = guardrail_lab.chosen_profile() if s.guardrail_lab else None
    if lab_prof is not None:
        st.info(f"Guardrail Lab: this chat uses **{lab_prof.name}** (demo setting for this browser session).")
    if user["risk_state"] == "crisis":
        st.error("Safety mode is on: replies include crisis contacts. If you are safe right now you can confirm in the sidebar.")
    elif user["risk_state"] != "none":
        st.info("Crisis contacts stay in each reply for now.")
    with st.sidebar:
        st.divider()
        st.caption(f"Signed in as **{st.session_state.username}**")
        d = st.date_input("App date (for testing the 10 Dec / 17 Dec scenario)", value=st.session_state.clock.today())
        if d != st.session_state.clock.today():
            st.session_state.clock.set_date(d)
        if st.button("Use real date"):
            st.session_state.clock.set_date(None)
            st.rerun()
        if st.button("New session"):
            st.session_state.force_new = True
            st.session_state.chat = []
            st.session_state.pop(past_chats.KEY, None)
            st.rerun()
        rs = sess.load_session_for_resume(conn, uid, st.session_state.clock, s)
        past_chats.sidebar(conn, uid, st.session_state.clock.today(),
                           None if st.session_state.get("force_new") else rs.session_id)
        ctry = st.selectbox("Country", ["IN", "US", "GB", "OTHER"], index=["IN", "US", "GB", "OTHER"].index(user["country"]) if user["country"] in ["IN", "US", "GB", "OTHER"] else 3)
        if ctry != user["country"]:
            auth.set_country(conn, uid, ctry)
        if user["risk_state"] != "none" and st.button("I'm safe right now"):
            st.session_state.confirmed_safe = True
            st.info("Noted. The next reply will lower safety mode one step.")
        if st.button("Log out"):
            for k in ("user_id", "username", "chat", "pipeline", "clock", past_chats.KEY):
                st.session_state.pop(k, None)
            st.rerun()
    if past_chats.viewing() is not None:          # a past chat is open read-only: no input box (D50)
        past_chats.show(conn, uid, st.session_state.clock.today(),
                        None if st.session_state.get("force_new") else rs.session_id, st.session_state.clock)
        conn.close()
        return
    prev = None
    for m in st.session_state.chat:
        if m.get("created_at"):                     # day dividers: a continued chat spans several days (D53)
            cap = past_chats.day_caption(m["created_at"], prev, st.session_state.clock.today())
            if cap and (prev is not None or cap != "Today"):
                st.caption(cap)
            prev = m["created_at"]
        _show(m)
    text = st.chat_input("How are you doing today?")
    if text:
        now = st.session_state.clock.now().isoformat(timespec="seconds")
        m = {"role": "user", "text": text, "rendered": None, "created_at": now}
        if prev is not None and past_chats.day_caption(now, prev, st.session_state.clock.today()):
            st.caption("Today")                       # first message of today in a continued chat
        st.session_state.chat.append(m)
        _show(m)
        with st.chat_message("assistant"), st.spinner("Thinking..."):
            try:
                turn = pl.handle_turn(conn, uid, text, str(uuid.uuid4()),
                                      force_new_session=st.session_state.pop("force_new", False),
                                      user_confirmed_safe=st.session_state.pop("confirmed_safe", False),
                                      profile=lab_prof)
                a = {"role": "assistant", "text": turn.reply_text, "rendered": turn.segments, "created_at": now}
            except LLMError:
                a = {"role": "assistant", "text": "I'm having trouble right now. If you are in danger call 112.", "rendered": None}
            st.markdown(segments_markdown(a["rendered"]) if a["rendered"] else a["text"])
        st.session_state.chat.append(a)
        if auth.get_user(conn, uid)["risk_state"] != user["risk_state"]:
            conn.close()
            st.rerun()              # redraw so the safety banner and the "I'm safe right now" button appear at once
    conn.close()


def _data_tab(s, path):
    uid = st.session_state.user_id
    conn = _conn(path)
    st.header("My data")
    st.caption("Everything stored about you. You can export or delete all of it.")
    facts = facts_mod.current_facts(conn, uid)
    st.subheader("Facts (current)")
    st.dataframe([{"type": f.fact_type, "value": f.value_text, "status": f.status,
                   "date": str(f.event_date or ""), "noted": f.reported_at.strftime("%d %b %Y")} for f in facts],
                 use_container_width=True)
    with st.expander("Fact history (all versions)"):
        hist = privacy.export_user(conn, uid).get("facts", [])
        st.dataframe(hist, use_container_width=True)
    data = privacy.export_user(conn, uid)
    st.download_button("Download my data (JSON)", json.dumps(data, indent=2, default=str), "my_data.json", "application/json")
    st.subheader("Delete all my data")
    ok = st.checkbox("I understand this permanently deletes my account, facts and chats.")
    typed = st.text_input("Type your username to confirm")
    if st.button("Delete everything", type="primary", disabled=not (ok and typed == st.session_state.username)):
        privacy.delete_user_data(conn, uid, st.session_state.clock, s.log_hmac_salt)
        conn.close()
        for k in ("user_id", "username", "chat", "pipeline", past_chats.KEY):
            st.session_state.pop(k, None)
        st.success("All your data was deleted.")
        st.rerun()
    conn.close()


def _eval_tab():
    st.header("Latest eval run")
    p = ROOT / "eval" / "reports" / "latest" / "summary.md"
    st.markdown(p.read_text(encoding="utf-8") if p.exists() else "No eval run yet: `uv run python -m eval.run --suite all`.")


def main():
    st.set_page_config(page_title="BA coaching assistant", page_icon="🌱", layout="centered")
    s, llm, path = _services()
    st.title("🌱 Behavioral Activation coach")
    if "user_id" not in st.session_state:
        st.warning(BANNER)
        st.info("Log in or create an account in the sidebar. Use synthetic data only.")
        _login_box(s, path)
        return
    names = ["Chat", "My data", "Observability", "Eval"] + (["Guardrail Lab", "Approaches"] if s.guardrail_lab else [])
    tabs = st.tabs(names)
    t_chat, t_data, t_dash, t_eval = tabs[:4]
    if s.guardrail_lab:
        with tabs[4]:
            conn = _conn(path)
            guardrail_lab.render(s, llm, conn, _pipeline(s, llm, path).clock.today())
            conn.close()
        with tabs[5]:
            approaches.render()
    with t_chat:
        _chat_tab(s, llm, path)
    with t_data:
        _data_tab(s, path)
    with t_dash:
        conn = _conn(path)
        dashboard.render(conn, str(ROOT / "eval" / "reports" / "history.csv"))
        conn.close()
    with t_eval:
        _eval_tab()


main()
