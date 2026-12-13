# ProcureGuard AI – Project Demo Guide

Intelligent AI System for Smart Procurement Fraud Detection. This guide supports a viva or live demonstration. Figures in "Expected output" come from the **fictional** example files (IDs start with `EX-`) with the **default demonstration settings**; they illustrate how the system behaves and are **not** results on real procurement data.

## 1. Project introduction
ProcureGuard AI is a Streamlit web application that stores procurement records in SQLite, checks them with transparent rules and an Isolation Forest anomaly model, converts the findings into explainable 0–100 risk scores and reviewable alerts, analyses suppliers, answers plain-language questions from the database, and exports reports.

## 2. Problem statement
Reviewing invoices and payments by hand misses duplicate invoices, inflated prices, split purchases, shared supplier details and odd payment patterns, and leaves no audit trail. The project provides one tool that finds *suspicious indicators*, explains them, and records what a human reviewer decided.

## 3. Existing system and proposed system
| | Existing (manual / spreadsheets) | Proposed (ProcureGuard AI) |
|---|---|---|
| Checking | person reads rows, relies on memory | 10 automatic rules + anomaly model on every transaction |
| Explanation | none or informal | each finding says why, using the stored evidence |
| Prioritising | by guess | 0–100 risk score and Low / Medium / High category |
| Follow-up | e-mail, no history | alert statuses with notes, reviewer and time (append-only history) |
| Suppliers | separate lists | supplier indicators, comparison, exact-match relationship indicators |
| Questions | write formulas | ask the AI Assistant; answers come from the database |
| Reporting | copy-paste | five downloadable reports that label demo data |

## 4. System architecture
Streamlit pages (`views/`) call services (`services/`, `fraud/`) which use SQLite through `database/db.py`. `app.py` is the only entry point and router. Authentication is separate (`auth/`), reusable UI is in `components/`, and tests are in `tests/`. Flow: **upload → validate → store → detect → score → alert → review → analyse / ask / report.**

## 5. Database
Tables: `users`, `login_sessions`; `suppliers`, `purchase_orders`, `invoices`, `payments`; `transactions` (one per invoice, with score and category); `fraud_alerts`, `transaction_risk`, `alert_review_history`; `detection_runs`, `ml_anomaly_scores`; `import_batches`, `audit_log`, `app_settings`. Eight versioned migrations; startup never deletes data; alerts, review history and the audit log are protected against deletion by database triggers.

## 6. AI fraud detection
* **Rules** (always run): duplicate invoice numbers, high product price, split purchases under the approval limit, shared bank/contact details, repeated round payments, unusual payment timing, unusual frequency, overpayment, purchase-order mismatch, repeated payment amounts.
* **Isolation Forest** (needs ≥ 30 transactions): scores how unusual a transaction is compared with the others, from 15 numeric features. It is *unsupervised*: it needs no fraud labels, and it only says "unusual", never "fraud".
* **Accuracy:** not measurable, because confirmed fraud labels do not exist. The application says so instead of showing a made-up percentage.
* The model file carries a SHA-256 checksum that is verified before loading.

## 7. Risk scoring
Each distinct rule that matched a transaction adds points for its highest severity (High 40, Medium 20, Low 8); an ML flag adds a separate line labelled "unconfirmed" (10); the total is capped at 100. Categories: **0–39 Low, 40–69 Medium, 70–100 High**. All weights and limits are editable in *Detection Settings* and labelled "Initial demonstration value, requires real-world validation". The ₹10,000 approval limit is a placeholder, not a real policy.

## 8. Demonstration sequence (about 15 minutes)
Start: `streamlit run app.py`, sign in with the `.env` credentials.

