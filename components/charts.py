"""Reusable Plotly chart builders. Each takes a DataFrame and returns a Figure."""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from config.settings import COLORS, RISK_COLORS, RISK_ORDER_ALL

_FONT = "Inter, Segoe UI, Arial, sans-serif"


def _style(fig: go.Figure, height: int = 340) -> go.Figure:
    fig.update_layout(
        template="plotly_white",
        height=height,
        margin=dict(l=10, r=10, t=10, b=10),
        font=dict(family=_FONT, size=12, color=COLORS["navy"]),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        hoverlabel=dict(bgcolor="white", font_size=12),
    )
    return fig


def _empty(msg: str = "No data for the selected filters") -> go.Figure:
    fig = go.Figure()
    fig.add_annotation(text=msg, showarrow=False, font=dict(size=14, color=COLORS["muted"]))
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    return _style(fig)


def _monthly(df: pd.DataFrame, **aggs) -> pd.DataFrame:
    """Aggregate by calendar month, filling empty months with zero."""
    g = df.set_index("date").resample("MS").agg(**aggs).fillna(0)
    g.index.name = "month"
    return g.reset_index()


def risk_distribution_chart(df: pd.DataFrame) -> go.Figure:
    if df.empty:
        return _empty()
    counts = df["risk_category"].value_counts().reindex(RISK_ORDER_ALL).fillna(0)
    counts = counts[counts > 0]
    fig = go.Figure(
        go.Pie(
            labels=counts.index, values=counts.values, hole=0.62, sort=False,
            marker=dict(colors=[RISK_COLORS[k] for k in counts.index], line=dict(color="white", width=2)),
            textinfo="percent", hovertemplate="%{label}: %{value} transactions (%{percent})<extra></extra>",
        )
    )
    fig.add_annotation(text=f"<b>{int(counts.sum()):,}</b><br>transactions", showarrow=False,
                       font=dict(size=15, color=COLORS["navy"]))
    return _style(fig)


def monthly_transactions_chart(df: pd.DataFrame) -> go.Figure:
    if df.empty:
        return _empty()
    m = _monthly(df, count=("transaction_id", "count"), value=("amount", "sum"))
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_bar(x=m["month"], y=m["count"], name="Transactions", marker_color=COLORS["navy"],
                hovertemplate="%{x|%b %Y}: %{y} transactions<extra></extra>")
    fig.add_scatter(x=m["month"], y=m["value"], name="Total value", mode="lines+markers",
                    line=dict(color=COLORS["blue"], width=3),
                    hovertemplate="%{x|%b %Y}: %{y:,.0f}<extra></extra>", secondary_y=True)
    fig.update_yaxes(title_text="Transactions", secondary_y=False, gridcolor="#E6ECF5", rangemode="tozero")
    fig.update_yaxes(title_text="Total value", secondary_y=True, showgrid=False, rangemode="tozero")
    fig.update_xaxes(tickformat="%b %Y")
    return _style(fig)


def supplier_transactions_chart(df: pd.DataFrame, top_n: int = 10) -> go.Figure:
    if df.empty:
        return _empty()
    top = df["supplier_name"].value_counts().head(top_n).index
    t = (df[df["supplier_name"].isin(top)]
         .groupby(["supplier_name", "risk_category"]).size().unstack(fill_value=0)
         .reindex(columns=RISK_ORDER_ALL, fill_value=0))
    t = t.loc[t.sum(axis=1).sort_values().index]          # largest at top
    fig = go.Figure()
    for cat in [c for c in RISK_ORDER_ALL if t[c].sum() > 0]:
        fig.add_bar(y=t.index, x=t[cat], name=cat, orientation="h", marker_color=RISK_COLORS[cat],
                    hovertemplate="%{y}<br>" + cat + ": %{x}<extra></extra>")
    fig.update_layout(barmode="stack")
    fig.update_xaxes(title_text="Transactions", gridcolor="#E6ECF5")
    return _style(fig, height=380)


def suspicious_trend_chart(df: pd.DataFrame) -> go.Figure:
    if df.empty:
        return _empty()
    if df["risk_score"].notna().sum() == 0:
        return _empty("No risk scores yet - scoring arrives in a later phase")
    m = _monthly(
        df,
        high=("risk_category", lambda s: (s == "High").sum()),
        medium=("risk_category", lambda s: (s == "Medium").sum()),
    )
    fig = go.Figure()
    for key, label in (("high", "High risk"), ("medium", "Medium risk")):
        fig.add_scatter(x=m["month"], y=m[key], name=label, mode="lines+markers",
                        line=dict(color=RISK_COLORS[label.split()[0]], width=3),
                        hovertemplate="%{x|%b %Y}: %{y}<extra>" + label + "</extra>")
    fig.update_yaxes(title_text="Suspicious transactions", gridcolor="#E6ECF5", rangemode="tozero")
    fig.update_xaxes(tickformat="%b %Y")
    return _style(fig, height=380)


