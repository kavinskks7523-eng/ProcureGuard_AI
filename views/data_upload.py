"""Data Upload page (protected): validate CSV/Excel files and import them into SQLite."""
from __future__ import annotations

import streamlit as st

from auth import current_user, require_login
from components.filters import apply_search
from components.header import page_header, section_title
from components.kpi import kpi_row
from config.settings import COLORS, MAX_UPLOAD_MB, MAX_UPLOAD_ROWS, RISK_COLORS, TEMPLATES_DIR
from services.export import to_csv_bytes
from services.repository import (
    TABLE_LABELS,
    DuplicateImportError,
    ImportFailed,
    build_lookups,
    fetch_table,
    file_hash,
    find_import_by_hash,
    import_dataset,
    import_history,
    undo_blockers,
    undo_import,
    mask_account,
    table_counts,
)
from services.schemas import DATASETS, DATE_FORMATS_HELP, IMPORT_ORDER, columns_help, template_csv
from services.validation import read_upload, validate


@require_login
def render_data_upload() -> None:
    page_header("Data Upload", "Import procurement records from CSV or Excel into the database")
    counts = table_counts()
    kpi_row([
        {"label": "Suppliers", "value": f"{counts['Suppliers']:,}", "accent": COLORS["navy"]},
        {"label": "Purchase Orders", "value": f"{counts['Purchase Orders']:,}", "accent": COLORS["blue"]},
        {"label": "Invoices", "value": f"{counts['Invoices']:,}", "accent": COLORS["blue"]},
        {"label": "Payments", "value": f"{counts['Payments']:,}", "accent": COLORS["blue"]},
    ])
    st.write("")
    flash = st.session_state.pop("upload_flash", None)
    if flash:
        st.success(flash)
    tab_up, tab_data, tab_hist = st.tabs(["⬆️  Upload", "🗂️  Stored Data", "🕘  Import History"])
    with tab_up:
        _upload_tab(counts)
    with tab_data:
        _stored_tab()
    with tab_hist:
        _history_tab()


