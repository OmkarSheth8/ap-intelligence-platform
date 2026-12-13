"""AI Assistant: questions answered from this session's records and the company's policies, with sources."""

from __future__ import annotations

import streamlit as st

from app import state, ui

EXAMPLES = (
    "Which invoices have discrepancies?",
    "How much do we owe in total?",
    "Which invoices are overdue?",
    "Why is DOC-S-0005 on hold?",
    "Why was DOC-S-0003 rejected?",
    "What do we owe each vendor?",
    "How are invoices categorized?",
    "Who must approve an invoice over $25,000?",
)
MODES = {"live": ":material/bolt: Live AI answer",
         "offline": ":material/cloud_off: Answered from the records (offline, no AI)",
         "refused": ":material/block: Refused: the assistant only reads and explains"}


def _show(answer) -> None:
    st.markdown(ui.md(answer.text))
    st.caption(MODES[answer.mode])
    if answer.sources:
        with st.expander(f"Sources ({len(answer.sources)})"):
            for s in answer.sources:
                st.caption(ui.md(f"**[{s.source_id}]** {s.citation}"))
    for note in answer.notes:
        if answer.mode != "offline" or "offline mode" not in note:
            st.caption(ui.md(f":material/warning: {note}"))


def render() -> None:
    env = state.environment()
    rt = state.ai_runtime()
    ui.header("AI Assistant", "Ask about invoices, discrepancies, what is owed and the approval policy.")
    st.caption((f":material/bolt: Live AI is on: {state.usage().remaining('assistant_questions')} questions left in "
                "this session." if rt.live else
                ":material/cloud_off: Offline mode: answers are assembled from the records without AI.")
               + " Read-only: it cannot approve, post, pay or change anything.")
    history = st.session_state.setdefault("chat", [])
    picked = st.pills("Suggested questions", EXAMPLES, selection_mode="single", key="example_pick")
    for question, answer in history:
        with st.chat_message("user"):
            st.write(question)
        with st.chat_message("assistant", avatar=":material/smart_toy:"):
            _show(answer)
    question = st.chat_input("Ask a question, e.g. Which invoices are on hold?",
                             max_chars=env.loaded.settings.assistant.question_char_limit)
    if not question and picked and st.session_state.get("example_done") != picked:
        question = picked
        st.session_state["example_done"] = picked
    if not question:
        return
    with st.chat_message("user"):
        st.write(question)
    with st.chat_message("assistant", avatar=":material/smart_toy:"):
        live, why = state.live_check("assistant_questions")
        with st.spinner("Reading the records…"), state.session().reader() as conn:
            answer = state.assistant().ask(question, conn, context={"page": "assistant"}, live=live)
        if live:
            state.usage().record("assistant_questions")
        state.log_ai("assistant", answer)
        if rt.live and not live and answer.mode == "offline":
            answer.notes.insert(0, f"Live AI not used: {why}.")
        _show(answer)
    history.append((question, answer))
    del history[:-12]
