"""Result object returned by the assistant."""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

FINDING = "Stored records"                      # plain facts read from the database
INDICATOR = "Possible risk indicators"          # detection results: suspicious signs, not confirmed fraud
INFO = "Information"
UNAVAILABLE = "Not available"

INDICATOR_NOTE = "These are suspicious indicators and do not prove fraud. Human review is required."


@dataclass
class Answer:
    text: str
    kind: str = INFO
    intent: str = "none"
    table: pd.DataFrame | None = None
    evidence: list[str] = field(default_factory=list)       # IDs of the records the answer is based on
    column_config: dict | None = None
    tint: list[str] = field(default_factory=list)
    used_ai: bool = False                                   # True only if an external AI service chose the intent
