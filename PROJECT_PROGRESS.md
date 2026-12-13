# ProcureGuard AI – Project Progress

One application, nine planned phases. Entry point: `app.py` (Streamlit). Run: `streamlit run app.py`.

| Phase | Scope | Status |
|---|---|---|
| 1 | Project setup, admin login (bcrypt, lockout, session), navy/white theme | Done |
| 2 | Dashboard, 7 sidebar pages, KPIs, Plotly charts (demo data, labelled) | Done |
| 3 / 3.1 | SQLite schema, CSV/Excel upload + validation, duplicate-import prevention, update mode, undo import, DB-backed dashboard, refresh-surviving login | Done |
| 4 | Invoice History and Product History (database only) | Done |
| 5 / 5.1 / 5.2 | Fraud detection engine: 7 rules + Isolation Forest, saved model, rule-based risk score, editable demonstration settings | Done (academic prototype, see limits) |
| 6 | Risk scoring and fraud alert management: 0–100 score with breakdown, evidence/explanations, review workflow with history, dashboard integration | Done (academic prototype) |
| 7 | Advanced supplier analysis: overview, 7 indicators, comparison, relationship indicators, dashboard, privacy controls; migration 8 | Done (academic prototype) |
| 8 | AI Procurement Assistant: 12 database-grounded question types, read-only access, optional external AI routing (off by default) | Done (academic prototype) |
| 9 | Final integration, reports and export, security review, clean-install check, documentation and demo guide | Done |

**Final status: all nine phases complete. Final automated test run: 298 tests, 298 passed, 0 failed** (see Phase 9 section).

## Phase 5 – what was added
**New package `fraud/`** (no Streamlit dependency except `persist`/`engine` use the existing DB layer)
- `config.py` all thresholds and weights (`DetectionConfig`, `FIELD_SPECS`); `settings_store.py` saved settings; `data.py` loads validated DB records; `findings.py` shared finding format
- `rules.py` **rule-based only**: duplicate invoice, high product price, split purchases, shared bank/contact details, repeated round payments, unusual payment timing, unusual transaction frequency
- `features.py` + `ml.py` **machine learning only**: 15 features, median imputation, Isolation Forest, joblib save/reload with SHA-256 + scikit-learn version + feature-list checks
- `engine.py` orchestration (writes nothing); `persist.py` saves alerts (insert-only, idempotent via fingerprint)
**UI:** `views/detection_engine.py`, shown as the "Detection Engine" tab on the Fraud Alerts page (original Alerts tab kept, plus an alert-details panel). Two chart helpers in `components/charts.py`.
**Database (migration 5, non-destructive):** `fraud_alerts` + `source, rule_code, evidence, fingerprint, run_id`; new tables `detection_runs`, `ml_anomaly_scores`; unique index on fingerprint.
**Dependencies:** `scikit-learn`, `joblib` added to `requirements.txt`.
**Tests:** `tests/test_fraud.py` (13 tests). Full suite: 170 passing.
**Test data (fictional):** `templates/examples/fraud_*_example.csv` (8 suppliers, 51 invoices, planted cases for every rule).

## Phase 5.1 – limits that were fixed
*(Historical record. The risk-score weights and category limits described here were superseded in Phase 6: categories are now 0–39 Low, 40–69 Medium, 70–100 High, and ML adds a separate labelled line.)*
- **Risk score:** `fraud/scoring.py` fills `transactions.risk_score` / `risk_category` when findings are saved. Rule-based only
  (High 40, Medium 20, Low 8 points per distinct rule, capped at 100; >= 60 High, >= 20 Medium, else Low). ML is excluded.
  Dashboard and Supplier Analysis now show these categories; the LIVE DATA banner says which state applies.
- **Stale alerts:** open automatic alerts no longer produced by the current run are listed; they are dismissed only when you
  press the button (status change + audit log, never deleted).
- **Unattached findings:** findings for suppliers with no invoices are listed instead of silently dropped.
- **Settings memory:** superseded by the Phase 5.2 settings store below.
- **Tests:** round-payment rule now tested for count and share (mutation-checked). 176 tests passing.

