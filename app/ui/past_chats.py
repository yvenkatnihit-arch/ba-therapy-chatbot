"""Past chats (D50): a list in the sidebar and a viewer that shows the stored rendered segments as they were
(nothing is regenerated). "Continue this chat" (D53) makes the chat the current one again
(`sessions.reopen_session`); the next message goes to it with the normal memory and guardrails."""
from __future__ import annotations

from datetime import date, datetime

import streamlit as st

from app.memory import sessions as sess
from app.ui.render_segments import segments_markdown

KEY = "view_chat"
CONTINUED = "chat_continued"


def _when(item: sess.ChatListItem, today: date) -> str:
    d = item.started_at.date()
    day = "Today" if d == today else f"{d.day} {d.strftime('%b')}" + ("" if d.year == today.year else f" {d.year}")
    return f"{day}, {item.started_at.strftime('%H:%M')}"


def sidebar(conn, user_id: int, today: date, current_session_id: int | None = None) -> None:
    """The list. Clicking a chat opens it read-only in the main area."""
    items = sess.list_chats(conn, user_id, current_session_id=current_session_id)
    with st.expander(f"Past chats ({len(items)})", expanded=False):
        if not items:
            st.caption("No chats yet.")
        for it in items:
            label = f"{_when(it, today)} · {it.title}" + (" (current)" if it.is_open else "")
            if st.button(label, key=f"pc_{it.session_id}", help=f"{it.n_messages} messages",
                         use_container_width=True):
                st.session_state[KEY] = it.session_id
                st.rerun()


def viewing() -> int | None:
    return st.session_state.get(KEY)


def day_caption(created_at: str, prev_created_at: str | None, today: date) -> str | None:
    """A small "10 Dec" divider where the day changes inside a chat (a continued chat spans days)."""
    d = datetime.fromisoformat(created_at).date()
    if prev_created_at is not None and datetime.fromisoformat(prev_created_at).date() == d:
        return None
    return "Today" if d == today else f"{d.day} {d.strftime('%b')}" + ("" if d.year == today.year else f" {d.year}")


def show(conn, user_id: int, today: date, current_session_id: int | None = None, clock=None) -> None:
    """View of one chat as it was shown; no input box. "Continue this chat" makes it current (D53)."""
    sid = viewing()
    msgs = sess.chat_messages(conn, user_id, sid) if sid is not None else []
    item = next((i for i in sess.list_chats(conn, user_id) if i.session_id == sid), None)
    if item is None or not msgs:                     # not this user's chat, or gone (e.g. after delete-my-data)
        st.session_state.pop(KEY, None)
        st.rerun()
    current = sid == current_session_id
    st.info(f"Past chat from **{_when(item, today)}** ({item.n_messages} messages), shown as it was."
            + ("" if current else " Continue it to add new messages here, or go back to your current chat."))
    cols = st.columns(2)
    if not current and clock is not None and cols[0].button("Continue this chat", key="pc_continue", type="primary"):
        if sess.reopen_session(conn, user_id, sid, clock):
            st.session_state.pop(KEY, None)
            st.session_state.pop("force_new", None)   # a pending "New session" would close it again
            st.session_state[CONTINUED] = True       # the chat area reloads this chat from the database
        st.rerun()
    if cols[1].button("Back to current chat", key="pc_back"):
        st.session_state.pop(KEY, None)
        st.rerun()
    prev = None
    for m in msgs:
        cap = day_caption(m["created_at"], prev, today)
        if cap:
            st.caption(cap)
        prev = m["created_at"]
        with st.chat_message(m["role"]):
            st.markdown(segments_markdown(m["rendered"]) if m["role"] == "assistant" and m["rendered"] else m["text"])
