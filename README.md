# ProcureGuard AI

**Intelligent AI System for Smart Procurement Fraud Detection** – a final-year academic project built with Python, Streamlit, SQLite, Pandas, Plotly and scikit-learn.

> **Academic prototype.** All thresholds, weights and approval limits are *initial demonstration values that require real-world validation*. The application flags *suspicious indicators for human review*; it never declares anything to be confirmed fraud. No model accuracy is reported because no confirmed fraud labels exist. The example data in `templates/examples/` is **fictional** (IDs start with `EX-`).

## 1. Introduction
ProcureGuard AI helps an administrator import procurement records (suppliers, purchase orders, invoices, payments), explore them, run rule-based and machine-learning checks, review the resulting alerts, analyse suppliers, ask questions in plain language, and export reports.

## 2. Problem statement
Procurement teams handle thousands of invoices and payments. Duplicate invoices, inflated prices, split purchases, shared supplier details and unusual payment patterns are easy to miss when reviewing records by hand, and spreadsheets give no audit trail. There is no single place to see *which* transactions look unusual, *why*, and *what was done about them*.

## 3. Objectives
1. Securely store procurement records with validation and an audit trail.
2. Detect suspicious patterns with transparent rules and an unsupervised anomaly model.
3. Turn findings into explainable 0–100 risk scores and a reviewable alert workflow.
4. Analyse supplier behaviour and possible connections without making unsupported claims.
5. Let users query the stored data in plain language, grounded in the database only.
6. Produce downloadable reports that clearly identify demonstration data.

## 4. Features and modules
| # | Module (sidebar page) | What it does |
|---|---|---|
| 1 | **Admin login** | bcrypt-hashed password, lockout after repeated failures, 8-hour session token that survives a browser refresh, logout revokes it |
| 2 | **Overview** | KPIs, risk distribution, monthly trend, alert-management block, supplier-attention block; DEMO DATA until real records are imported |
| 3 | **Data Upload** | CSV/Excel templates, validation with an issues report, duplicate-import protection, update mode, undo import, import history, stored-data view |
| 4 | **Invoice History** | search/filter invoices, payment status, per-invoice details, same-supplier comparison, duplicate-number detection |
| 5 | **Product History** | price history per product, latest price vs previous and vs median, unusual-change threshold, supplier price comparison |
| 6 | **Fraud Alerts** | *Alerts* (filters, explanation, review workflow, history), *Detection Engine* (10 rules + Isolation Forest), *Detection Settings* (editable, labelled demonstration values) |
| 7 | **Supplier Analysis** | supplier overview, 7 risk indicators, dashboard, comparison, relationship indicators (exact matches only), original risk-mix view |
| 8 | **AI Assistant** | 12 supported question types answered from the database (read-only); optional external AI only to pick the question type |
| 9 | **Reports** | five reports (transaction summary, fraud alert summary, high-risk transactions, supplier analysis, invoice history) as CSV and Excel, plus raw exports |

## 5. Technology stack
Python 3 · Streamlit · SQLite · Pandas / NumPy · Plotly · scikit-learn (Isolation Forest) · joblib · bcrypt · openpyxl · python-dotenv · pytest.

## 6. System architecture
```
app.py  (entry point, router, bootstrap)
 ├─ auth/        login, bcrypt hashing, sessions, persistent cookie token
 ├─ views/       one module per page (overview, data_upload, invoice_history, product_history,
 │               fraud_alerts + alert_management + detection_engine + detection_settings,
 │               supplier_* tabs, ai_assistant, reports, login)
 ├─ components/  reusable UI: navigation, header banners, KPI cards, tables, filters, charts, styles
 ├─ services/    data access and business logic: repository, validation, schemas, history, alerts,
 │               suppliers, supplier_relationships, reports, export, data_provider, assistant/
 ├─ fraud/       detection engine: config, data, rules, features, ml, scoring, explain, review, persist
 ├─ database/    SQLite connection and versioned migrations
 ├─ config/      application settings
 ├─ templates/   blank CSV templates and fictional examples
 └─ tests/       pytest suite (298 tests)
```
Data flow: **Upload → validation → SQLite → detection (rules + ML) → findings → risk score + alerts → review → dashboards, supplier analysis, assistant and reports.** Pages never write SQL from user text; the assistant uses a read-only connection.

