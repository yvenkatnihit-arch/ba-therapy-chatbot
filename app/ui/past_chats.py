"""Past chats (D50): a read-only list in the sidebar and a viewer. Display only: memory, facts and guardrails are
untouched, and nothing is regenerated (the stored rendered segments are shown as they were)."""
from __future__ import annotations

from datetime import date

import streamlit as st

from app.memory import sessions as sess
from app.ui.render_segments import segments_markdown

KEY = "view_chat"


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


def show(conn, user_id: int, today: date) -> None:
    """Read-only view of one chat; no input box, a button back to the current chat."""
    sid = viewing()
    msgs = sess.chat_messages(conn, user_id, sid) if sid is not None else []
    item = next((i for i in sess.list_chats(conn, user_id) if i.session_id == sid), None)
    if item is None or not msgs:                     # not this user's chat, or gone (e.g. after delete-my-data)
        st.session_state.pop(KEY, None)
        st.rerun()
    st.info(f"Past chat from **{_when(item, today)}** ({item.n_messages} messages), shown as it was. "
            "It is read-only: new messages go to your current chat.")
    if st.button("Back to current chat", key="pc_back"):
        st.session_state.pop(KEY, None)
        st.rerun()
    for m in msgs:
        with st.chat_message(m["role"]):
            st.markdown(segments_markdown(m["rendered"]) if m["role"] == "assistant" and m["rendered"] else m["text"])
