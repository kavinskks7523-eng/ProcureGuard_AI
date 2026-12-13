"""Read uploaded CSV/Excel files and validate them. Pure functions: no database or
Streamlit access (the database state is passed in via `Lookups`), so everything
here is unit-testable."""
from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime

import pandas as pd

from config.settings import MAX_UPLOAD_MB, MAX_UPLOAD_ROWS
from services.schemas import DATASETS, Col, Dataset, header_map, normalise_header

ERROR, WARNING = "Error", "Warning"

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_BANK = re.compile(r"^[A-Z0-9]{6,34}$")
_PHONE_CHARS = re.compile(r"^[0-9+\-().\s]+$")
_ISO_FORMATS = ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S")
_DAY_FIRST = ("%d/%m/%Y", "%d-%m-%Y")
_MONTH_FIRST = ("%m/%d/%Y", "%m-%d-%Y")
_CURRENCY = re.compile(r"^[\$₹€£]\s*")
_MAX_TEXT = 255


@dataclass
class Lookups:
    """Snapshot of what is already in the database."""
    existing_ids: set = field(default_factory=set)        # primary keys of the dataset being imported
    suppliers: set = field(default_factory=set)
    purchase_orders: set = field(default_factory=set)
    invoices: set = field(default_factory=set)
    invoice_keys: dict = field(default_factory=dict)      # (supplier_id, invoice_number.casefold()) -> invoice_id
    invoice_amounts: dict = field(default_factory=dict)   # invoice_id -> amount (payments overpayment check)
    paid_totals: dict = field(default_factory=dict)       # invoice_id -> sum of Completed payments already stored
    existing_rows: dict = field(default_factory=dict)     # pk -> {column: value}; only loaded for update mode


@dataclass
class ValidationResult:
    dataset: str
    total_rows: int = 0
    clean: pd.DataFrame = field(default_factory=pd.DataFrame)       # valid NEW rows, typed
    duplicates: pd.DataFrame = field(default_factory=pd.DataFrame)  # valid rows already in DB (skipped)
    updates: pd.DataFrame = field(default_factory=pd.DataFrame)     # update mode: records that will change (preview)
    update_ops: list = field(default_factory=list)                  # [(pk, {col: new}, {col: old})]
    issues: pd.DataFrame = field(default_factory=pd.DataFrame)      # Row, Column, Severity, Issue, Value
    file_errors: list = field(default_factory=list)                 # blocking problems with the file itself
    notes: list = field(default_factory=list)                       # non-blocking file notes
    invalid_rows: int = 0

    @property
    def valid_count(self) -> int:
        return len(self.clean)

    @property
    def update_count(self) -> int:
        return len(self.update_ops)

    @property
    def duplicate_count(self) -> int:
        return len(self.duplicates)

    @property
    def error_count(self) -> int:
        return int((self.issues["Severity"] == ERROR).sum()) if len(self.issues) else 0

    @property
    def warning_count(self) -> int:
        return int((self.issues["Severity"] == WARNING).sum()) if len(self.issues) else 0

    @property
    def can_import(self) -> bool:
        return not self.file_errors and (self.valid_count > 0 or self.update_count > 0)


# --------------------------------------------------------------------------- reading
def read_upload(filename: str, data: bytes) -> tuple[pd.DataFrame | None, list[str]]:
    """Parse a CSV / XLSX file into an all-text DataFrame. Returns (df, errors)."""
    name = (filename or "").lower()
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        return None, [f"File is larger than {MAX_UPLOAD_MB} MB."]
    if not data.strip():
        return None, ["The file is empty."]
    try:
        if name.endswith(".csv"):
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("cp1252", errors="replace")
            try:
                df = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False, sep=None, engine="python")
            except pd.errors.ParserError:
                df = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False)
        elif name.endswith(".xlsx"):
            df = pd.read_excel(io.BytesIO(data), dtype=str, keep_default_na=False, engine="openpyxl")
        elif name.endswith(".xls"):
            return None, ["Legacy .xls files are not supported. Save the file as .xlsx or .csv and try again."]
        else:
            return None, ["Unsupported file type. Upload a .csv or .xlsx file."]
    except Exception as exc:  # corrupt zip, bad encoding, no columns ...
        return None, [f"Could not read the file ({type(exc).__name__}). Check that it is a valid CSV/XLSX."]

    df = df.apply(lambda s: s.astype(str).str.strip())
    df = df.loc[:, [c for c in df.columns if not str(c).startswith("Unnamed:") or df[c].ne("").any()]]
    df = df[df.ne("").any(axis=1)]          # drop completely blank rows (original index kept for row numbers)
    if df.empty:
        return None, ["The file has a header but no data rows."]
    if len(df) > MAX_UPLOAD_ROWS:
        return None, [f"The file has {len(df):,} rows; the limit is {MAX_UPLOAD_ROWS:,} per upload."]
    return df, []


