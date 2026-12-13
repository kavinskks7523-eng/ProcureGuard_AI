"""Supplier relationship indicators tab (Phase 7). Access to unmasked identifiers is restricted and logged."""
from __future__ import annotations

import streamlit as st

from components.charts import relationship_graph
from components.header import section_title
from components.kpi import kpi_row
from components.tables import show_table
from config.settings import COLORS, RISK_COLORS
from services import suppliers as S
from services.supplier_relationships import NOTE, clusters, find_relationships

INTRO = ("Suppliers are shown as possibly connected **only when a stored identifier is exactly the same** (registration number, bank account, "
         "e-mail, phone, address or contact person). Similar names are never treated as a relationship, and a shared value can have an "
         "innocent explanation. Every item below is an indicator **requiring human verification**. Ownership data is not stored, so it is not analysed.")


def render_relationships_tab(ctx: dict) -> None:
    suppliers, user, privileged = ctx["frames"]["suppliers"], ctx["user"], ctx["privileged"]
    st.caption(INTRO)
    reveal = False
    if privileged:
        reveal = st.checkbox("Show full identifier values (restricted; this access is logged)", key="sup_reveal")
        if reveal and not st.session_state.get("sup_reveal_logged"):
            S.log_sensitive_access(user.get("username", "?"), "REVEAL_SUPPLIER_IDENTIFIERS", "relationship analysis: full values shown")
            st.session_state["sup_reveal_logged"] = True
        if not reveal:
            st.session_state.pop("sup_reveal_logged", None)
    else:
        st.info("Identifier values are masked. Full values are restricted to administrators and reviewers.")
    groups = find_relationships(suppliers, reveal=reveal)
    if groups.empty:
        st.success(f"No supplier shares a stored identifier with another among {len(suppliers):,} supplier(s).")
        return
    f1, f2 = st.columns(2)
    strengths = f1.multiselect("Indicator strength", ["Strong", "Moderate", "Weak"], default=["Strong", "Moderate", "Weak"], key="sup_rel_strength")
    types = f2.multiselect("Shared identifier", sorted(groups["type"].unique()), default=sorted(groups["type"].unique()), key="sup_rel_type")
    g = groups[groups["strength"].isin(strengths) & groups["type"].isin(types)].reset_index(drop=True)
    cl = clusters(g) if len(g) else g
    kpi_row([
        {"label": "Shared identifiers", "value": f"{len(g):,}", "accent": COLORS["navy"]},
        {"label": "Suppliers involved", "value": f"{len({i for ids in g['supplier_ids'] for i in ids}):,}" if len(g) else "0", "accent": COLORS["blue"]},
        {"label": "Connected groups", "value": f"{len(cl):,}", "accent": RISK_COLORS["Medium"]},
        {"label": "Strong indicators", "value": f"{(g['strength'] == 'Strong').sum():,}" if len(g) else "0", "accent": RISK_COLORS["High"]},
    ])
    st.write("")
    if g.empty:
        st.info("No shared identifiers match the selected filters.")
        return
    with st.container(border=True):
        st.markdown("**Possible connections** (a line = suppliers sharing an identifier)")
        st.plotly_chart(relationship_graph(g), width="stretch", key="sup_rel_graph", config={"displayModeBar": False})
    section_title("Shared identifiers", NOTE)
    show_table(g.assign(supplier_names=g["supplier_names"].map(", ".join), supplier_ids=g["supplier_ids"].map(", ".join))[
        ["group_id", "type", "strength", "value", "supplier_names", "n_suppliers"]],
        {"group_id": st.column_config.TextColumn("ID", width="small"), "type": st.column_config.TextColumn("Shared identifier"),
         "strength": st.column_config.TextColumn("Strength"), "value": st.column_config.TextColumn("Value" + ("" if reveal else " (masked)")),
         "supplier_names": st.column_config.TextColumn("Suppliers", width="large"), "n_suppliers": st.column_config.NumberColumn("Count")},
        ["strength"], height=min(80 + 36 * len(g), 380), key="sup_rel_table")
    section_title("Connected supplier groups", "Suppliers linked directly or through others; verify before drawing any conclusion")
    show_table(cl.assign(suppliers=cl["suppliers"].map(", ".join), link_types=cl["link_types"].map(", ".join)),
               {"suppliers": st.column_config.TextColumn("Supplier IDs", width="large"), "link_types": st.column_config.TextColumn("Linked by", width="large"),
                "strongest": st.column_config.TextColumn("Strongest"), "n_suppliers": st.column_config.NumberColumn("Suppliers"),
                "groups": st.column_config.NumberColumn("Shared items")}, ["strongest"], height=min(80 + 36 * len(cl), 300), key="sup_rel_clusters")