## Phase 5.2 – academic-prototype settings (no real policy or fraud labels available)
- **Placeholder approval limit:** ₹10,000, labelled as a temporary demonstration placeholder everywhere it appears. Display currency is now ₹ (`CURRENCY` in `config/settings.py`).
- **Editable settings:** Fraud Alerts → **Detection Settings** tab. Saved in new table `app_settings` (migration 6, non-destructive), validated,
  logged in the audit history, restorable to the defaults. The Detection Engine always runs with the saved settings.
- **Configurable:** approval limit, all rule thresholds, risk-score points and category limits, ML flag share (table `FIELD_SPECS` in `fraud/config.py`).
- **Labelling:** every threshold and weight is shown as *"Initial demonstration value, requires real-world validation"*.
- **Model accuracy:** shown as *"Not yet measurable – confirmed fraud labels are unavailable."* (Detection Engine ML tab and Detection Settings). No accuracy, precision, recall or validation result exists or is claimed.
- **30-transaction minimum retained:** a fixed requirement. It may be raised in code but never lowered (validation rejects it); not editable in the UI.
- **Rules without ML:** rule-based checks always run with any number of transactions. With fewer than 30, ML is skipped with an explanatory message (tested).
- **Model safety unchanged:** SHA-256 checksum, scikit-learn version and feature-list checks before any model is loaded; tampered files trigger retraining (tested).
- **Data:** only the fictional `templates/examples/fraud_*_example.csv` files (EX- prefix) are used for demonstration and tests. No real fraud cases are claimed.
- **Tests:** 182 passing (new: settings save/reset/audit, validation, weight effect, rules-without-ML, UI form, accuracy wording).

## Phase 6 – Risk scoring and fraud alert management
**Risk score (0–100)** `fraud/scoring.py`: per transaction, each distinct rule that matched adds points for its highest severity
(High 40, Medium 20, Low 8); an ML flag adds a separate line labelled "unconfirmed" (10); capped at 100. Deterministic, no randomness.
Categories (initial demonstration thresholds, require real-world validation, editable in Detection Settings): **0–39 Low, 40–69 Medium, 70–100 High**.
**New indicators** (`fraud/rules.py`, now 10 rules): Overpayment, Purchase Order Mismatch (invoices above PO value, or invoice dated before PO approval),
Repeated Payment Amount. "Unusual supplier activity" is covered by the existing frequency and shared-details rules.
**Explainability** (`fraud/explain.py`): sentences are built only from each finding's stored evidence, e.g. "High-risk transaction (score 76/100) because 3 invoices within
7 days are each below the approval limit … but total …. These are suspicious indicators for review, not confirmed fraud." The score breakdown (weights used at the time) is stored.
**Fraud Alerts page** (`views/alert_management.py`): alert ID, invoice/transaction, supplier, amount, risk score and category, detected indicators, created date, review status;
filters for risk category, supplier, date range and status, plus search and CSV download. Details panel: explanation, score breakdown, raw evidence, other alerts on the same transaction.
**Review workflow** (`fraud/review.py`): authorised roles (`admin`, `reviewer`) can mark Under Review, Resolved, False Positive, Reopen, or save a note. Notes are required for
Resolved / False Positive. Reviewer, role and timestamp are recorded; every action is appended to `alert_review_history` and `audit_log`.
**Safety:** database triggers refuse DELETE on alerts, review history and audit_log, and UPDATE on review history. No code path deletes them.
**Dashboard** (`views/overview.py`): Total / High / Medium / Low alerts, Pending reviews and "Recently detected suspicious transactions" (one row per transaction). Each alert is counted once
(unique alert_id, one category). Alerts are placed by their transaction date, which also fixes the Recent Fraud Alerts card being empty for real data.
**Database (migration 7, non-destructive):** `fraud_alerts` rebuilt by copy-verify-swap to allow the new statuses (Investigating→Under Review, Dismissed→Closed; all rows kept) plus `reviewed_at`;
new tables `alert_review_history`, `transaction_risk`; indexes on status, created date and review history.
**Status values:** Open, Under Review, Resolved, False Positive, Closed (Closed is system-only: the alert is no longer produced by a new run).
**Settings added:** overpayment tolerance, PO mismatch %, repeated-amount count, ML points. Category limit defaults changed to 40 / 70.
**Tests:** `tests/test_alerts.py` (20) plus updated Phase 5 tests. Full suite: 202 passing. Mutation checks (category boundary, required note) are caught by the tests.
**Files:** new `fraud/explain.py`, `fraud/review.py`, `services/alerts.py`, `views/alert_management.py`, `tests/test_alerts.py`; changed `fraud/{config,scoring,rules,findings,persist}.py`,
`database/db.py`, `views/{fraud_alerts,overview,detection_engine}.py`, `services/data_provider.py`, `components/tables.py`, `config/settings.py`.

