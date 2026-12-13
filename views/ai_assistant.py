"""AI Procurement Assistant page (protected). Answers come from stored records; see services/assistant."""
from __future__ import annotations

import streamlit as st

from auth import require_login
from auth.session import current_user
from components.header import page_header
from components.tables import show_table
from services import assistant
from services.assistant.intents import EXAMPLES
from services.assistant.models import Answer

HISTORY_KEY, MAX_TURNS = "ai_history", 40


def _render(a: Answer, key: str) -> None:
    st.markdown(a.text)
    if a.table is not None and len(a.table):
        show_table(a.table, a.column_config or {}, a.tint or [], height=min(80 + 36 * len(a.table), 420), key=key)
    if a.evidence:
        shown = ", ".join(a.evidence[:12]) + (f" and {len(a.evidence) - 12} more" if len(a.evidence) > 12 else "")
        st.caption(f"**{a.kind}** · based on: {shown}" + (" · question routed by an external AI service" if a.used_ai else ""))
    elif a.kind:
        st.caption(f"**{a.kind}**")


def _ask(question: str) -> None:
    hist = st.session_state.setdefault(HISTORY_KEY, [])
    hist.append({"role": "user", "text": question})
    with st.spinner("Looking through the records…"):
        ans = assistant.ask(question, current_user())
    hist.append({"role": "assistant", "answer": ans})
    del hist[:-MAX_TURNS * 2]


def _example(q: str) -> None:
    st.session_state["ai_pending"] = q


@require_login
def render_ai_assistant() -> None:
    page_header("AI Assistant", "Ask questions about procurement records in plain language")
    s = assistant.status()
    st.info(f"**{s.mode}.** {s.detail} Answers are read from the stored records only; the assistant cannot change or delete anything, "
            "and what it reports are indicators for human review, not confirmed fraud.")
    hist = st.session_state.setdefault(HISTORY_KEY, [])
    top = st.columns([6, 1])
    with top[1]:
        if hist and st.button("Clear chat", key="ai_clear", width="stretch"):
            st.session_state[HISTORY_KEY] = []
            st.rerun()
    if not hist:
        with st.chat_message("assistant"):
            st.write("Hello! Ask me about invoices, suppliers, alerts, prices or purchase orders. Try one of these:")
        for i, e in enumerate(EXAMPLES):
            st.button(e, key=f"ai_ex_{i}", on_click=_example, args=(e,))
    for i, m in enumerate(hist):
        with st.chat_message(m["role"]):
            if m["role"] == "user":
                st.write(m["text"])
            else:
                _render(m["answer"], f"ai_tbl_{i}")
    pending = st.session_state.pop("ai_pending", None)
    typed = st.chat_input("Ask about invoices, suppliers, alerts, prices…", key="ai_input", max_chars=500)
    q = typed or pending
    if q:
        _ask(q)
        st.rerun()
