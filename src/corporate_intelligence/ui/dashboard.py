"""Interactive research views backed by local financial statements."""

import logging
import os
from base64 import b64encode
from html import escape
from pathlib import Path

import pandas as pd
import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from ..analytics.comparison import build_series
from ..database.dashboard import directory, observations
from ..database.schema import initialize
from .comparison import render_comparison
from .forecast import render_forecast
from .presentation import BLUE, MARGINS, TEAL, chart, label, show_number, table
from .valuation import render_valuation

LOG = logging.getLogger(__name__)
PAGES = [
    "Company Overview",
    "Income Statement",
    "Balance Sheet",
    "Cash Flow Statement",
    "Financial Ratios",
    "Historical Performance",
    "Peer Comparison",
    "Valuation",
    "Forecasting",
]
CORE = ["revenue", "net_income", "operating_income", "net_profit_margin"]
STATEMENTS = {
    "Income Statement": [
        "revenue",
        "cost_of_revenue",
        "gross_profit",
        "operating_expenses",
        "research_development",
        "selling_general_admin",
        "sales_marketing",
        "general_admin",
        "operating_income",
        "interest_expense",
        "income_tax",
        "net_income",
    ],
    "Balance Sheet": [
        "cash",
        "short_term_investments",
        "receivables",
        "current_assets",
        "assets",
        "current_liabilities",
        "liabilities",
        "current_debt",
        "commercial_paper",
        "short_term_borrowings",
        "long_term_debt_current",
        "long_term_debt_noncurrent",
        "long_term_debt",
        "debt",
        "equity",
    ],
    "Cash Flow Statement": [
        "operating_cash_flow",
        "depreciation_amortization",
        "capital_expenditures",
        "free_cash_flow",
    ],
}


def _cards(df: pd.DataFrame, full: pd.DataFrame) -> None:
    """Show latest values with comparable year-over-year movements."""
    latest = df.iloc[-1]
    before = full[full.label == latest.label[:-4] + str(int(latest.label[-4:]) - 1)]
    prior = (
        before.iloc[0]
        if len(before) == 1 and 350 <= (latest.name - before.index[0]).days <= 380
        else {}
    )
    cards = []
    for i, key in enumerate(CORE):
        value = latest.get(key)
        old = prior.get(key)
        change = None
        if pd.notna(value) and pd.notna(old):
            if key == "net_profit_margin":
                change = (value - old) * 100
            elif old > 0:
                change = (value / old - 1) * 100
        delta = "YoY unavailable"
        if change is not None:
            color = "#45DCAC" if change > 0 else "#FF8792" if change < 0 else "#AABACE"
            unit = " pp" if key == "net_profit_margin" else "%"
            delta = f'<span style="color:{color}">{change:+.2f}{unit}</span> YoY'
        spark = ""
        if key in df and len(df) > 1 and df[key].notna().all():
            s = df[key]
            scale = 24 / (s.max() - s.min() or 1)
            points = " ".join(
                f"{j * 96 / (len(s) - 1):.1f},{27 - scale * (v - s.min()):.1f}"
                for j, v in enumerate(s)
            )
            svg = (
                f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-2 0 101 31">'
                f'<polyline fill="none" stroke="{[BLUE, TEAL][i % 2]}" '
                f'stroke-width="2.5" points="{points}"/></svg>'
            )
            encoded = b64encode(svg.encode()).decode()
            spark = f'<img alt="" src="data:image/svg+xml;base64,{encoded}">'
        cards.append(
            f'<div class="kpi"><div class="muted">{label(key)}</div>'
            f"<b>{show_number(value, key, True)}</b>{spark}<small>{delta}</small></div>"
        )
    st.html('<div class="cards">' + "".join(cards) + "</div>")