## Phase 7 – Advanced supplier analysis
**Page** (`views/supplier_analysis.py`, tabs): Suppliers, Dashboard, Compare, Relationships, and the original Phase 2 view kept as **Risk Mix**. Imported (database) data only; demo mode shows guidance.
**Overview per supplier** (`services/suppliers.py`, all from stored records): ID, name, contact, purchase orders (derived through invoices), invoice value, payments (completed), transactions, suspicious alerts (total and active), average transaction value, latest transaction date, risk category. Search by name/ID, date range (recomputes every metric) and risk category; CSV download.
**Risk indicators** (7, each with Yes / No / Not evaluated / Insufficient data plus the evidence sentence): unusual increase in transaction value, repeated duplicate invoices, unusual product price changes, frequent high-risk transactions, multiple suspicious invoices, unusual payment behaviour, sudden change in purchasing activity. Alert-based ones reuse Phase 5/6 results and read "Not evaluated" until detection is saved. Supplier score = points per indicator (default 20, max 100), same category limits as Phase 6; "Unscored" before detection. Thresholds are in Detection Settings (group "Supplier analysis"), initial demonstration values requiring real-world validation.
**Comparison:** two or more suppliers: value, orders, average order, payments, alerts, indicators side by side, charts, and unit prices for products bought from at least two of them.
**Relationships** (`services/supplier_relationships.py`): suppliers are linked only on *identical* stored registration number, bank account (strong), e-mail, phone, address (moderate) or contact person (weak). Similar names are never used; placeholder or generic values are ignored. Shown as indicators requiring human verification. Ownership data is not stored, so it is not analysed.
**Privacy:** contact details, address, bank and registration data are masked for non-authorised users; full values are restricted to `admin`/`reviewer`, and revealing identifiers is written to `audit_log`.
**Integration:** buttons to Invoice History, Product History and Fraud Alerts (pre-filtered); "Supplier analysis" block on the Overview.
**Database (migration 8, non-destructive):** nullable `purchase_orders.supplier_id` (FK to suppliers, indexed) added with `ALTER TABLE`; existing rows and uploads keep working. It is an optional column in the Purchase Orders upload (validated against Suppliers) so orders without an invoice can be attributed. Otherwise orders are still derived through invoices.
**Bug found in browser check and fixed:** contact-person normalisation dropped digits, wrongly linking suppliers named "Example Contact 1/2/…"; regression test added.
**Tests:** `tests/test_suppliers.py` (34, fictional EX- data only). Full suite: see handover. 
**Files:** new `services/suppliers.py`, `services/supplier_relationships.py`, `views/supplier_{dashboard,overview,compare,relationships_view}.py`, `tests/test_suppliers.py`; changed `views/supplier_analysis.py`, `views/overview.py`, `components/{charts,navigation}.py`, `fraud/config.py`, `config/settings.py`.