def category_bar_chart(df: pd.DataFrame, category_col: str, value_col: str, title: str) -> go.Figure:
    """Generic horizontal bar: sum of value_col by category_col (top 12)."""
    if df.empty:
        return _empty()
    g = df.groupby(category_col)[value_col].sum().sort_values().tail(12)
    fig = go.Figure(go.Bar(y=g.index, x=g.values, orientation="h", marker_color=COLORS["blue"],
                           hovertemplate="%{y}: %{x:,.0f}<extra></extra>"))
    fig.update_xaxes(title_text=title, gridcolor="#E6ECF5")
    return _style(fig, height=380)


# ----------------------------------------------------------------------- Phase 4: history charts
LEVEL_COLORS = {"Unusual": RISK_COLORS["High"], "Notable": RISK_COLORS["Medium"],
                "Normal": COLORS["navy"], "First purchase": "#8A99B0"}


def price_history_chart(a: pd.DataFrame) -> go.Figure:
    """Unit price over time for ONE product; unusual purchases are highlighted, dashed line = median."""
    if a.empty:
        return _empty("No purchases")
    a = a.sort_values(["approval_date", "po_id"])
    chg = a["change_pct"].map(lambda v: "first purchase" if pd.isna(v) else f"{v:+.1f}%")
    fig = go.Figure()
    fig.add_scatter(x=a["approval_date"], y=a["unit_price"], mode="lines", showlegend=False, hoverinfo="skip",
                    line=dict(color=COLORS["border"], width=2))
    for level, color in LEVEL_COLORS.items():
        m = a["level"] == level
        if not m.any():
            continue
        sub = a[m]
        fig.add_scatter(
            x=sub["approval_date"], y=sub["unit_price"], mode="markers", name=level,
            marker=dict(size=13, color=color, line=dict(color="white", width=1.5)),
            customdata=list(zip(sub["po_id"], sub["suppliers"], sub["quantity"], chg[m])),
            hovertemplate="%{x|%d %b %Y}<br>Unit price %{y:,.2f}<br>PO %{customdata[0]}<br>%{customdata[1]}"
                          "<br>Qty %{customdata[2]:g}<br>Change %{customdata[3]}<extra>" + level + "</extra>")
    med = float(a["unit_price"].median())
    fig.add_hline(y=med, line_dash="dash", line_color=COLORS["muted"],
                  annotation_text=f"Median {med:,.2f}", annotation_position="top left")
    fig.update_yaxes(title_text="Unit price", gridcolor="#E6ECF5")
    fig.update_xaxes(tickformat="%b %Y")
    return _style(fig, height=380)


def supplier_price_chart(ss: pd.DataFrame) -> go.Figure:
    """Average unit price per supplier for one product, min-max whiskers, diamond = latest price."""
    if ss.empty:
        return _empty("No invoiced purchases yet, so suppliers are unknown")
    ss = ss.sort_values("avg_price")
    fig = go.Figure()
    fig.add_bar(y=ss["supplier_name"], x=ss["avg_price"], orientation="h", name="Average", marker_color=COLORS["blue"],
                error_x=dict(type="data", symmetric=False, array=ss["max_price"] - ss["avg_price"],
                             arrayminus=ss["avg_price"] - ss["min_price"], color=COLORS["navy"]),
                hovertemplate="%{y}<br>Average %{x:,.2f}<extra></extra>")
    fig.add_scatter(y=ss["supplier_name"], x=ss["last_price"], mode="markers", name="Latest",
                    marker=dict(symbol="diamond", size=11, color=RISK_COLORS["High"], line=dict(color="white", width=1)),
                    hovertemplate="%{y}<br>Latest %{x:,.2f}<extra></extra>")
    fig.update_xaxes(title_text="Unit price (bar = average, whisker = min-max)", gridcolor="#E6ECF5")
    return _style(fig, height=380)