def _panel(df: pd.DataFrame, title: str, keys: list[str], bars: bool = False) -> None:
    """Present a responsive plot and disclose absent series."""
    with st.container(key="panel_" + keys[0] + "_" + str(bars)):
        st.subheader(title, anchor=False)
        figure = chart(df, keys, bars=bars)
        if figure.data:
            st.plotly_chart(
                figure, theme=None, config={"displaylogo": False, "scrollZoom": False}, key=title
            )
            missing = [label(k) for k in keys if k not in df or df[k].isna().all()]
            if missing:
                st.caption("Unavailable · " + ", ".join(missing))
        else:
            st.info("No reported inputs for this chart in the selected range.")


def _views(page: str, df: pd.DataFrame, ratios: list[str]) -> None:
    """Render only the requested view."""
    left, right = st.columns(2)
    if page == PAGES[0]:
        with left:
            _panel(df, "Revenue & earnings", ["revenue", "operating_income", "net_income"], True)
        with right:
            _panel(df, "Profit margins", MARGINS)
        keys = CORE + ["free_cash_flow", "assets", "equity"]
    elif page == PAGES[1]:
        breakdown = df.reindex(
            columns=["label", "revenue", "cost_of_revenue", "operating_income"]
        ).copy()
        breakdown["implied_expenses"] = (
            breakdown.revenue - breakdown.cost_of_revenue - breakdown.operating_income
        )
        with left:
            _panel(
                breakdown,
                "Revenue breakdown",
                ["cost_of_revenue", "implied_expenses", "operating_income"],
                True,
            )
            st.caption("Other operating costs = revenue − cost of revenue − operating income.")
        with right:
            categories = ["research_development", "sales_marketing", "general_admin"]
            if "selling_general_admin" in df and df.selling_general_admin.notna().any():
                categories = ["research_development", "selling_general_admin"]
            _panel(df, "Operating expense breakdown", categories, True)
            st.caption("Reported expense lines may cover only part of total expenses.")
        keys = STATEMENTS[page]
    elif page == PAGES[2]:
        with left:
            _panel(df, "Financial position", ["assets", "liabilities", "equity"], True)
        with right:
            _panel(df, "Liquidity", ["cash", "short_term_investments", "receivables"])
        keys = STATEMENTS[page]
    elif page == PAGES[3]:
        with left:
            _panel(df, "Cash generation", ["operating_cash_flow", "free_cash_flow"], True)
        with right:
            _panel(df, "Capital expenditures", ["capital_expenditures"])
        keys = STATEMENTS[page]
    elif page == PAGES[4]:
        with left:
            _panel(df, "Returns", ["return_on_equity", "return_on_assets"])
        with right:
            _panel(
                df, "Operating margins", ["operating_profit_margin", "operating_cash_flow_margin"]
            )
        keys = ratios
    else:
        with left:
            _panel(df, "Revenue growth", ["revenue_growth_yoy"], True)
        with right:
            _panel(df, "Profitability", ["net_profit_margin", "operating_profit_margin"])
        keys = [
            "revenue",
            "revenue_growth_yoy",
            "revenue_cagr",
            "net_income",
            *MARGINS,
            "free_cash_flow",
        ]
    st.subheader("Financial highlights" if page == PAGES[0] else page, anchor=False)
    st.caption("USD millions unless shown as % or ×  ·  — indicates unavailable data")
    st.dataframe(table(df, keys), height="content", width="stretch")