| Step | Page | Do this | Expected output |
|---|---|---|---|
| 1 | Login | sign in; try a wrong password once | generic error message; correct login opens Overview with an orange **DEMO DATA** banner (fictional demonstration data) |
| 2 | Data Upload | upload the four `fraud_*_example.csv` files in order, clicking Import each time; re-upload one file | imports succeed (8 suppliers, 51 purchase orders, 51 invoices, 50 payments); re-upload is refused as already imported |
| 3 | Overview | open Overview | banner changes to **LIVE DATA**; total invoiced ₹314,425.65; transactions not yet scored |
| 4 | Invoice History | search `EX-F-0036`; look at the duplicate-number section | invoice details with payments; 2 groups of shared invoice numbers (one same supplier, one different suppliers) |
| 5 | Product History | search "Toner" | latest toner price ₹105.40 against ₹61.17 previously, marked Unusual (+72%) |
| 6 | Fraud Alerts → Detection Engine | **Run detection**, then **Save findings as alerts** | rule findings plus ML status (51 transactions ≥ 30, so the model trains); accuracy line reads "Not yet measurable – confirmed fraud labels are unavailable." |
| 7 | Fraud Alerts → Alerts | open the highest-scoring alert; mark **Under Review** with a note | explanation lists only detected indicators; score breakdown; history row appears with your name and time |
| 8 | Detection Settings | change a weight, save, then restore defaults | change is logged; every value is labelled as a demonstration value |
| 9 | Supplier Analysis | Suppliers tab → pick *Example Fraud-Test Supplier 2*; Compare tab; Relationships tab | 5 triggered indicators with evidence; side-by-side comparison; shared phone (Suppliers 5 and 6) and shared bank account and e-mail (Suppliers 7 and 8) shown as *possible connections requiring human verification* |
| 10 | AI Assistant | ask the questions in section 9 | answers cite the records used; page says "Database mode" |
| 11 | Reports | choose each of the five reports; download Excel and CSV | preview with totals; files contain a Summary sheet and a `data_source` column marked "Fictional example (EX- ID)" |
| 12 | Logout | click Logout, then try the browser back button | returns to the login page; pages are not reachable without signing in |

## 9. Sample AI Assistant questions
1. Which invoices have the highest risk scores?
2. Show duplicate invoices.
3. Which suppliers have the most suspicious alerts?
4. Why is invoice EX-F-0036 high risk?
5. Compare the current price of Toner Cartridge with previous prices.
6. Show unusual product price increases.
7. Which transactions are awaiting review?
8. What is the total procurement value?
9. Show recent high-value purchase orders.
10. Compare Example Fraud-Test Supplier 1 and Example Fraud-Test Supplier 2.
11. Which invoices have repeated payment amounts?
12. Summarize the latest suspicious procurement activities.
Also try an unsupported question ("tell me a joke") and an injection attempt (`'; DROP TABLE invoices;--`): both get a polite refusal and nothing changes.

## 10. Expected outputs (fictional data, default settings, after saving detection)
* Total invoiced value ₹314,425.65 across 51 invoices and 8 suppliers.
* 36 stored alerts on 23 transactions; transactions by category: 1 High, 9 Medium, 41 Low; all 36 awaiting review.
* Highest-scoring invoice `EX-F-0036` (Supplier 2), score 76 (High): three invoices each below the approval limit but totalling more, unusual payment timing, the identical amount paid on 3 invoices, and the same supplier invoicing the same amount within 7 days.
* Supplier 2 has the most alerts (12), Supplier 3 next (7).
* Toner Cartridge: unit price +72% against its previous purchase.
* Repeated payment amount indicator on 3 invoices (₹4,300 each).
If you change the settings or the data, these numbers change.

## 11. Known limitations
Single administrator login and no user-management screen; demonstration thresholds with no real-world validation; no accuracy because there are no confirmed fraud labels; unsupervised model flags only unusual records; assistant understands keyword questions only and the optional external AI routing was tested with a simulated service; reports are CSV/Excel only; SQLite and one Streamlit process suit a demonstration, not production; relationship analysis uses exact identifiers only and ownership data is not stored.