def price_change_chart(summary: pd.DataFrame, top_n: int = 10) -> go.Figure:
    """Latest price change per product (largest movements first)."""
    s = summary[summary["latest_change_pct"].notna()].copy()
    if s.empty:
        return _empty("Products need at least two purchases to show price changes")
    s["abs"] = s["latest_change_pct"].abs()
    s = s.sort_values("abs").tail(top_n)
    labels = s.apply(lambda r: r["product"] + (f" ({r['product_id']})" if r["product_id"] else ""), axis=1)
    fig = go.Figure(go.Bar(
        y=labels, x=s["latest_change_pct"], orientation="h",
        marker_color=[LEVEL_COLORS.get(l, COLORS["navy"]) for l in s["level"]],
        hovertemplate="%{y}<br>%{x:+.1f}% vs previous / median<extra></extra>"))
    fig.add_vline(x=0, line_color=COLORS["muted"])
    fig.update_xaxes(title_text="Latest purchase: change in unit price (%)", gridcolor="#E6ECF5")
    return _style(fig, height=max(260, 46 * len(s) + 90))


def invoice_amounts_chart(sup_inv: pd.DataFrame, selected: list[str] | None = None) -> go.Figure:
    """All invoices of one supplier over time; selected ones highlighted, dashed line = average."""
    if sup_inv.empty:
        return _empty("No invoices")
    d = sup_inv.sort_values("invoice_date")
    sel = set(selected or [])
    colors = [COLORS["blue"] if i in sel else "#BCCBE6" for i in d["invoice_id"]]
    fig = go.Figure(go.Bar(
        x=d["invoice_date"], y=d["amount"], marker_color=colors,
        customdata=list(zip(d["invoice_number"], d["invoice_id"], d["payment_status"])),
        hovertemplate="%{x|%d %b %Y}<br>%{customdata[0]} (%{customdata[1]})<br>Amount %{y:,.2f}"
                      "<br>%{customdata[2]}<extra></extra>"))
    avg = float(d["amount"].mean())
    fig.add_hline(y=avg, line_dash="dash", line_color=COLORS["muted"],
                  annotation_text=f"Average {avg:,.2f}", annotation_position="top left")
    fig.update_yaxes(title_text="Invoice amount", gridcolor="#E6ECF5")
    fig.update_xaxes(tickformat="%d %b %Y")
    return _style(fig, height=340)


def rule_counts_chart(findings: pd.DataFrame) -> go.Figure:
    """Rule-based findings per rule, stacked by severity."""
    if findings.empty:
        return _empty("No rule findings")
    t = findings.groupby(["alert_type", "severity"]).size().reset_index(name="n")
    fig = go.Figure()
    for sev in ("High", "Medium", "Low"):
        s = t[t["severity"] == sev]
        fig.add_bar(y=s["alert_type"], x=s["n"], name=sev, orientation="h", marker_color=RISK_COLORS[sev])
    fig.update_layout(barmode="stack", legend=dict(orientation="h", y=1.12), yaxis=dict(autorange="reversed"))
    return _style(fig, 300)


def anomaly_score_chart(ml: pd.DataFrame) -> go.Figure:
    """Distribution of Isolation Forest anomaly scores; flagged transactions in red."""
    if ml.empty:
        return _empty("Model not run")
    fig = go.Figure()
    fig.add_histogram(x=ml.loc[~ml["flagged"], "anomaly_score"], name="Not flagged", marker_color="#BCCBE6", nbinsx=25)
    fig.add_histogram(x=ml.loc[ml["flagged"], "anomaly_score"], name="Flagged for review", marker_color=RISK_COLORS["High"], nbinsx=25)
    fig.update_layout(barmode="overlay", legend=dict(orientation="h", y=1.12),
                      xaxis_title="Anomaly score (higher = more unusual, not a fraud probability)", yaxis_title="Transactions")
    return _style(fig, 300)


# ----------------------------------------------------------------------------- Phase 7: supplier analysis
_PALETTE = ["#0B1F3A", "#2F6FDE", "#E6A23C", "#2E9E6B", "#8A5CF6", "#D9534F", "#17A2B8", "#8A99B0"]
_REL_COLORS = {"Registration number": "#C62828", "Bank account": "#C62828", "Contact e-mail": "#E6A23C", "Contact phone": "#E6A23C",
               "Address": "#2F6FDE", "Contact person": "#8A99B0"}


def supplier_value_chart(t: pd.DataFrame, top_n: int = 10) -> go.Figure:
    """Top suppliers by invoiced value, coloured by supplier indicator category."""
    if t.empty:
        return _empty("No suppliers")
    top = t.sort_values("invoice_value", ascending=False).head(top_n)
    fig = go.Figure()
    for cat in RISK_ORDER_ALL:
        s = top[top["risk_category"] == cat]
        if not s.empty:
            fig.add_bar(y=s["supplier_name"], x=s["invoice_value"], orientation="h", name=cat, marker_color=RISK_COLORS.get(cat, "#8A99B0"))
    fig.update_layout(barmode="stack", yaxis=dict(autorange="reversed"), xaxis_title="Invoiced value")
    return _style(fig, 340)


