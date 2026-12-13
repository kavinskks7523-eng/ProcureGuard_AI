"""Declarative description of each uploadable dataset.

This is the single source of truth for: required columns, data types,
validation rules, the downloadable templates and the on-screen help.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

import pandas as pd


@dataclass(frozen=True)
class Col:
    name: str
    kind: str                      # text | number | date | email | phone | bank | enum
    required: bool = False         # blank value -> error (row rejected)
    warn_blank: bool = False       # blank value -> warning (row still imported)
    positive: bool = False         # numbers must be > 0
    allowed: tuple[str, ...] = ()  # for kind == "enum" (case-insensitive)
    enum_aliases: dict = field(default_factory=dict)
    aliases: tuple[str, ...] = ()  # accepted alternative header names
    desc: str = ""
    example: str = ""


@dataclass(frozen=True)
class Dataset:
    key: str
    label: str
    table: str
    pk: str
    description: str
    columns: tuple[Col, ...]

    @property
    def names(self) -> list[str]:
        return [c.name for c in self.columns]


SUPPLIERS = Dataset(
    key="suppliers", label="Suppliers", table="suppliers", pk="supplier_id",
    description="Vendor master data. Upload this first.",
    columns=(
        Col("supplier_id", "text", required=True, desc="Unique supplier ID", example="EX-SUP-001"),
        Col("supplier_name", "text", required=True, desc="Registered supplier name", example="Example Supplier One Ltd"),
        Col("registration_number", "text", warn_blank=True, aliases=("registration", "reg_no", "registration_no"),
            desc="Company registration / tax number", example="REG-EXAMPLE-001"),
        Col("address", "text", warn_blank=True, desc="Registered address", example="1 Example Street, Sampletown"),
        Col("bank_name", "text", warn_blank=True, desc="Bank name", example="Example Bank"),
        Col("bank_account_number", "bank", warn_blank=True, aliases=("bank_account", "account_number", "account_no"),
            desc="Account number / IBAN (6-34 letters or digits)", example="EXBANK0000000001"),
        Col("bank_code", "text", aliases=("ifsc", "swift", "routing_number", "sort_code", "bank_ifsc_swift"),
            desc="IFSC / SWIFT / routing code (optional)", example="EXB0000001"),
        Col("contact_person", "text", warn_blank=True, aliases=("contact_name",), desc="Contact person", example="Example Contact"),
        Col("contact_email", "email", warn_blank=True, aliases=("email",), desc="Contact e-mail", example="accounts@example-supplier-one.example"),
        Col("contact_phone", "phone", warn_blank=True, aliases=("phone", "phone_number"),
            desc="Contact phone (7-15 digits)", example="+1 555 010 0101"),
    ),
)

PURCHASE_ORDERS = Dataset(
    key="purchase_orders", label="Purchase Orders", table="purchase_orders", pk="po_id",
    description="Approved purchase orders.",
    columns=(
        Col("po_id", "text", required=True, desc="Unique purchase order ID", example="EX-PO-001"),
        Col("product", "text", required=True, desc="Product / item description", example="Example Copier Paper"),
        Col("quantity", "number", required=True, positive=True, desc="Quantity ordered (> 0)", example="100"),
        Col("unit_price", "number", required=True, positive=True, aliases=("price", "unit_cost"),
            desc="Price per unit (> 0)", example="6.50"),
        Col("department", "text", required=True, desc="Requesting department", example="Operations"),
        Col("approval_date", "date", required=True, aliases=("approved_date", "po_date"),
            desc="Date the PO was approved", example="2026-01-15"),
        Col("category", "text", aliases=("product_category",),
            desc="Optional product category (defaults to Uncategorised)", example="Office Supplies"),
        Col("product_id", "text", aliases=("sku", "item_id", "item_code", "product_code"),
            desc="Optional product ID / SKU. Groups repeat purchases in Product History", example="EX-PROD-001"),
        Col("supplier_id", "text", aliases=("vendor_id",),
            desc="Optional supplier ID (must exist in Suppliers). Lets Supplier Analysis count orders not yet invoiced", example="EX-SUP-001"),
    ),
)

INVOICES = Dataset(
    key="invoices", label="Invoices", table="invoices", pk="invoice_id",
    description="Supplier invoices. Suppliers and purchase orders must be imported first.",
    columns=(
        Col("invoice_id", "text", required=True, desc="Unique internal invoice ID", example="EX-INV-001"),
        Col("invoice_number", "text", required=True, aliases=("invoice_no", "invoice_num"),
            desc="Invoice number printed by the supplier", example="EX-2026-0001"),
        Col("supplier_id", "text", required=True, desc="Must exist in Suppliers", example="EX-SUP-001"),
        Col("invoice_date", "date", required=True, desc="Invoice date", example="2026-02-01"),
        Col("amount", "number", required=True, positive=True, aliases=("invoice_amount", "total"),
            desc="Invoice total (> 0)", example="650.00"),
        Col("po_id", "text", required=True, desc="Must exist in Purchase Orders", example="EX-PO-001"),
    ),
)

PAYMENTS = Dataset(
    key="payments", label="Payments", table="payments", pk="payment_id",
    description="Payments made against invoices. Invoices must be imported first.",
    columns=(
        Col("payment_id", "text", required=True, desc="Unique payment ID", example="EX-PAY-001"),
        Col("invoice_id", "text", required=True, desc="Must exist in Invoices", example="EX-INV-001"),
        Col("payment_date", "date", required=True, desc="Payment date", example="2026-02-20"),
        Col("amount", "number", required=True, positive=True, aliases=("payment_amount",),
            desc="Amount paid (> 0)", example="650.00"),
        Col("payment_status", "enum", required=True, aliases=("status",),
            allowed=("Completed", "Pending", "Failed", "Cancelled", "Reversed"),
            enum_aliases={"paid": "Completed", "complete": "Completed", "success": "Completed"},
            desc="Completed, Pending, Failed, Cancelled or Reversed", example="Completed"),
    ),
)

DATASETS: dict[str, Dataset] = {d.key: d for d in (SUPPLIERS, PURCHASE_ORDERS, INVOICES, PAYMENTS)}
IMPORT_ORDER = ["suppliers", "purchase_orders", "invoices", "payments"]

DATE_FORMATS_HELP = "YYYY-MM-DD (recommended) or DD/MM/YYYY"


def normalise_header(h: str) -> str:
    """'PO ID ' -> 'po_id', 'Unit-Price' -> 'unit_price'."""
    h = str(h).replace("﻿", "").strip().lower()
    h = re.sub(r"[^a-z0-9]+", "_", h)
    return h.strip("_")


def header_map(ds: Dataset) -> dict[str, str]:
    """normalised header -> canonical column name (includes aliases)."""
    m: dict[str, str] = {}
    for c in ds.columns:
        m[c.name] = c.name
        for a in c.aliases:
            m[normalise_header(a)] = c.name
    return m


def template_df(ds: Dataset, with_example: bool = False) -> pd.DataFrame:
    return pd.DataFrame(columns=ds.names)


def template_csv(ds: Dataset) -> str:
    """Header-only CSV template."""
    buf = io.StringIO()
    template_df(ds).to_csv(buf, index=False)
    return buf.getvalue()


def columns_help(ds: Dataset) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "Column": c.name,
                "Type": {"text": "Text", "number": "Number", "date": "Date", "email": "E-mail",
                         "phone": "Phone", "bank": "Account no.", "enum": "Choice"}[c.kind],
                "Required": "Yes" if c.required else "No",
                "Description": c.desc,
                "Example": c.example,
            }
            for c in ds.columns
        ]
    )
