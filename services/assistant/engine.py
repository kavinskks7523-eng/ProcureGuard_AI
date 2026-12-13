"""Assistant entry point: question in, grounded Answer out. Never raises for ordinary problems."""
from __future__ import annotations

import logging

from database.db import get_connection
from services.assistant import llm
from services.assistant.handlers import HANDLERS
from services.assistant.intents import EXAMPLES, UNSUPPORTED, Parsed, classify, clean_question
from services.assistant.models import INFO, UNAVAILABLE, Answer
from services.repository import log_audit

log = logging.getLogger("procureguard.assistant")
UNSUPPORTED_TEXT = ("I can't answer that from the stored procurement data. I can help with questions such as:\n\n" + "\n".join(f"- {e}" for e in EXAMPLES[:6])
                    + "\n\nType **help** to see everything I support.")
ERROR_TEXT = "Sorry, something went wrong while reading the records, so I could not answer. Nothing was changed. Please try again, or rephrase the question."


def ask(question: str, user: dict | None, transport=None) -> Answer:
    if not user:
        return Answer("Please sign in to use the assistant.", UNAVAILABLE, "denied")
    q = clean_question(question)
    if not q:
        return Answer("Please type a question.", INFO, "empty")
    parsed, used_ai = classify(q), False
    if parsed.intent == UNSUPPORTED:
        label = llm.classify_with_ai(q, transport)
        if label:
            parsed, used_ai = Parsed(label, top_n=parsed.top_n, invoice_ref=parsed.invoice_ref, raw=q), True
    try:
        answer = HANDLERS[parsed.intent](parsed) if parsed.intent in HANDLERS else Answer(UNSUPPORTED_TEXT, INFO, UNSUPPORTED)
    except Exception as exc:                                              # never show a stack trace, never leak details
        log.error("assistant handler %s failed (%s): %s", parsed.intent, type(exc).__name__, llm.scrub(exc))
        answer = Answer(ERROR_TEXT, UNAVAILABLE, parsed.intent)
    answer.used_ai = used_ai
    _audit(user, parsed.intent, q, used_ai)
    return answer


def _audit(user: dict, intent: str, question: str, used_ai: bool) -> None:
    try:
        with get_connection() as conn:
            log_audit(conn, str(user.get("username", "?")), "ASSISTANT_QUERY", "assistant", intent, details=f"{'ai-routed; ' if used_ai else ''}{question[:200]}")
    except Exception as exc:
        log.warning("could not write assistant audit entry (%s)", type(exc).__name__)
