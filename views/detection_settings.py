"""Detection Settings tab: edit thresholds and scoring weights (saved in the database)."""
from __future__ import annotations

import dataclasses

import streamlit as st

from fraud.config import ACCURACY_TEXT, DEMO_LABEL, FIELD_SPECS, ML_MIN_TRANSACTIONS
from fraud.settings_store import is_customised, load_config, reset_config, save_config

NOTICE = (f"**{DEMO_LABEL}.** This is an academic prototype: no real procurement policy and no confirmed fraud cases were "
          "used to choose any value on this page. The approval limit of ₹10,000 is a temporary demonstration placeholder.")


def render_detection_settings(username: str) -> None:
    st.warning(NOTICE)
    cfg = load_config()
    st.caption("Saved settings apply to the next detection run. " + ("Currently **customised**." if is_customised()
                                                                  else "Currently using the **initial demonstration values**."))
    values: dict = {}
    groups: dict[str, list] = {}
    for spec in FIELD_SPECS:
        groups.setdefault(spec[7], []).append(spec)
    with st.form("ds_form"):
        for group, specs in groups.items():
            st.markdown(f"**{group}**  ·  _{DEMO_LABEL.lower()}_")
            cols = st.columns(3)
            for i, (name, label, kind, lo, hi, step, helptxt, _g) in enumerate(specs):
                cur = getattr(cfg, name)
                with cols[i % 3]:
                    if kind == "int":
                        values[name] = int(st.number_input(label, int(lo), int(hi), int(cur), int(step), help=helptxt or None, key=f"ds_{name}"))
                    else:
                        values[name] = float(st.number_input(label, float(lo), float(hi), float(cur), float(step), help=helptxt or None, key=f"ds_{name}"))
        st.markdown("**Machine learning – fixed requirement**")
        st.number_input("Minimum transactions to train the model (fixed)", value=ML_MIN_TRANSACTIONS, disabled=True, key="ds_min",
                        help="Project requirement; cannot be lowered. Rule-based checks always run, with any number of transactions.")
        saved = st.form_submit_button("💾 Save settings", type="primary")
    if saved:
        try:
            new = dataclasses.replace(cfg, **values)
            save_config(new, username)
            st.success("Settings saved and recorded in the audit history.")
        except ValueError as exc:
            st.error(f"Not saved: {exc}")
    if st.button("Restore demonstration defaults", key="ds_reset"):
        reset_config(username)
        for spec in FIELD_SPECS:
            st.session_state.pop(f"ds_{spec[0]}", None)
        st.rerun()
    st.markdown("**Model accuracy**")
    st.info(ACCURACY_TEXT)