# --------------------------------------------------------------------------- cell parsers
def _parse_number(raw: str, col: Col):
    s = _CURRENCY.sub("", raw).replace(",", "").replace(" ", "")
    try:
        v = float(s)
    except ValueError:
        return None, "Not a valid number"
    if not math.isfinite(v):
        return None, "Not a valid number"
    if col.positive and v <= 0:
        return None, "Must be greater than 0"
    if abs(v) >= 1e12:
        return None, "Number is unreasonably large"
    return round(v, 4), None


def _parse_date(raw: str, col: Col, day_first: bool = True):
    for fmt in _ISO_FORMATS + (_DAY_FIRST if day_first else _MONTH_FIRST):
        try:
            d = datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
        if not (1990 <= d.year <= date.today().year + 1):
            return None, f"Date {d.isoformat()} is outside the plausible range"
        return d.isoformat(), None
    return None, "Invalid date (use YYYY-MM-DD or " + ("DD/MM/YYYY" if day_first else "MM/DD/YYYY") + ")"


def _parse_cell(raw: str, col: Col, day_first: bool = True):
    if col.kind == "number":
        return _parse_number(raw, col)
    if col.kind == "date":
        return _parse_date(raw, col, day_first)
    if len(raw) > _MAX_TEXT:
        return None, f"Text longer than {_MAX_TEXT} characters"
    if col.kind == "email":
        return (raw.lower(), None) if _EMAIL.match(raw) else (None, "Invalid e-mail address")
    if col.kind == "phone":
        digits = re.sub(r"\D", "", raw)
        if _PHONE_CHARS.match(raw) and 7 <= len(digits) <= 15:
            return raw, None
        return None, "Invalid phone number (7-15 digits)"
    if col.kind == "bank":
        s = re.sub(r"[\s\-]", "", raw).upper()
        return (s, None) if _BANK.match(s) else (None, "Invalid account number (6-34 letters/digits)")
    if col.kind == "enum":
        key = raw.strip().casefold()
        for a in col.allowed:
            if a.casefold() == key:
                return a, None
        if key in col.enum_aliases:
            return col.enum_aliases[key], None
        return None, f"Must be one of: {', '.join(col.allowed)}"
    return raw, None