# --------------------------------------------------------------------------- upload
def _upload_tab(counts: dict) -> None:
    labels = {k: f"{i + 1}. {DATASETS[k].label}" for i, k in enumerate(IMPORT_ORDER)}
    key = st.radio("What are you uploading?", IMPORT_ORDER, format_func=labels.get,
                   horizontal=True, key="up_dataset")
    ds = DATASETS[key]
    st.caption(f"{ds.description} Recommended order: "
               + " → ".join(DATASETS[k].label for k in IMPORT_ORDER) + ".")

    with st.expander("Required columns and templates", expanded=False):
        st.dataframe(columns_help(ds), hide_index=True, width="stretch")
        st.caption(f"Dates: {DATE_FORMATS_HELP}. Header names are not case-sensitive. "
                   f"Max {MAX_UPLOAD_MB} MB / {MAX_UPLOAD_ROWS:,} rows per file. Excel: first sheet is read (.xlsx only).")
        c1, c2 = st.columns(2)
        with c1:
            st.download_button("⬇️  Download blank template (CSV)", template_csv(ds),
                               f"{key}_template.csv", "text/csv", key=f"dl_tpl_{key}", width="stretch")
        example = TEMPLATES_DIR / "examples" / f"{key}_example.csv"
        if example.exists():
            with c2:
                st.download_button("⬇️  Download fictional format example", example.read_bytes(),
                                   f"{key}_example.csv", "text/csv", key=f"dl_ex_{key}", width="stretch")
            st.caption("The example file contains made-up records (EX- IDs) that only illustrate the format. "
                       "Importing it adds that fictional data to your database.")

    o1, o2 = st.columns(2)
    with o1:
        mode = st.radio("If a record already exists in the database",
                        ["skip", "update"], key="up_mode",
                        format_func={"skip": "Skip it (safe default)", "update": "Update it with the file's values"}.get)
    with o2:
        day_first = st.selectbox("Dates written like 01/02/2026 mean",
                                 ["Day first (DD/MM/YYYY)", "Month first (MM/DD/YYYY)"], key="up_dayfirst"
                                 ).startswith("Day")
        st.caption("YYYY-MM-DD dates are always unambiguous.")
    update = mode == "update"
    if update:
        st.caption("Update mode changes stored records. Blank cells never overwrite existing values, "
                   "and every change is written to the audit log.")

    uploaded = st.file_uploader("Upload a CSV or Excel (.xlsx) file", type=["csv", "xlsx"],
                                key=f"up_file_{key}")
    if uploaded is None:
        st.info("Choose a file to validate it. Nothing is saved until you click Import.")
        return

    data, name = uploaded.getvalue(), uploaded.name
    digest = file_hash(data)
    raw, read_errors = read_upload(name, data)
    if read_errors:
        for e in read_errors:
            st.error(e)
        return

    cache_key = (key, digest, tuple(counts.values()), update, day_first)
    cached = st.session_state.get("up_cache")
    if cached and cached[0] == cache_key:
        res = cached[1]
    else:
        res = validate(key, raw, build_lookups(key, with_rows=update), update_existing=update, day_first=day_first)
        st.session_state["up_cache"] = (cache_key, res)

    if res.file_errors:
        for e in res.file_errors:
            st.error(e)
        st.caption("Download the template above and make sure the header row matches.")
        return
    for n in res.notes:
        st.caption(f"ℹ️ {n}")

    cards = [
        {"label": "Rows in file", "value": f"{res.total_rows:,}", "accent": COLORS["navy"]},
        {"label": "New records", "value": f"{res.valid_count:,}", "accent": RISK_COLORS["Low"],
         "subtext": f"{res.warning_count:,} warning(s)" if res.warning_count else ""},
    ]
    if update:
        cards.append({"label": "Will update", "value": f"{res.update_count:,}", "accent": RISK_COLORS["Medium"],
                      "subtext": "existing records changed"})
    cards += [
        {"label": "Already in database", "value": f"{res.duplicate_count:,}", "accent": COLORS["blue"],
         "subtext": "identical, left as is" if update else "skipped, not re-imported"},
        {"label": "Rejected", "value": f"{res.invalid_rows:,}", "accent": RISK_COLORS["High"],
         "subtext": f"{res.error_count:,} error(s)"},
    ]
    kpi_row(cards)
    st.write("")

    previous = find_import_by_hash(key, digest)
    if previous:
        st.warning(f"This exact file was already imported on {previous['uploaded_at']} UTC by "
                   f"{previous['uploaded_by']} (import #{previous['import_id']}). Import is disabled to "
                   "prevent duplicates.")

    names = [f"✅  New ({res.valid_count})"]
    if update:
        names.append(f"✏️  Updates ({res.update_count})")
    names += [f"⚠️  Issues ({len(res.issues)})", f"♻️  Already in database ({res.duplicate_count})"]
    tabs = st.tabs(names)
    t_ok, t_issue, t_dup = tabs[0], tabs[-2], tabs[-1]
    if update:
        with tabs[1]:
            if res.updates.empty:
                st.info("No existing records would change.")
            else:
                st.dataframe(res.updates, hide_index=True, width="stretch", height=380)
    with t_ok:
        if res.clean.empty:
            st.info("No new records in this file.")
        else:
            q = st.text_input("Search", placeholder="Search the records to be imported…",
                              key="up_prev_search", label_visibility="collapsed").strip()
            prev = res.clean.copy()
            if "bank_account_number" in prev:
                prev["bank_account_number"] = prev["bank_account_number"].map(mask_account)
            st.dataframe(apply_search(prev, q, list(prev.columns)), hide_index=True, width="stretch", height=380)
    with t_issue:
        if res.issues.empty:
            st.success("No issues found.")
        else:
            sev = st.multiselect("Severity", ["Error", "Warning"], default=["Error", "Warning"], key="up_sev")
            shown = res.issues[res.issues["Severity"].isin(sev)]
            st.dataframe(shown, hide_index=True, width="stretch", height=380)
            st.download_button("⬇️  Download issues (CSV)", to_csv_bytes(res.issues),
                               f"{key}_issues.csv", "text/csv", key="dl_issues")
            st.caption("Row numbers match your spreadsheet (header = row 1). Errors reject the row; "
                       "warnings (missing optional values) do not.")
    with t_dup:
        if res.duplicates.empty:
            st.info("None of these records exist in the database yet.")
        else:
            st.dataframe(res.duplicates, hide_index=True, width="stretch", height=380)

    if res.invalid_rows:
        st.warning(f"{res.invalid_rows:,} rejected row(s) will NOT be imported. You can import the valid rows now "
                   "and upload a corrected file later; rows already imported will be skipped as duplicates.")

    label = f"Import {res.valid_count:,} new record(s)" + (f" and update {res.update_count:,}" if res.update_count else "")
    clicked = st.button(label, type="primary",
                        disabled=bool(previous) or not res.can_import, key="up_import_btn")
    if clicked:
        try:
            out = import_dataset(key, res, name, data, current_user()["username"])
        except DuplicateImportError:
            st.error("This exact file has already been imported.")
        except ImportFailed as exc:
            st.error(str(exc))
        else:
            st.session_state.pop("up_cache", None)
            st.session_state["upload_flash"] = (
                f"Imported {out['imported']:,} {ds.label.lower()} record(s)"
                + (f", updated {out['updated']:,}" if out["updated"] else "")
                + f" (import #{out['import_id']}). {out['duplicates']:,} duplicate(s) skipped, {out['invalid']:,} rejected."
            )
            st.rerun()


