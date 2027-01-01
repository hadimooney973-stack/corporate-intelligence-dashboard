"""Interactive DCF scenarios and relative valuation from annual SEC statements."""

import logging
from dataclasses import asdict
from datetime import UTC, datetime
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy import Engine
from streamlit.delta_generator import DeltaGenerator

from ..analytics.valuation import Assumptions, Valuation, dcf, debt_input, relative, sensitivity
from ..data.market import DOWNLOAD, SOURCE, MarketDataError, fetch_caps
from ..database.dashboard import classifications, observations
from ..database.valuation import annual_shares, replace_caps, snapshot
from .presentation import BLUE, TEAL, show_number

LOG = logging.getLogger(__name__)
MILLION = 1_000_000


def _money(amount: float | None) -> str:
    if pd.notna(amount) and abs(amount) >= 1e12:
        return f"{'-' if amount < 0 else ''}${abs(amount) / 1e12:,.3f}T"
    return show_number(amount, "usd", compact=True)


def _price(amount: float | None) -> str:
    return "—" if pd.isna(amount) else f"${amount:,.2f}"


def _millions(value: float | None) -> float | None:
    return value / MILLION if pd.notna(value) else None


def _reset(prefix: str) -> None:
    """Clear only the current company's valuation controls."""
    for key in list(st.session_state):
        if key.startswith(prefix):
            del st.session_state[key]


def _charts(result: Valuation, forecast: pd.DataFrame, grid: pd.DataFrame, measure: str) -> None:
    """Plot cash flows and the valid portion of the valuation surface."""
    left, right = st.columns(2)
    style = dict(
        height=310,
        margin=dict(l=0, r=5, t=15, b=0),
        font=dict(color="#BED0E3", size=12),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
    )
    with left.container(key="panel_dcf"):
        st.subheader("Projected cash flow", anchor=False)
        fig = go.Figure()
        x = [f"Y{year}" for year in forecast.year]
        fig.add_bar(
            x=x,
            y=forecast.fcff.tolist(),
            name="FCFF",
            marker_color=BLUE,
            marker_cornerradius=4,
            hovertemplate="$%{y:,.0f}<extra>FCFF</extra>",
        )
        fig.add_scatter(
            x=x,
            y=forecast.present_value.tolist(),
            mode="lines+markers",
            line=dict(color=TEAL, width=3),
            name="Present value",
            hovertemplate="$%{y:,.0f}<extra>PV</extra>",
        )
        fig.update_layout(
            **style,
            legend=dict(orientation="h", y=1.02, yanchor="bottom"),
            hovermode="x unified",
            xaxis=dict(showgrid=False, automargin=True, type="category"),
            yaxis=dict(tickprefix="$", exponentformat="B", automargin=True, gridcolor="#263548"),
        )
        st.plotly_chart(fig, theme=None, config={"displayModeBar": False})
        st.caption(
            f"PV of forecast cash flows · {_money(result.enterprise - result.pv_terminal)}"
            f"  /  PV of terminal value · {_money(result.pv_terminal)}"
        )
    with right.container(key="panel_sensitivity"):
        title = {
            "per_share": "USD per share",
            "enterprise": "enterprise value",
            "equity": "equity value",
        }
        st.subheader(f"Sensitivity · {title[measure]}", anchor=False)
        fmt = _price if measure == "per_share" else _money
        labels = [[fmt(x) for x in row] for row in grid.values]
        fig = go.Figure(
            go.Heatmap(
                z=grid.values.tolist(),
                y=[f"{v:.2%}" for v in grid.index],
                x=[f"{v:.2%}" for v in grid.columns],
                text=labels,
                texttemplate="%{text}",
                textfont=dict(color="white", size=11),
                xgap=3,
                ygap=3,
                showscale=False,
                colorscale=[[0, "#19345D"], [0.45, "#245B91"], [1, "#097970"]],
                hoverongaps=False,
                hovertemplate="WACC %{y} · Growth %{x}<br>%{text}<extra></extra>",
            )
        )
        fig.add_shape(
            type="rect",
            xref="x",
            yref="y",
            x0=1.5,
            x1=2.5,
            y0=1.5,
            y1=2.5,
            line=dict(color="white", width=2),
        )
        fig.update_layout(
            **style,
            xaxis=dict(title="Terminal growth", type="category", automargin=True),
            yaxis=dict(title="WACC", type="category", autorange="reversed", automargin=True),
        )
        st.plotly_chart(fig, theme=None, config={"displayModeBar": False})
        st.caption("Outlined cell = selected scenario. Invalid combinations are left blank.")