## Phase 8 – AI Procurement Assistant
**Page** (`views/ai_assistant.py`, replaces the placeholder): chat input and send, conversation history (kept in the session, last 40 turns, "Clear chat"), example-question buttons, loading spinner, friendly error messages, a banner showing the current mode. Same Streamlit design and navigation; the page requires sign-in.
**How it works** (`services/assistant/`): (1) `intents.py` maps the question to one of 12 fixed question types with rules and extracts validated parameters (top-N 1–50, an invoice reference of safe shape; supplier and product names are matched only against names that exist in the database). (2) `handlers.py` answers from stored records using the existing services (`history`, `alerts`, `suppliers`, `fraud.explain`, `fraud.settings_store`) and a few fixed `SELECT` statements with bound parameters. (3) `engine.py` returns an `Answer` (text, optional table, the record IDs it is based on, and a label: *Stored records* for plain facts, *Possible risk indicators* for detection results with the "do not prove fraud" note, *Not available* when data is missing). Question text is never turned into SQL.
**Supported questions:** highest risk invoices; duplicate invoices; suppliers with most alerts; why an invoice is high risk (only indicators actually stored for it); current vs previous product price; unusual price increases; transactions awaiting review; total procurement value; recent high-value purchase orders; compare suppliers; repeated payment amounts; summary of latest suspicious activity; plus `help`. Anything else gets a polite "can't answer from the stored data" with examples.
**Records it can read:** suppliers (names/IDs only; contact, address, bank and registration details are never returned), purchase orders, invoices, payments, transactions, risk scores, alerts and review status. Imported data only (demo data is ignored). If data or detection results are missing it says so instead of guessing.
**Security:** read-only SQLite connection (`mode=ro` plus `query_only`), a single-SELECT guard, no write path of any kind; sign-in required; each question is recorded in `audit_log` as `ASSISTANT_QUERY` (intent and first 200 characters of the question, no secrets); errors are logged with credentials scrubbed and the user only sees a generic message.
**External AI service:** NONE is connected by default and the page says "Database mode". Optional opt-in (`services/assistant/llm.py`): set `ASSISTANT_AI_ENABLED=true`, `ANTHROPIC_API_KEY` and `ASSISTANT_AI_MODEL` in `.env` (never in code or the browser). It is then used only for questions the rules did not recognise, sent only the question text, and its reply is accepted only if it is exactly one of the supported question types. Missing credentials, network failure or an invalid reply fall back to database mode. This path is tested with a fake transport only; it has not been run against the live service.
**Database:** no change (schema stays at version 8).
**Tests:** `tests/test_assistant.py` (53): all 12 questions, database matching (values compared with direct SQL), unsupported/hostile text, empty database, before detection, read-only enforcement, SQL-injection attempts (tables unchanged, nothing leaked), no sensitive supplier data in answers, AI off/missing credentials/whitelist/failure/key scrubbing, authentication, page end-to-end. Mutation checks (read-only mode removed, AI whitelist removed, fabricated reason added) are caught. Full suite: 287 passing.
**Files:** new `services/assistant/{__init__,db,models,intents,handlers,llm,engine}.py`, `tests/test_assistant.py`; changed `views/ai_assistant.py`, `config/settings.py`, `.env.example`.

