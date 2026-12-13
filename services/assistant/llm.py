"""Optional external AI service (off by default).

If enabled, the service is used for ONE narrow job: choosing which of the fixed supported question types a question that the
built-in rules did not recognise belongs to. It receives only the question text. It never sees database records, never writes
SQL and never writes answer text; its reply is accepted only if it is exactly one name from the fixed intent list. Every answer
still comes from the database handlers. If it is disabled, misconfigured or unreachable, the assistant uses database mode.

Environment variables (never hard-coded, never shown in the interface):
  ASSISTANT_AI_ENABLED=true       opt in to the external service
  ANTHROPIC_API_KEY=...           API key (required when enabled)
  ASSISTANT_AI_MODEL=...          model id (required when enabled)
"""
from __future__ import annotations

import json
import logging
import os
import re
import urllib.request
from dataclasses import dataclass
from typing import Callable

from services.assistant.intents import SUPPORTED, UNSUPPORTED, clean_question

log = logging.getLogger("procureguard.assistant")
API_URL = "https://api.anthropic.com/v1/messages"
TIMEOUT_S = 15
SECRET_RE = re.compile(r"(sk-[A-Za-z0-9_-]{6,}|x-api-key\S*|Bearer\s+\S+)", re.I)


@dataclass(frozen=True)
class AIStatus:
    connected: bool
    mode: str            # text shown in the interface
    detail: str


def scrub(text: str) -> str:
    """Remove anything that looks like a credential from text before it is logged or shown."""
    t = SECRET_RE.sub("[redacted]", str(text))
    key = os.getenv("ANTHROPIC_API_KEY")
    return t.replace(key, "[redacted]") if key else t


def status() -> AIStatus:
    if os.getenv("ASSISTANT_AI_ENABLED", "").strip().lower() not in {"1", "true", "yes"}:
        return AIStatus(False, "Database mode", "No external AI service is connected. Questions are matched to built-in database queries.")
    missing = [n for n in ("ANTHROPIC_API_KEY", "ASSISTANT_AI_MODEL") if not os.getenv(n, "").strip()]
    if missing:
        return AIStatus(False, "Database mode", "An external AI service was requested but is not configured (" + ", ".join(missing) + " missing). Using database mode.")
    return AIStatus(True, "Database mode + AI question routing", "An external AI service helps choose the question type. All answers still come from the database.")


def _post(payload: dict, headers: dict) -> dict:
    req = urllib.request.Request(API_URL, json.dumps(payload).encode(), headers, method="POST")
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:            # noqa: S310 (fixed https URL)
        return json.loads(r.read())


def classify_with_ai(question: str, transport: Callable[[dict, dict], dict] | None = None) -> str | None:
    """Return a supported intent name, or None (disabled, failed, or the reply was not an allowed intent)."""
    if not status().connected:
        return None
    q = clean_question(question)
    prompt = ("Classify the user's question about procurement data into exactly one of these labels, or 'unsupported'. "
              "Reply with the label only.\nLabels: " + ", ".join(SUPPORTED) + f"\nQuestion: {q}")
    payload = {"model": os.environ["ASSISTANT_AI_MODEL"], "max_tokens": 20, "messages": [{"role": "user", "content": prompt}]}
    headers = {"content-type": "application/json", "anthropic-version": "2023-06-01", "x-api-key": os.environ["ANTHROPIC_API_KEY"]}
    try:
        data = (transport or _post)(payload, headers)
        label = "".join(b.get("text", "") for b in data.get("content", []) if isinstance(b, dict)).strip().lower()
    except Exception as exc:                                              # network, auth, quota, malformed reply
        log.warning("AI intent routing failed (%s): %s", type(exc).__name__, scrub(exc))
        return None
    return label if label in SUPPORTED and label != UNSUPPORTED else None