def _scenario(
    base: dict, disclosure: tuple[int, str] | None, prefix: str, files: dict[str, pd.DataFrame]
) -> float | None:
    """Return the shared dilution assumption even when the DCF is unavailable."""
    revenue = base.get("revenue")
    income = base.get("operating_income")
    margin = income / revenue if revenue and revenue > 0 and income is not None else None
    st.subheader("Discounted cash flow", anchor=False)
    st.caption(
        "Illustrative assumptions · Annual growth compounds each year. "
        "Operating margin moves evenly from its reported level to the target."
    )
    cols = st.columns(5)
    growth = cols[0].number_input(
        "Revenue growth (%)", -95.0, 100.0, 5.0, 0.5, key=prefix + "growth"
    )
    target = cols[1].number_input(
        "Target margin (%)",
        -100.0,
        100.0,
        min(100.0, max(-100.0, round(margin * 100, 3))) if margin is not None else None,
        step=0.5,
        format="%.3f",
        key=prefix + "margin",
    )
    years = cols[2].number_input("Forecast years", 1, 15, 5, key=prefix + "years")
    wacc = cols[3].number_input(
        "WACC (%)",
        0.1,
        60.0,
        9.0,
        0.25,
        key=prefix + "wacc",
        help="Weighted average cost of capital, the annual discount rate.",
    )
    growth_t = cols[4].number_input(
        "Terminal growth (%)", 0.0, 20.0, 2.5, 0.25, key=prefix + "terminal"
    )
    initial_debt, basis = debt_input(base)
    with st.expander("Reinvestment, tax, debt and diluted shares"):
        a, b, c = st.columns(3)
        tax = a.number_input("Tax rate (%)", 0.0, 99.0, 21.0, 0.5, key=prefix + "tax")
        reinvest = b.number_input(
            "Reinvested NOPAT (%)",
            0.0,
            100.0,
            25.0,
            1.0,
            key=prefix + "reinvest",
            help="Percentage of positive after-tax operating profit reinvested each forecast year.",
        )
        roic = c.number_input(
            "Terminal ROIC (%)",
            0.1,
            100.0,
            12.0,
            0.5,
            key=prefix + "roic",
            help="Stable reinvestment rate equals terminal growth divided by terminal ROIC.",
        )
        a, b, c = st.columns(3)
        cash = a.number_input(
            "Cash ($M)",
            min_value=0.0,
            value=_millions(base.get("cash")),
            format="%.3f",
            key=prefix + "cash",
        )
        debt = b.number_input(
            "Gross debt ($M)",
            min_value=0.0,
            value=_millions(initial_debt),
            format="%.3f",
            key=prefix + "debt",
        )
        shares = c.number_input(
            "Diluted shares (M)",
            min_value=0.000001,
            value=_millions(disclosure[0]) if disclosure else None,
            format="%.6f",
            key=prefix + "shares",
        )
        if disclosure:
            st.caption(
                f"[Annual weighted-average diluted shares]({disclosure[1]}) · "
                "Adjust for subsequent splits, issuance or buybacks."
            )
        else:
            st.caption("Enter shares or reimport the company for per-share estimates.")
        st.caption(
            "The equity bridge uses cash less gross debt. Review any debt proxy and "
            "adjust for other nonoperating assets or claims as needed."
        )
    if debt != _millions(initial_debt):
        basis = "Manual debt assumption" if debt is not None else "Missing debt input"
    st.caption(f"Debt basis · {basis}  /  Equity bridge and share count are editable above.")
    count = shares * MILLION if shares else None
    if margin is None or target is None:
        st.info("DCF needs positive annual revenue, reported operating income and a target margin.")
        return count
    if None in (years, growth, tax, reinvest, wacc, growth_t, roic):
        st.info("Complete the forecast assumptions to calculate the DCF.")
        return count
    net = (debt - cash) * MILLION if debt is not None and cash is not None else None
    a = Assumptions(
        revenue=revenue,
        margin=margin,
        target_margin=target / 100,
        growth=growth / 100,
        tax=tax / 100,
        reinvestment=reinvest / 100,
        wacc=wacc / 100,
        terminal_growth=growth_t / 100,
        terminal_roic=roic / 100,
        years=years,
        net_debt=net,
        shares=count,
    )
    try:
        result = dcf(a)
    except ValueError as exc:
        st.warning(str(exc))
        return count
    share = result.pv_terminal / result.enterprise if result.enterprise > 0 else None
    cards = st.columns(4)
    for col, (key, value) in zip(
        cards,
        [
            ("Enterprise value", _money(result.enterprise)),
            ("Equity value", _money(result.equity)),
            ("DCF per share", _price(result.per_share)),
            ("Terminal PV / EV", f"{share:.1%}" if share is not None else "—"),
        ],
        strict=True,
    ):
        col.metric(key, value, border=True)
    if net is None:
        st.info("Enter both cash and gross debt for equity value.")
    elif result.equity < 0:
        st.warning("Debt exceeds modeled enterprise value plus cash. Per-share DCF is unavailable.")
    elif not count:
        st.info("Add a diluted share count for per-share values.")
    measure = (
        "per_share"
        if result.per_share is not None
        else "equity"
        if net is not None
        else "enterprise"
    )
    forecast = pd.DataFrame([asdict(row) for row in result.forecast])
    grid = sensitivity(a, measure)
    _charts(result, forecast, grid, measure)
    with st.expander("Annual forecast & terminal calculation"):
        st.caption(
            "USD millions · NOPAT is after-tax operating income. FCFF deducts net reinvestment."
        )
        display = forecast.set_index("year").drop(columns="margin") / MILLION
        display.columns = [
            "Revenue",
            "Operating income",
            "NOPAT",
            "Reinvestment",
            "FCFF",
            "PV of FCFF",
        ]
        st.dataframe(display.round(2), height="content", width="stretch")
        st.write(
            f"First perpetual FCFF **{_money(result.terminal_fcff)}** · "
            f"Terminal value at year {years} **{_money(result.terminal_value)}** · "
            f"Discounted **{_money(result.pv_terminal)}**"
        )
    files["assumptions"] = pd.DataFrame(
        [
            {
                **asdict(a),
                "cash_m": cash,
                "debt_m": debt,
                "debt_basis": basis,
                "reported_shares": disclosure[0] if disclosure else None,
                "share_filing": disclosure[1] if disclosure else None,
            }
        ]
    )
    files["dcf"] = pd.DataFrame([{k: v for k, v in asdict(result).items() if k != "forecast"}])
    files["forecast"] = forecast
    files[f"sensitivity_{measure}"] = grid.rename_axis("wacc / terminal growth").reset_index()
    return count


