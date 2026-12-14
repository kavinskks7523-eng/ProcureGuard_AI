
import os
import streamlit as st

for key in ("ADMIN_USERNAME", "ADMIN_EMAIL", "ADMIN_PASSWORD"):
    if key in st.secrets:
        os.environ[key] = str(st.secrets[key])
"""ProcureGuard AI - application entry point and router."""
import streamlit as st

from config.settings import APP_NAME

st.set_page_config(page_title=APP_NAME, page_icon="🛡️", layout="wide", initial_sidebar_state="expanded")

from auth import is_authenticated  # noqa: E402
from auth.persistent import clear_stale_cookie, restore_from_cookie, write_pending_cookie  # noqa: E402
from auth.service import seed_admin  # noqa: E402
from components.navigation import render_sidebar  # noqa: E402
from components.styles import apply_theme  # noqa: E402
from views.ai_assistant import render_ai_assistant  # noqa: E402
from views.data_upload import render_data_upload  # noqa: E402
from views.fraud_alerts import render_fraud_alerts  # noqa: E402
from views.invoice_history import render_invoice_history  # noqa: E402
from views.overview import render_overview  # noqa: E402
from views.product_history import render_product_history  # noqa: E402
from views.reports import render_reports  # noqa: E402
from views.supplier_analysis import render_supplier_analysis  # noqa: E402
from views.login import render_login  # noqa: E402

# Page registry: key -> render function. Extend in later phases.
ROUTES = {
    "overview": render_overview,
    "fraud_alerts": render_fraud_alerts,
    "invoice_history": render_invoice_history,
    "product_history": render_product_history,
    "supplier_analysis": render_supplier_analysis,
    "ai_assistant": render_ai_assistant,
    "reports": render_reports,
    "data_upload": render_data_upload,
}


@st.cache_resource
def _bootstrap() -> str:
    """Create DB tables and seed the dev admin once per server process."""
    return seed_admin()


def main() -> None:
    status = _bootstrap()
    if not is_authenticated():
        restore_from_cookie()          # stay signed in after a browser refresh
    if not is_authenticated():
        clear_stale_cookie()
        apply_theme(hide_sidebar=True)
        if status in ("missing-env", "weak-password"):
            st.error(
                "Admin account is not configured. Copy `.env.example` to `.env`, "
                "set ADMIN_USERNAME, ADMIN_EMAIL and ADMIN_PASSWORD (min 8 chars), then restart."
            )
        render_login()
        return

    apply_theme()
    write_pending_cookie()
    page_key = render_sidebar()
    ROUTES[page_key]()


main()
