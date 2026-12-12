"""AI Financial Assistant: questions answered from this session's records and the policies, with citations."""

from __future__ import annotations

import streamlit as st

from app import state, ui

EXAMPLES = (
    "Why is DOC-S-0005 on hold?",
    "Which invoices are on payment hold?",
    "What is our AP aging?",
    "Which vendors do we owe the most?",
    "Are there any PO price discrepancies?",
    "How was DOC-S-0001 coded and what is its journal entry?",
    "What is the policy on duplicate invoices?",
    "Who can release a payment hold?",
)


def _show(answer) -> None:
    st.markdown(ui.md(answer.text))
    if answer.sources:
        with st.expander(f"Sources ({len(answer.sources)})"):
            for s in answer.sources:
                st.caption(ui.md(f"**[{s.source_id}]** {s.citation}"))
                record = next((r for r in answer.records if r.source_id == s.source_id), None)
                if record is not None:
                    st.code(record.text[:1500], language=None, wrap_lines=True)
    meta = {"live": ":material/bolt: Live AI answer", "offline": ":material/cloud_off: Answered from records "
            "(no AI)", "refused": ":material/block: Refused before anything was read or sent"}[answer.mode]
    st.caption(meta + (f" · cost {ui.fmt.usd_cost(answer.booked_usd)}" if answer.booked_usd else ""))
    for note in answer.notes:
        if answer.mode != "offline" or "offline mode" not in note:
            st.caption(ui.md(f":material/warning: {note}"))


def render() -> None:
    env = state.environment()
    ui.header("AI Financial Assistant", "Ask about invoices, holds, entries, reports and policies")
    ui.notice(env.loaded.settings.app.demo_as_of)
    st.caption("The assistant reads only this session's records (through a read-only connection) and the policy "
               "documents. It explains; it cannot approve, post, pay, release or change anything. Every answer lists "
               "its sources, and amounts not found in them are flagged.")
    rt = state.ai_runtime()
    usage = state.usage()
    st.caption(f":material/bolt: Live AI · {usage.remaining('assistant_questions')} questions left in this session"
               if rt.live else f":material/cloud_off: Offline mode ({rt.reason}): answers are assembled from the "
                               "records without AI, with the same sources.")
    history = st.session_state.setdefault("chat", [])
    picked = st.pills("Try a question", EXAMPLES, selection_mode="single", key="example_pick")
    for question, answer in history:
        with st.chat_message("user"):
            st.write(question)
        with st.chat_message("assistant", avatar=":material/smart_toy:"):
            _show(answer)
    question = st.chat_input("Ask about an invoice (e.g. DOC-S-0004), a vendor, a hold, a report or a policy",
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
            usage.record("assistant_questions")
        state.log_ai("assistant", answer)
        if rt.live and not live and answer.mode == "offline":
            answer.notes.insert(0, f"Live AI not used: {why}.")
        _show(answer)
    history.append((question, answer))
    del history[:-12]