def _peers(engine: Engine, companies: dict[str, str], focus: str, prefix: str) -> list[str]:
    """Default to the same industry, with at most one entry per issuer."""
    info = classifications(engine)
    sic = info.get(focus, ("",))[0]
    names = {}
    for name, cik in companies.items():
        if cik != focus:
            names.setdefault(cik, name)
    matches = [name for cik, name in names.items() if sic and info.get(cik, ("",))[0] == sic]
    picks = st.multiselect(
        "Comparable companies",
        list(names.values()),
        default=matches[:6],
        max_selections=6,
        key=prefix + "peers",
        help="Defaults to issuers with the same SEC industry code. Choose at least two.",
    )
    return [companies[name] for name in picks]


def _comparables(
    engine: Engine,
    companies: dict[str, str],
    choice: str,
    shares: float | None,
    files: dict[str, pd.DataFrame],
    prefix: str,
) -> None:
    """Calculate separate market-based implied values for each eligible peer set."""
    focus = companies[choice]
    st.divider()
    st.subheader("Comparable company valuation", anchor=False)
    peers = _peers(engine, companies, focus, prefix)
    ids = [focus, *peers]
    market = snapshot(engine)
    stamp = next(iter(market.values()))["retrieved"] if market else ""
    retrieved = datetime.fromisoformat(stamp) if stamp else None
    if retrieved:
        st.caption(
            f"[CompaniesMarketCap]({SOURCE}) · Retrieved {retrieved:%d %b %Y, %H:%M UTC} "
            "· Latest annual SEC statements, with different year ends."
        )
        if (datetime.now(UTC) - retrieved).days >= 7:
            st.warning("Market snapshot is at least a week old. Refresh or verify the inputs.")
    else:
        st.info("Refresh market caps or enter peer equity values below.")
    raw = observations(engine, ids, "annual")
    latest = raw[raw.end == raw.groupby("cik").end.transform("max")].copy()
    ticker = {}
    for name, cik in companies.items():
        ticker.setdefault(cik, name.split(" · ")[0])
    ticker[focus] = choice.split(" · ")[0]
    latest.insert(0, "ticker", latest.cik.map(ticker))
    files["filing_lines"] = latest
    fundamentals = {}
    caps = {}
    records = []
    with st.expander("Market cap assumptions · USD millions", expanded=not market):
        st.caption(
            "Use a common pricing date for manual overrides. Changes apply to this scenario only."
        )
        slots = st.columns(3)
        for i, cik in enumerate(ids):
            rows = latest[latest.cik == cik]
            fundamentals[cik] = dict(zip(rows.metric, rows.amount, strict=True))
            item = market.get(cik, {})
            initial = _millions(item.get("usd"))
            if retrieved and not rows.empty and rows.filed.max() > retrieved.date():
                initial = None
                slots[i % 3].caption(f"{ticker[cik]} filing is newer than the snapshot.")
            value = slots[i % 3].number_input(
                f"{ticker[cik]} cap ($M)",
                min_value=0.0,
                value=initial,
                format="%.6f",
                key=f"{prefix}cap_{cik}_{stamp}",
            )
            caps[cik] = value * MILLION if value else None
            source = "Missing" if not value else "Snapshot" if value == initial else "Manual"
            records.append(
                dict(
                    cik=cik,
                    ticker=ticker[cik],
                    end=rows.end.max() if len(rows) else None,
                    cap=caps[cik],
                    basis=source,
                    provider_symbol=item.get("ticker"),
                    retrieved=item.get("retrieved"),
                    url=item.get("source_url"),
                )
            )
    multiples, results = relative(fundamentals, caps, focus, shares)
    if len(peers) < 2:
        st.info("Select two or more peers for implied equity values.")
    st.caption(
        "Each median needs two priced peers with a positive denominator. "
        "Losses and missing inputs are excluded per multiple. The target never contributes."
    )
    exposures = pd.DataFrame(records).set_index("cik").join(multiples)
    exposures["role"] = ["Target", *(["Peer"] * len(peers))]
    files["market_inputs"] = exposures.reset_index()
    files["implied_values"] = results.assign(shares=shares).reset_index()

    def multiple(v: float) -> str:
        return f"{v:,.2f}×" if pd.notna(v) else "—"

    if results.equity.notna().any():
        estimates = results.equity.dropna()
        fig = go.Figure(
            go.Bar(
                x=estimates.tolist(),
                y=estimates.index.tolist(),
                orientation="h",
                text=estimates.map(_money).tolist(),
                marker_color=BLUE,
                hovertemplate="%{y} · $%{x:,.0f}<extra></extra>",
            )
        )
        if caps[focus]:
            fig.add_vline(x=caps[focus], line_dash="dot", line_color=TEAL)
            fig.update_xaxes(autorangeoptions=dict(include=caps[focus]))
        fig.update_layout(
            height=95 + len(estimates) * 32,
            margin=dict(l=0, r=10, t=5, b=0),
            font=dict(color="#BED0E3"),
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            xaxis=dict(tickprefix="$", exponentformat="B", automargin=True, gridcolor="#263548"),
            yaxis=dict(autorange="reversed", automargin=True),
        )
        st.caption(
            f"Implied equity by method · Target market cap {_money(caps[focus])}"
            + (f" ({records[0]['basis'].lower()}, dotted line)" if caps[focus] else "")
        )
        st.plotly_chart(fig, theme=None, config={"displayModeBar": False})
        st.caption(
            "Peer range applies the lowest and highest eligible multiples to the target. "
            "It shows sensitivity to peer selection."
        )
    st.dataframe(
        pd.DataFrame(
            {
                "Valid peers": results.peers,
                "Median": results.multiple.map(multiple),
                "Target multiple": results.observed.map(multiple),
                "Target base": results.base.map(_money),
                "Implied equity": results.equity.map(_money),
                "Peer range (equity)": [
                    f"{_money(row.low)} – {_money(row.high)}" if pd.notna(row.low) else "—"
                    for row in results.itertuples()
                ],
                "Per share": results.per_share.map(_price),
                "vs. cap": results.difference.map(lambda x: f"{x:+.1%}" if pd.notna(x) else "—"),
            }
        ),
        height="content",
        width="stretch",
    )
    peer_display = exposures.loc[
        peers, ["ticker", "end", "cap", "basis", "P/E", "P/S", "P/B"]
    ].copy()
    peer_display["cap"] = peer_display.cap.map(_money)
    for key in multiples.columns:
        peer_display[key] = peer_display[key].map(multiple)
    peer_display.columns = ["Ticker", "Fiscal close", "Market cap", "Basis", "P/E", "P/S", "P/B"]
    st.dataframe(peer_display, hide_index=True, height="content", width="stretch")
    with st.expander("Annual filings & valuation conventions"):
        st.caption(
            f"Target market cap · {_money(caps[focus])}. P/E uses net income, P/S uses "
            "sales and P/B uses book equity. Multiples use the latest stored full year. "
            "Per-share estimates use the same diluted count as the DCF. "
            "All share classes of an issuer use one company-wide valuation."
        )
        for row in (
            latest[["ticker", "source_url", "accession", "filed"]].drop_duplicates().itertuples()
        ):
            st.markdown(f"[{row.ticker} · {row.accession}]({row.source_url}) · Filed {row.filed}")