## 7. Database overview
SQLite file `data/procureguard.db` (override with `PROCUREGUARD_DB_PATH`). Schema version **8**, managed by versioned, non-destructive migrations in `database/db.py` (tracked with `PRAGMA user_version`; startup never deletes data).

| Table | Purpose |
|---|---|
| `users`, `login_sessions` | admin account (hashed password), session tokens (stored hashed) |
| `suppliers`, `purchase_orders`, `invoices`, `payments` | imported procurement records (`purchase_orders.supplier_id` is optional) |
| `transactions` | one row per invoice, with its risk score and category |
| `fraud_alerts` | one alert per finding (source `rule` or `ml`), status Open / Under Review / Resolved / False Positive / Closed |
| `transaction_risk` | score breakdown and plain-language explanation per transaction |
| `alert_review_history` | append-only review notes and status changes |
| `detection_runs`, `ml_anomaly_scores` | run metadata and per-transaction anomaly scores |
| `import_batches`, `audit_log` | upload history; append-only audit trail (imports, updates, reviews, settings, exports, assistant questions) |
| `app_settings` | saved detection settings |

Migrations: 1 users · 2 procurement tables · 3 updated-row tracking and login sessions · 4 `product_id` · 5 detection columns and tables · 6 `app_settings` · 7 review workflow, `transaction_risk`, delete-protection triggers · 8 optional `purchase_orders.supplier_id`.

## 8. AI and fraud-detection methodology
* **Rule-based checks** (`fraud/rules.py`, always run, any data size): duplicate invoice numbers, high product price, split purchases below the approval limit, shared bank/contact details, repeated round payments, unusual payment timing, unusual transaction frequency, overpayment, purchase-order mismatch, repeated payment amounts.
* **Machine learning** (`fraud/ml.py`): Isolation Forest on 15 numeric features built from the transaction records. It needs **at least 30 transactions**; with fewer, ML is skipped with a message and the rules still run. Models are saved to `models/` with a SHA-256 checksum, scikit-learn version and feature list, all verified before a model is loaded; a mismatch triggers retraining instead of loading.
* **Risk score (0–100)** (`fraud/scoring.py`): points per distinct rule that matched (High 40 / Medium 20 / Low 8), plus a separate, labelled "unconfirmed" ML line (10), capped at 100. Categories **0–39 Low, 40–69 Medium, 70–100 High**. All values are editable under *Detection Settings* and labelled "Initial demonstration value, requires real-world validation".
* **Explanations** (`fraud/explain.py`) are built only from the evidence stored for each finding.
* **Accuracy:** displayed as *"Not yet measurable – confirmed fraud labels are unavailable."* No accuracy, precision or recall is invented or claimed.
* **Supplier analysis** adds 7 indicators (value increase, repeated duplicates, price changes, frequent high-risk transactions, suspicious invoices, payment behaviour, activity change). Relationships are shown only when stored identifiers are **identical**; similar names are never used.

## 9. Installation
Developed and tested on Python 3.13 (3.11 or newer is expected to work).
```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
```

## 10. Environment configuration (`.env`, git-ignored, never commit it)
| Variable | Required | Meaning |
|---|---|---|
| `ADMIN_USERNAME`, `ADMIN_EMAIL`, `ADMIN_PASSWORD` | yes | development admin created on first start (password ≥ 8 characters, stored hashed) |
| `PROCUREGUARD_DB_PATH` | no | database file location |
| `PROCUREGUARD_MODEL_DIR` | no | folder for saved ML models |
| `ASSISTANT_AI_ENABLED`, `ANTHROPIC_API_KEY`, `ASSISTANT_AI_MODEL` | no | optional external AI for question routing. **Off by default**; the assistant works without them |