## 12. Future enhancements
Real labelled data and measured accuracy (precision / recall) once confirmed cases exist; supervised models alongside Isolation Forest; user management with roles and password reset; PDF reports and scheduled reports; connectors to ERP / accounting systems; richer assistant (conversation memory, more question types, live AI evaluation); PostgreSQL and a multi-user deployment with HTTPS; notifications for new high-risk alerts; multi-currency support.

---

## Viva questions and simple answers
**1. What problem does the project solve?** It helps find suspicious patterns in procurement data (duplicates, inflated prices, split purchases, shared details) that are hard to see by hand, and records how each one was reviewed.

**2. Does it prove fraud?** No. It produces *indicators* for human review. Only an investigation can confirm fraud. The application never labels a transaction as confirmed fraud.

**3. How do rule-based checks differ from machine learning here?** A rule is an explicit condition anyone can read (e.g. same invoice number twice). Machine learning (Isolation Forest) learns what is normal in the data and flags records that look different. They are stored and shown separately.

**4. Why Isolation Forest?** It is unsupervised: it needs no labelled fraud examples, which we do not have. It isolates unusual points quickly by random splits; points isolated in few splits are more anomalous.

**5. Why do you need at least 30 transactions for ML?** With very few records "normal" cannot be learned reliably. Below 30 the ML step is skipped with a message, but the rules still run.

**6. What is the accuracy of your model?** It cannot be measured, because there are no confirmed fraud labels. The application states this instead of inventing a number.

**7. How is the risk score calculated?** Points for each distinct rule matched (High 40, Medium 20, Low 8), plus a separate labelled ML line, capped at 100. 0–39 Low, 40–69 Medium, 70–100 High.

**8. Are the weights and thresholds correct?** They are initial demonstration values for an academic prototype. They are editable and need validation on real data.

**9. How do you explain a score?** Each finding stores its evidence, and the explanation sentences are built only from that evidence, so only indicators actually detected for that invoice appear.

**10. Where is the data stored?** In a SQLite database. Imports are validated first; schema changes use versioned, non-destructive migrations.

**11. How do you stop bad or duplicate uploads?** Files are checked for type, size, rows, required columns, formats, references and duplicates; the same file cannot be imported twice; an import can be undone.

**12. How are passwords protected?** Hashed with bcrypt (salted); the plain password is never stored. Repeated failures lock the account for a few minutes. Credentials live in `.env`, not in the code.

**13. How do you prevent SQL injection?** All queries use bound parameters; user text is never added to SQL. The assistant additionally uses a read-only database connection and only fixed queries.

**14. What does the AI Assistant do, and is a real AI connected?** It maps your question to one of 12 supported types and answers from the database. By default no external AI is connected ("Database mode"). If you add an API key it only helps choose the question type and never sees your data.

**15. Can the assistant make up invoice numbers?** No. It reads values from the database and says so when data is missing; each answer lists the records it used.

**16. How does supplier relationship analysis avoid false accusations?** It links suppliers only when a stored identifier is exactly identical (e.g. the same bank account). Similar names are never used. Results are labelled as possible connections needing human verification.

**17. What happens to alerts after review?** Status changes (Under Review, Resolved, False Positive) are saved with the reviewer, time and a note in an append-only history. Alerts cannot be deleted.

**18. How is demo data kept separate from real data?** Demo data is labelled DEMO DATA everywhere and is shown only when no records are imported (or when you switch to it). The example CSVs use `EX-` IDs, and exported files carry a `data_source` column.

**19. How did you test it?** An automated pytest suite of 298 tests covers authentication, uploads, validation, rules, ML, scoring, alerts, suppliers, the assistant, reports and one end-to-end walkthrough, plus checks in a real browser and in a clean virtual environment.

**20. What are the main limitations and next steps?** No real labelled data, so no measured accuracy; single admin; keyword-based assistant; demonstration thresholds. Next: real data, supervised models, user management, PDF reports and a production database.