# --------------------------------------------------------------------------- stored data
def _stored_tab() -> None:
    section_title("Records in the database")
    c1, c2 = st.columns([1, 2])
    with c1:
        label = st.selectbox("Table", TABLE_LABELS, key="sd_table")
    with c2:
        q = st.text_input("Search", placeholder="Search all columns…", key="sd_search").strip()
    df = fetch_table(label)
    if df.empty:
        st.info(f"No {label.lower()} yet.")
        return
    df = apply_search(df, q, list(df.columns))
    st.caption(f"{len(df):,} record(s)" + (" · account numbers are masked" if label == "Suppliers" else ""))
    st.dataframe(df, hide_index=True, width="stretch", height=480, key=f"sd_df_{label}")


def _history_tab() -> None:
    section_title("Import history", "Every accepted upload, newest first")
    h = import_history()
    if h.empty:
        st.info("No imports yet.")
        return
    st.dataframe(h, hide_index=True, width="stretch", height=300)

    section_title("Undo an import", "Removes the records a file created, so a corrected file can be uploaded")
    rows = {int(r.import_id): r for r in h.itertuples()}
    sel = st.selectbox("Import to undo", list(rows), key="undo_sel",
                       format_func=lambda i: f"#{i} · {rows[i].dataset} · {rows[i].filename} · "
                                             f"{rows[i].rows_imported} record(s) · {rows[i].uploaded_at}")
    blockers = undo_blockers(sel)
    if blockers:
        for b in blockers:
            st.warning(b)
        return
    r = rows[sel]
    st.info(f"This will permanently remove the {r.rows_imported} {r.dataset.replace('_', ' ')} record(s) created by "
            f"'{r.filename}'. The same file can be imported again afterwards.")
    ok = st.checkbox("I understand this cannot be undone", key=f"undo_ok_{sel}")
    if st.button("Undo this import", disabled=not ok, key="undo_btn"):
        try:
            out = undo_import(sel, current_user()["username"])
        except ImportFailed as exc:
            st.error(str(exc))
        else:
            st.session_state.pop("up_cache", None)
            st.session_state["upload_flash"] = (f"Undid import #{sel}: removed {out['removed']:,} "
                                                f"{out['dataset'].replace('_', ' ')} record(s).")
            st.rerun()
