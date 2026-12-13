"""The AP Assistant as a floating chat: a round button at the bottom right of every page and, when open, a compact
window above it. Whether it is open and what was said are kept in ``st.session_state``, so both survive reruns
and page changes, and a new browser session starts closed and empty. Opening it never changes the page.

The assistant only reads: it answers from this session's ledger (a read-only connection) and the policy
documents, and refuses any request to approve, post, pay or change anything (``apfi.assistant.safety``).
"""

from __future__ import annotations

import html

import streamlit as st

from app import state

GREETING = "Hi! I can help you understand your invoices, financial discrepancies and accounting records."
OPEN, HISTORY = "chat_open", "chat"


def _toggle() -> None:
    st.session_state[OPEN] = not st.session_state.get(OPEN, False)


def _close() -> None:
    st.session_state[OPEN] = False


def _bubble(text: str, *, me: bool) -> str:
    body = html.escape(text).replace("\n", "<br>")
    body = body.replace("**", "")          # the offline answers use bold markers; shown as plain text here
    return f'<div class="ap-msg {"me" if me else "bot"}">{body}</div>'


def ask(question: str) -> None:
    """One question to the assistant, answered from this session's records (live AI only when allowed)."""
    question = question.strip()
    if not question:
        return
    context = {"page": "chat"}
    if st.session_state.get("detail_doc"):
        context["doc_id"] = st.session_state["detail_doc"]
    live, why = state.live_check("assistant_questions")
    with state.session().reader() as conn:
        answer = state.assistant().ask(question, conn, context=context, live=live)
    if live:
        state.usage().record("assistant_questions")
    state.log_ai("assistant", answer)
    history = st.session_state.setdefault(HISTORY, [])
    history.append({"q": question, "a": answer.text, "mode": answer.mode})
    del history[:-20]


def _send() -> None:
    ask(st.session_state.get("chat_text", ""))


def render() -> None:
    """Draw the button, and the window when it is open. Called once per run, before the page."""
    is_open = st.session_state.get(OPEN, False)
    st.button("", key="chat_fab", icon=":material/close:" if is_open else ":material/chat:", on_click=_toggle,
              help="Close the AP Assistant" if is_open else "Open the AP Assistant")
    if not is_open:
        return
    limit = state.environment().loaded.settings.assistant.question_char_limit
    with st.container(key="chat_panel"):
        head = st.columns([5, 1], vertical_alignment="center")
        head[0].html('<div class="ap-chat-head">AP Assistant</div>')
        head[1].button("", key="chat_close", icon=":material/remove:", on_click=_close, type="tertiary",
                       help="Minimize")
        parts = [_bubble(GREETING, me=False)]
        for turn in st.session_state.get(HISTORY, []):
            parts += [_bubble(turn["q"], me=True), _bubble(turn["a"], me=False)]
        # Newest first inside a column-reverse box: it shows the latest message at the bottom, scrolled into view.
        st.html('<div class="ap-log">' + "".join(reversed(parts)) + "</div>")
        with st.form("chat_form", clear_on_submit=True, border=False):
            row = st.columns([4, 1.3], vertical_alignment="bottom")
            row[0].text_input("Message", key="chat_text", max_chars=limit, label_visibility="collapsed",
                              placeholder="Ask about your invoices…")
            row[1].form_submit_button("Send", type="primary", on_click=_send, width="stretch")
        rt = state.ai_runtime()
        st.caption("Read-only. " + ("Live AI answers." if rt.live else
                                    "Live AI is off: answers come from your records without AI."))