def render_valuation(
    engine: Engine,
    companies: dict[str, str],
    choice: str,
    reset: DeltaGenerator,
    refresh: DeltaGenerator,
    download: DeltaGenerator,
) -> None:
    """Run both valuation methods against the latest annual report for the primary issuer."""
    focus = companies[choice]
    raw = observations(engine, focus, "annual")
    if raw.empty:
        st.info("Valuation requires an annual filing. Import the issuer's 10-K first.")
        return
    end = raw.end.max()
    latest = raw[raw.end == end]
    base = dict(zip(latest.metric, latest.amount, strict=True))
    prefix = f"valuation_{focus}_{end}_"
    reset.button(
        "Reset scenario", key=prefix + "reset", on_click=_reset, args=(prefix,), width="stretch"
    )
    if refresh.button("Refresh market caps", icon=":material/refresh:", width="stretch"):
        try:
            with st.spinner("Downloading the market snapshot…"):
                matched = replace_caps(engine, fetch_caps(), DOWNLOAD)
            st.success(f"Updated market caps for {matched} local issuers.")
        except (MarketDataError, ValueError):
            LOG.warning("Market refresh failed", exc_info=True)
            st.warning(
                "Market refresh failed. Existing data is preserved. You can enter caps below."
            )
    st.subheader(choice, anchor=False)
    if list(companies.values()).count(focus) > 1:
        st.caption("Issuer-wide estimates use diluted common shares across share classes.")
    st.caption(
        f"Base year ended {end:%d %b %Y} · Revenue {_money(base.get('revenue'))} · "
        f"Operating income {_money(base.get('operating_income'))} · "
        "Discounted to fiscal year-end. Peer pricing uses a separate snapshot."
    )
    files = {}
    shares = _scenario(base, annual_shares(engine, focus, end), prefix, files)
    _comparables(engine, companies, choice, shares, files, prefix)
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for name, frame in files.items():
            archive.writestr(name + ".csv", frame.to_csv(index=False))
    download.download_button(
        "Export ZIP",
        output.getvalue(),
        f"{choice.split()[0]}_valuation.zip",
        "application/zip",
        width="stretch",
        icon=":material/download:",
        on_click="ignore",
    )