def _render() -> None:
    """Resolve local company, frequency and date range before rendering financial data."""
    path = Path(os.environ.get("FINANCIAL_DB", "financials.sqlite3"))
    if not path.exists():
        st.info("No local statements yet. Import companies from SEC EDGAR to get started.")
        st.code("python -m corporate_intelligence.database AAPL MSFT GOOGL AMZN NVDA")
        return
    engine = initialize(path)
    try:
        companies = directory(engine)
        if not companies:
            st.info("No companies in this database. Import an SEC filing first.")
            return
        a, b, c, d = st.columns([1.45, 1, 1.3, 0.76], vertical_alignment="bottom")
        choice = a.selectbox(
            "Company",
            list(companies),
            key="issuer",
            accept_new_options=True,
            icon=":material/search:",
            placeholder="Ticker or company name",
        )
        page = st.radio(
            "View", PAGES, key="navigation", horizontal=True, label_visibility="collapsed"
        )
        matches = [
            k
            for k in companies
            if (choice or "").strip().casefold() in [x.casefold() for x in k.split(" · ")]
        ]
        if choice not in companies:
            if len({companies[k] for k in matches}) != 1:
                st.warning(
                    "No unique local match. Search by ticker or choose a company from the list."
                )
                return
            choice = matches[0]
        ticker, name = choice.split(" · ", 1)
        cik = companies[choice]
        if page == "Forecasting":
            render_forecast(observations(engine, cik, "annual"), choice, b, c, d)
            return
        if page == "Valuation":
            render_valuation(engine, companies, choice, b, c, d)
            return
        mode = b.segmented_control(
            "Reporting period",
            ["Annual", "Quarterly"],
            default="Annual",
            required=True,
            key="frequency",
            width="stretch",
        )
        if page == "Peer Comparison":
            render_comparison(engine, companies, choice, mode, c, d)
            return
        with st.spinner("Loading financial statements…"):
            raw = observations(engine, cik, mode.lower())
    finally:
        engine.dispose()
    if raw.empty:
        st.info(f"No {mode.lower()} statements for {ticker}. Try another reporting period.")
        return
    full, ratios = build_series(raw)
    first, last = full.index.min(), full.index.max()
    dates = c.date_input(
        "Period ending",
        (first, last),
        min_value=first,
        max_value=last,
        format="YYYY-MM-DD",
        key=f"range_{cik}_{mode}",
    )
    if len(dates) != 2:
        st.info("Select an ending date to complete the range.")
        return
    df = full.loc[dates[0] : dates[1]]
    if df.empty:
        st.warning("No reporting dates in this range. Choose a wider interval.")
        return
    selection = raw[raw.end.isin(df.index)].copy()
    selection.insert(0, "ticker", ticker)
    d.download_button(
        "Export CSV",
        selection.to_csv(index=False).encode(),
        f"{ticker}_{mode}_{df.index[0]}_{df.index[-1]}.csv",
        "text/csv",
        icon=":material/download:",
        width="stretch",
        on_click="ignore",
    )
    end = df.index[-1]
    st.html(
        f'<div class="identity"><strong>{escape(name)}</strong>'
        f'<span class="symbol">{escape(ticker)}</span>'
        f'<span class="muted">{df.label.iloc[-1]} &nbsp; · &nbsp; Ended {end:%b %d, %Y} · '
        "USD</span></div>"
    )
    _cards(df, full)
    _views(page, df, ratios)
    with st.expander("SEC filings & data sources"):
        st.caption(
            "SEC EDGAR · CSV includes raw dollars, tags and filing links. "
            "Comparisons include earlier periods outside the display range."
        )
        filings = (
            selection[["end", "form", "filed", "accession", "source_url"]]
            .drop_duplicates()
            .sort_values("end", ascending=False)
        )
        st.dataframe(
            filings,
            hide_index=True,
            column_config={
                "source_url": st.column_config.LinkColumn("SEC", display_text="View filing ↗")
            },
        )
        st.caption(
            "Quarterly views use standalone quarters. "
            "Cumulative flows and synthetic fourth quarters are excluded."
        )


def render_dashboard() -> None:
    """Launch the analytics terminal and provide recoverable errors."""
    st.set_page_config(
        page_title="Corporate Intelligence", page_icon=":material/monitoring:", layout="wide"
    )
    st.html(Path(__file__).with_name("dashboard.css"))
    with st.container(key="top"):
        st.title("Corporate Intelligence", anchor=False)
    try:
        _render()
    except (SQLAlchemyError, OSError, ValueError):
        LOG.exception("Could not load financial statements")
        st.error(
            "Unable to read consistent financial statements. "
            "Check the database path and reimport the affected company."
        )