## 11. Running the application
```bash
streamlit run app.py
```
Open http://localhost:8501 and sign in with the credentials from `.env`. If the admin variables are missing the login page says so.

## 12. Uploading sample data
1. Sidebar → **Data Upload**.
2. Upload in this order: **Suppliers → Purchase Orders → Invoices → Payments**, clicking **Import** after each. Use the fictional files `templates/examples/fraud_suppliers_example.csv`, `fraud_purchase_orders_example.csv`, `fraud_invoices_example.csv`, `fraud_payments_example.csv` (8 suppliers, 51 invoices with planted cases), or your own files built from `templates/*_template.csv`.
3. **Fraud Alerts → Detection Engine → Run detection → Save findings as alerts.**
4. Explore Overview, Supplier Analysis, the AI Assistant and Reports.

Notes: dates are `YYYY-MM-DD` (or slash dates with a day-first/month-first choice); Excel uses the first sheet; files are limited to 20 MB / 50,000 rows; importing the same file twice is blocked; an import can be undone from *Import History*. The optional `supplier_id` column on purchase orders lets orders that are not yet invoiced be counted for a supplier.

## 13. Testing
```bash
python -m pytest -q                       # whole suite (298 tests)
python -m pytest -q tests/test_fraud.py   # one module
```
| File | Covers |
|---|---|
| `test_auth.py` | hashing, login, lockout, sessions |
| `test_dashboard.py` | every page renders, navigation, guards |
| `test_data_import.py`, `test_phase3_fixes.py` | schema, validation, uploads, update/undo, migrations |
| `test_history.py` | invoice and product history |
| `test_fraud.py` | rules, ML, model checksum, settings, persistence |
| `test_alerts.py` | risk scoring, alert workflow, delete protection |
| `test_suppliers.py` | supplier analysis, relationships, privacy |
| `test_assistant.py` | assistant answers, read-only access, SQL-injection, AI fallback |
| `test_reports.py` | report contents, Excel/CSV files, demo labelling |
| `test_integration.py` | login → upload → detection → review → suppliers → assistant → reports → logout |

Tests use temporary databases and model folders (`tests/conftest.py`); they never touch your data.

## 14. Security summary
bcrypt password hashing with per-password salt · lockout after repeated failures · session tokens stored hashed, 8-hour expiry, revoked on logout · credentials only in `.env` · API key only in `.env`, never displayed or logged · upload size/row/type/text-length validation · parameterised SQL (identifiers come from internal schemas, never from user text) · read-only assistant connection · formula-injection protection in CSV/Excel exports · HTML escaping for rendered text, Markdown escaping in assistant answers · model files verified by checksum before loading · delete-protection triggers on alerts, review history and audit log · contact/bank details masked and excluded from reports and the assistant.

## 15. Known limitations
* Single administrator login; a `reviewer` role is supported but such users must currently be added to the database manually (no user-management screen).
* All thresholds, weights, the ₹10,000 approval limit and risk categories are demonstration values with no real-world validation; no accuracy is measured.
* Isolation Forest is unsupervised and needs ≥ 30 transactions; it flags unusual records, not fraud. Joblib models are pickles: only load models written by this application (checksum-verified).
* Detection results are produced when you run and save detection; changing settings does not re-score until the next save.
* Keyword-based assistant: unusual wording may not be recognised; no conversation memory; the optional external AI routing has only been tested with a simulated service.
* Reports are CSV and Excel only (no PDF). The supplier, invoice and assistant features use imported data only (demo data has no supplier or invoice records).
* Relationship analysis uses exact identifier matches only; ownership data is not stored.
* SQLite and a single-process Streamlit server are suited to a demonstration, not to a production multi-user deployment.
* Cookie-based login persistence needs HTTPS in any shared deployment.

See `PROJECT_PROGRESS.md` for the phase-by-phase history and `PROJECT_DEMO_GUIDE.md` for the demonstration script and viva questions.
