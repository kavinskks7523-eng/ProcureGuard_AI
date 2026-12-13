"""Possible supplier connections from IDENTICAL stored identifiers. Indicators only: every result needs human verification.

Rules
  * Two suppliers are linked only when a stored identifier is exactly the same after normalisation (case, spacing, punctuation):
    registration number, bank account, contact e-mail, contact phone, address, or contact person name.
  * Similar names are NEVER treated as a relationship, and nothing is inferred beyond the shared value itself.
  * Placeholder values ("n/a", "unknown", …) and values too short to identify anything are ignored.
  * Values are masked in the output unless the caller explicitly asks to reveal them (authorised users only; see the view).
  * "Common ownership" data is not stored in this database, so it is not analysed.
"""
from __future__ import annotations

import re

import pandas as pd

from fraud.data import norm_email, norm_phone, norm_text_key

PLACEHOLDERS = {"", "na", "n/a", "none", "null", "unknown", "tbd", "nil", "notavailable", "-", "--", "0", "000000"}
NOTE = "Possible connection: requires human verification. A shared value can have an innocent explanation."


def _clean(s: pd.Series) -> pd.Series:
    return s.fillna("").astype(str).str.strip()


def _alnum(s: pd.Series, min_len: int) -> pd.Series:
    k = norm_text_key(s)
    return k.where(~k.isin({re.sub(r"[^0-9a-z]", "", p) for p in PLACEHOLDERS}) & (k.str.len() >= min_len), "")


def _address(s: pd.Series) -> pd.Series:
    a = _clean(s).str.casefold().str.replace(r"[^0-9a-z]+", " ", regex=True).str.strip()
    ok = (a.str.len() >= 12) & (a.str.split().str.len() >= 3)      # generic fragments like "main street" do not qualify
    return a.where(ok, "")


def _person(s: pd.Series) -> pd.Series:
    p = _clean(s).str.casefold().str.replace(r"[^0-9a-z\s]+", " ", regex=True).str.split().str.join(" ")
    ok = (p.str.split().str.len() >= 2) & (p.str.len() >= 5) & ~p.isin({"n a", "not available"})
    return p.where(ok, "")


def _mask(kind: str, raw: str) -> str:
    raw = str(raw)
    if kind in ("Bank account", "Registration number"):
        return "•" * max(len(raw) - 4, 0) + raw[-4:]
    if kind == "Contact phone":
        d = "".join(ch for ch in raw if ch.isdigit())
        return "•" * max(len(d) - 4, 0) + d[-4:]
    if kind == "Contact e-mail":
        local, _, dom = raw.partition("@")
        return f"{local[:1]}•••@{dom}"
    if kind == "Address":
        return raw[:10] + "…"
    return " ".join(w[:1].upper() + "•••" for w in raw.split())          # contact person: initials only


# (column, label, strength, normaliser). Strength reflects how specific the identifier is, not proof of anything.
FIELDS = [
    ("registration_number", "Registration number", "Strong", lambda s: _alnum(s, 5)),
    ("bank_account_number", "Bank account", "Strong", lambda s: _alnum(s, 6)),
    ("contact_email", "Contact e-mail", "Moderate", norm_email),
    ("contact_phone", "Contact phone", "Moderate", norm_phone),
    ("address", "Address", "Moderate", _address),
    ("contact_person", "Contact person", "Weak", _person),
]
STRENGTH_ORDER = {"Strong": 0, "Moderate": 1, "Weak": 2}
GROUP_COLUMNS = ["group_id", "type", "strength", "value", "supplier_ids", "supplier_names", "n_suppliers", "note"]


def find_relationships(suppliers: pd.DataFrame, reveal: bool = False) -> pd.DataFrame:
    """One row per shared identifier value held by two or more suppliers. ``value`` is masked unless ``reveal``."""
    rows = []
    for col, label, strength, norm in FIELDS:
        if col not in suppliers.columns:
            continue
        key = norm(suppliers[col])
        raw = _clean(suppliers[col])
        df = pd.DataFrame({"supplier_id": suppliers["supplier_id"], "supplier_name": suppliers["supplier_name"], "key": key, "raw": raw})
        df = df[df["key"] != ""]
        for k, g in df.groupby("key"):
            if g["supplier_id"].nunique() < 2:
                continue
            shown = g["raw"].iloc[0] if reveal else _mask(label, k if label in ("Address", "Contact person") else g["raw"].iloc[0])
            ids = sorted(g["supplier_id"].unique())
            names = [g.loc[g["supplier_id"] == i, "supplier_name"].iloc[0] for i in ids]
            rows.append({"type": label, "strength": strength, "value": shown, "supplier_ids": ids, "supplier_names": names,
                         "n_suppliers": len(ids), "note": NOTE})
    out = pd.DataFrame(rows, columns=[c for c in GROUP_COLUMNS if c != "group_id"])
    if out.empty:
        return pd.DataFrame(columns=GROUP_COLUMNS)
    out = out.sort_values(["strength", "type", "n_suppliers"], key=lambda c: c.map(STRENGTH_ORDER) if c.name == "strength" else c,
                          ascending=[True, True, False]).reset_index(drop=True)
    out.insert(0, "group_id", [f"REL-{i + 1:03d}" for i in range(len(out))])
    return out


def clusters(groups: pd.DataFrame) -> pd.DataFrame:
    """Suppliers connected (directly or through others) by at least one shared identifier."""
    parent: dict[str, str] = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for ids in groups["supplier_ids"]:
        for other in ids[1:]:
            parent[find(other)] = find(ids[0])
    comp: dict[str, set] = {}
    for x in list(parent):
        comp.setdefault(find(x), set()).add(x)
    rows = []
    for members in comp.values():
        links = groups[groups["supplier_ids"].map(lambda ids: bool(members & set(ids)))]
        rows.append({"suppliers": sorted(members), "n_suppliers": len(members), "link_types": sorted(set(links["type"])),
                     "strongest": min(links["strength"], key=STRENGTH_ORDER.get), "groups": len(links)})
    df = pd.DataFrame(rows, columns=["suppliers", "n_suppliers", "link_types", "strongest", "groups"])
    if df.empty:
        return df
    df = df.sort_values(["n_suppliers", "groups"], ascending=False).reset_index(drop=True)
    df.insert(0, "cluster", [f"CL-{i + 1:02d}" for i in range(len(df))])
    return df


def for_supplier(groups: pd.DataFrame, supplier_id: str) -> pd.DataFrame:
    return groups[groups["supplier_ids"].map(lambda ids: supplier_id in ids)].reset_index(drop=True)