# --------------------------------------------------------------------------- validation
def _same(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 1e-9
    return str(a) == str(b)


def validate(dataset_key: str, raw: pd.DataFrame, lookups: Lookups | None = None, *,
             update_existing: bool = False, day_first: bool = True) -> ValidationResult:
    """Validate an uploaded frame.

    update_existing=False: rows whose ID already exists are skipped.
    update_existing=True : such rows become updates, but only for columns present in the
                           file with a non-blank value (a blank cell never erases stored data).
    day_first: how dd/mm vs mm/dd slash dates are read (ISO dates are always unambiguous).
    """
    ds: Dataset = DATASETS[dataset_key]
    lookups = lookups or Lookups()
    res = ValidationResult(dataset=dataset_key, total_rows=len(raw))

    # ---- columns
    hmap = header_map(ds)
    rename, seen_targets, ignored = {}, {}, []
    for original in raw.columns:
        target = hmap.get(normalise_header(original))
        if target is None:
            ignored.append(str(original))
        elif target in seen_targets:
            res.file_errors.append(f"Column '{target}' appears twice ('{seen_targets[target]}' and '{original}').")
        else:
            rename[original] = target
            seen_targets[target] = original
    # In update mode a file may carry just the ID plus the columns to change; new records still need all required ones.
    must_have = [c.name for c in ds.columns if c.required and (not update_existing or c.name == ds.pk)]
    missing = [c.name for c in must_have if False] or [n for n in must_have if n not in seen_targets]
    if missing:
        res.file_errors.append(
            f"Missing required column(s): {', '.join(missing)}. "
            f"Columns found: {', '.join(map(str, raw.columns))}."
        )
    if res.file_errors:
        return res
    if ignored:
        res.notes.append(f"Ignored unrecognised column(s): {', '.join(ignored)}.")
    absent_required = [c.name for c in ds.columns if c.required and c.name not in seen_targets]
    if absent_required:
        res.notes.append(f"Columns not in file will be left unchanged: {', '.join(absent_required)}. "
                         "Rows for NEW records are rejected without them.")
    absent_optional = [c.name for c in ds.columns if not c.required and c.name not in seen_targets]
    if absent_optional:
        res.notes.append(f"Optional column(s) not in file ({'left unchanged' if update_existing else 'left blank'}): "
                         f"{', '.join(absent_optional)}.")

    df = raw.rename(columns=rename)
    records = df.to_dict("records")
    index = list(df.index)

    issues: list[dict] = []
    good: list[dict] = []
    dups: list[dict] = []
    upd_view: list[dict] = []
    upd_ops: list[tuple] = []
    file_paid: dict[str, float] = {}
    invalid = 0
    first_seen_pk: dict[str, int] = {}
    first_seen_key: dict[tuple, int] = {}

    def add(row_no: int, col: str, sev: str, msg: str, value: str = ""):
        issues.append({"Row": row_no, "Column": col, "Severity": sev, "Issue": msg, "Value": value})

    for idx, rec in zip(index, records):
        row_no = int(idx) + 2                       # spreadsheet row (header = row 1)
        vals: dict = {}
        errors = 0
        blank_warnings: list[tuple[str]] = []
        for col in ds.columns:
            if col.name not in seen_targets:
                vals[col.name] = None
                continue
            raw_val = rec.get(col.name, "")
            if raw_val == "":
                if col.required:
                    add(row_no, col.name, ERROR, "Missing required value")
                    errors += 1
                elif col.warn_blank:
                    blank_warnings.append((col.name,))
                vals[col.name] = None
                continue
            val, err = _parse_cell(raw_val, col, day_first)
            if err:
                add(row_no, col.name, ERROR, err, raw_val)
                errors += 1
            vals[col.name] = val
        pk = vals[ds.pk]
        exists = pk is not None and pk in lookups.existing_ids
        if not (exists and update_existing):          # in update mode a blank cell just means "leave unchanged"
            for (cname,) in blank_warnings:
                add(row_no, cname, WARNING, "Missing value")
        if errors:
            invalid += 1
            continue

        if exists and not update_existing:                     # same record already stored -> skip quietly
            dups.append(vals)
            continue
        if not exists and absent_required:
            add(row_no, absent_required[0], ERROR,
                f"New record needs the column(s): {', '.join(absent_required)}", pk)
            invalid += 1
            continue
        if pk in first_seen_pk:
            add(row_no, ds.pk, ERROR, f"Duplicate ID within file (first seen on row {first_seen_pk[pk]})", pk)
            invalid += 1
            continue

        # Checks run on the *effective* record: stored values overlaid with what the file provides.
        old_row = lookups.existing_rows.get(pk, {}) if exists else {}
        merged = {**old_row, **{k: v for k, v in vals.items() if v is not None}} if exists else vals
        cross = _cross_check(dataset_key, merged, lookups, first_seen_key)
        if cross:
            for col_name, msg, value in cross:
                add(row_no, col_name, ERROR, msg, value)
            invalid += 1
            continue

        first_seen_pk[pk] = row_no
        if dataset_key == "payments":
            _check_overpayment(merged, pk, exists, lookups, file_paid, row_no, add)

        if exists:                                             # update mode: diff against the stored record
            if dataset_key == "purchase_orders" and not vals.get("category"):
                vals["category"] = None                        # blank never overwrites
            new, old = {}, {}
            for c in ds.columns:
                if c.name == ds.pk or c.name not in seen_targets or vals.get(c.name) is None:
                    continue
                if not _same(vals[c.name], old_row.get(c.name)):
                    new[c.name], old[c.name] = vals[c.name], old_row.get(c.name)
            if new:
                upd_ops.append((pk, new, old))
                shown = lambda c, v: (v if c != "bank_account_number" or v is None else "•••" + str(v)[-4:])
                upd_view.append({ds.pk: pk, "Changed fields": ", ".join(new),
                                 "Before → After": "; ".join(f"{c}: {shown(c, old[c])} → {shown(c, new[c])}" for c in new)})
            else:
                dups.append(vals)                              # identical to what is stored
            continue

        if dataset_key == "invoices":
            first_seen_key[(merged["supplier_id"], merged["invoice_number"].casefold())] = row_no
        if dataset_key == "purchase_orders" and not vals.get("category"):
            vals["category"] = "Uncategorised"
        good.append(vals)

    res.clean = pd.DataFrame(good, columns=ds.names)
    res.duplicates = pd.DataFrame(dups, columns=ds.names)
    res.updates = pd.DataFrame(upd_view, columns=[ds.pk, "Changed fields", "Before → After"])
    res.update_ops = upd_ops
    res.invalid_rows = invalid
    res.issues = pd.DataFrame(issues, columns=["Row", "Column", "Severity", "Issue", "Value"])
    if len(res.issues):
        res.issues = res.issues.sort_values(["Row", "Column"], kind="stable").reset_index(drop=True)
    return res


def _cross_check(key: str, v: dict, lk: Lookups, seen_keys: dict) -> list[tuple[str, str, str]]:
    """Referential and natural-key checks. Returns [(column, message, value)]."""
    out: list[tuple[str, str, str]] = []
    if key == "invoices":
        if v["supplier_id"] not in lk.suppliers:
            out.append(("supplier_id", "Supplier not found - import Suppliers first", v["supplier_id"]))
        if v["po_id"] not in lk.purchase_orders:
            out.append(("po_id", "Purchase order not found - import Purchase Orders first", v["po_id"]))
        nk = (v["supplier_id"], v["invoice_number"].casefold())
        if nk in lk.invoice_keys and lk.invoice_keys[nk] != v["invoice_id"]:
            out.append(("invoice_number",
                        f"Possible duplicate invoice: this supplier already has this number (invoice ID {lk.invoice_keys[nk]})",
                        v["invoice_number"]))
        elif nk in seen_keys:
            out.append(("invoice_number",
                        f"Possible duplicate invoice: same supplier and number as row {seen_keys[nk]}",
                        v["invoice_number"]))
    elif key == "purchase_orders":
        sid = v.get("supplier_id")
        if sid not in (None, "") and sid not in lk.suppliers:
            out.append(("supplier_id", "Supplier not found - import Suppliers first", sid))
    elif key == "payments":
        if v["invoice_id"] not in lk.invoices:
            out.append(("invoice_id", "Invoice not found - import Invoices first", v["invoice_id"]))
    return out


def _check_overpayment(v: dict, pk: str, exists: bool, lk: Lookups, file_paid: dict, row_no: int, add) -> None:
    """Warning (not an error): completed payments for an invoice would exceed its amount."""
    if v["payment_status"] != "Completed":
        return
    inv = v["invoice_id"]
    amount = lk.invoice_amounts.get(inv)
    if amount is None:
        return
    base = lk.paid_totals.get(inv, 0.0)
    if exists:                                                  # an update replaces the stored payment
        old = lk.existing_rows.get(pk, {})
        if old.get("payment_status") == "Completed" and old.get("invoice_id") == inv:
            base -= float(old.get("amount") or 0)
    total = base + file_paid.get(inv, 0.0) + v["amount"]
    file_paid[inv] = file_paid.get(inv, 0.0) + v["amount"]
    if total > amount + 0.005:
        add(row_no, "amount", WARNING,
            f"Completed payments for this invoice would total {total:,.2f}, more than the invoice amount {amount:,.2f}",
            str(v["amount"]))