## Phase 9 – Final integration, testing and completion
**Reports and export (previously a placeholder):** `services/reports.py` + `views/reports.py`. Five reports built from stored records for a chosen period: procurement transaction summary, fraud alert summary, high-risk transaction report, supplier analysis report, invoice history report. Each shows summary figures and every section as a table, and downloads as CSV (main table) and Excel (Summary sheet with title, date, user, period, data source and disclaimer, plus every section). Every data row has a `data_source` column: `DEMO (fictional)`, `Fictional example (EX- ID)` or `Imported`; demo-mode files are named `*_DEMO`. Reports contain no contact, address or bank data; text cells are neutralised against spreadsheet formulas; downloads are written to `audit_log` (`EXPORT_REPORT`). Supplier and invoice reports need imported data and say so otherwise. The earlier raw CSV exports were kept.
**Integration review:** every module was exercised together in one continuous test (`tests/test_integration.py`: login → demo dashboard → UI upload of all four files → live dashboard → invoice and product history → detection run and save → alert review → supplier analysis → assistant → all five reports → logout) and in a real browser. Records stayed intact (counts checked).
**Bugs found and fixed during this phase**
- Excel export wrote no sheets with current pandas (`to_excel` needs `sheet_name=` as a keyword). Found only by a clean-environment install, where pandas 3.1 is newer than the development machine; fixed.
- A variable clean-up I made in the supplier overview broke the Suppliers tab; the new integration test caught it immediately; fixed.
- Tests could create the default database file in the project's `data/` folder; `tests/conftest.py` now redirects the database and model folders to temporary paths for every test.
- Assistant answers rendered imported text as Markdown (a supplier named like a link would become a clickable link); database text is now escaped (test added).
- KPI numbers wrapped mid-figure on narrow cards; they now stay on one line and scale. Report dates no longer show 00:00:00.
- Removed unused imports and variables flagged by pyflakes (`services/history.py`, `fraud/data.py`, `fraud/rules.py`, several views).
**Security review (checked, no destructive change):** bcrypt hashing with salt; lockout (5 failures / 5 minutes); session tokens stored as SHA-256 hashes with 8-hour expiry and revocation; credentials and API key only from environment/`.env` (never rendered or logged, credentials scrubbed from error logs); upload limits (20 MB, 50,000 rows, text length, type) and validation; all SQL parameterised, f-string SQL uses only internal table/column names; assistant connection read-only; HTML escaping for custom HTML, Markdown escaping for assistant text; model files verified by SHA-256, scikit-learn version and feature list before `joblib.load`; delete-protection triggers on alerts, review history and audit log. Not changed: joblib remains a pickle format, so only load model files written by this application.
**Clean-install check:** project copied without `.env`, database or models into a new virtual environment; `python -m pip install -r requirements.txt` succeeded; the full suite was run there and the server started (`/_stcore/health` = ok).
**Documentation:** full `README.md` rewrite, this file, and new `PROJECT_DEMO_GUIDE.md` (demonstration sequence, expected outputs, viva questions).
**Database:** no new migration in Phase 9 (schema version 8).
**Tests (actually executed):** 298 collected, 298 passed, 0 failed, in the working environment (about 2 min 20 s) and also 298 passed in the clean virtual environment. New: `tests/test_reports.py` (9), `tests/test_integration.py` (1), markdown-escaping test; `tests/conftest.py` added.
**Files created:** `services/reports.py`, `tests/test_reports.py`, `tests/test_integration.py`, `tests/conftest.py`, `PROJECT_DEMO_GUIDE.md`. **Modified:** `views/reports.py`, `README.md`, `PROJECT_PROGRESS.md`, `components/styles.py`, `services/assistant/handlers.py`, `views/supplier_overview.py`, `views/supplier_dashboard.py`, `views/product_history.py`, `views/detection_settings.py`, `services/history.py`, `fraud/data.py`, `fraud/rules.py`, `tests/test_assistant.py`.

## Known limitations
- AI Assistant: questions are understood by keyword rules, so unusual wording may not be recognised (try the example questions or type *help*). It cannot answer questions outside the 12 supported types, and it keeps no memory of earlier turns (each question is answered on its own).
- AI Assistant: the optional external AI routing has only been tested with a fake service; no live model was connected or evaluated, and no accuracy is claimed.
- AI Assistant: price comparison needs a product name that matches the stored product text.
- Supplier indicators and relationships are signals for human review, never evidence of fraud. Shared identifiers can be innocent (e.g. a shared accountant or address).
- Purchase orders per supplier are derived from invoices because POs carry no supplier field; a PO with no invoice is not counted. The optional PO `supplier_id` upload column fixes this for new data; POs with neither an invoice nor a supplier_id are listed as a data note on the Suppliers tab.
- Alerts are one per finding, so a transaction can have several alerts sharing one risk score; dashboard counts are of alerts, with the number of suspicious transactions shown beside them.
- Risk scores change only when findings are saved; later setting changes do not rescore until the next save.
- Reports are CSV and Excel only (no PDF export).
- Only the `admin` login exists (no user-management screen). A `reviewer` role is supported and tested, but such users must be added to the database manually for now.
- A Resolved / False Positive decision can be reopened by a reviewer; it is not enforced as final.
- Review notes are free text and are not validated.
- All weights, thresholds and tolerances are demonstration values from an academic prototype and need real-world validation. No confirmed fraud labels exist: model accuracy is "Not yet measurable – confirmed fraud labels are unavailable."
- ML needs at least 30 transactions; rule-based checks always run.
- Joblib models are pickles: only load files written by this app (checksum verified).