def supplier_category_chart(t: pd.DataFrame) -> go.Figure:
    if t.empty:
        return _empty("No suppliers")
    c = t["risk_category"].value_counts().reindex(RISK_ORDER_ALL).dropna()
    fig = go.Figure(go.Bar(x=c.index, y=c.values, marker_color=[RISK_COLORS.get(k, "#8A99B0") for k in c.index], text=c.values))
    fig.update_layout(yaxis_title="Suppliers", showlegend=False)
    return _style(fig, 340)


def supplier_compare_chart(num: pd.DataFrame, columns: dict[str, str]) -> go.Figure:
    """Grouped bars: one group per metric, one bar per supplier. ``columns`` maps column -> label (use one scale per chart)."""
    if num.empty:
        return _empty("Select at least two suppliers")
    fig = go.Figure()
    labels = list(columns.values())
    for i, (name, row) in enumerate(num.iterrows()):
        fig.add_bar(x=labels, y=[row[c] for c in columns], name=name, marker_color=_PALETTE[i % len(_PALETTE)])
    fig.update_layout(barmode="group")
    return _style(fig, 340)


def supplier_price_compare_chart(prices: pd.DataFrame) -> go.Figure:
    """Average unit price per supplier for one shared product."""
    if prices.empty:
        return _empty("No product is bought from two or more of the selected suppliers")
    fig = go.Figure(go.Bar(x=prices["supplier_name"], y=prices["avg_unit_price"], marker_color=COLORS["blue"],
                           text=[f"{v:,.2f}" for v in prices["avg_unit_price"]], customdata=prices["purchases"],
                           hovertemplate="%{x}<br>Average unit price %{y:,.2f}<br>%{customdata} purchase order(s)<extra></extra>"))
    fig.update_layout(yaxis_title="Average unit price", showlegend=False)
    return _style(fig, 300)


def supplier_monthly_chart(m: pd.DataFrame) -> go.Figure:
    if m.empty:
        return _empty("No transactions")
    fig = go.Figure()
    for i, (name, g) in enumerate(m.groupby("supplier_name")):
        g = g.sort_values("month")
        fig.add_scatter(x=g["month"], y=g["value"], mode="lines+markers", name=name, line=dict(color=_PALETTE[i % len(_PALETTE)]))
    fig.update_layout(yaxis_title="Transaction value per month")
    return _style(fig, 320)


def relationship_graph(groups: pd.DataFrame) -> go.Figure:
    """Suppliers on a circle; a line joins suppliers that share an identifier (coloured by type). Indicators, not proof."""
    import math
    if groups.empty:
        return _empty("No shared identifiers found")
    ids = sorted({i for g in groups["supplier_ids"] for i in g})
    names = {}
    for ids_, nm in zip(groups["supplier_ids"], groups["supplier_names"]):
        names.update(dict(zip(ids_, nm)))
    pos = {s: (math.cos(2 * math.pi * k / len(ids)), math.sin(2 * math.pi * k / len(ids))) for k, s in enumerate(ids)}
    fig = go.Figure()
    seen = set()
    for r in groups.itertuples():
        members = list(r.supplier_ids)
        for a in range(len(members)):
            for b in range(a + 1, len(members)):
                (x0, y0), (x1, y1) = pos[members[a]], pos[members[b]]
                fig.add_scatter(x=[x0, x1], y=[y0, y1], mode="lines", line=dict(color=_REL_COLORS.get(r.type, "#8A99B0"), width=3 if r.strength == "Strong" else 2),
                                name=r.type, legendgroup=r.type, showlegend=r.type not in seen, hoverinfo="text",
                                text=f"{r.type} ({r.strength}): {names[members[a]]} ↔ {names[members[b]]}")
                seen.add(r.type)
    fig.add_scatter(x=[pos[s][0] for s in ids], y=[pos[s][1] for s in ids], mode="markers+text", text=[names[s] for s in ids],
                    textposition="top center", marker=dict(size=16, color=COLORS["navy"]), showlegend=False, hoverinfo="text")
    fig.update_xaxes(visible=False, range=[-1.6, 1.6])
    fig.update_yaxes(visible=False, range=[-1.4, 1.4])
    return _style(fig, 420)
