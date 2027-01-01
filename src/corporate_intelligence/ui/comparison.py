"""Competitor selection, calendar-aligned trends and SEC industry comparisons."""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy import Engine
from streamlit.delta_generator import DeltaGenerator

from ..analytics.comparison import MEASURES, align, benchmark
from ..database.dashboard import classifications, observations
from .presentation import COLORS, PERCENT, label, show_number

PALETTE = (*COLORS, "#F58DA6", "#8DD5FF")
MULTIPLES = {"current_ratio", "quick_ratio", "debt_to_equity", "interest_coverage"}


def figures(trend: pd.DataFrame, metric: str, window: pd.Period) -> tuple[go.Figure, go.Figure]:
    """Use identical units, series colors and values for the snapshot and trend."""
    bar, line = go.Figure(), go.Figure()
    for i, ticker in enumerate(trend):
        values = trend[ticker]
        reference = ticker == "Industry median"
        color = "#D6DFEA" if reference else PALETTE[i]
        if values.notna().any():
            line.add_scatter(
                name=ticker,
                x=trend.index.astype(str).tolist(),
                y=[None if pd.isna(x) else x for x in values],
                mode="lines+markers",
                line=dict(color=color, width=2.5, dash="dot" if reference else "solid"),
                connectgaps=False,
                text=[show_number(v, metric, True) for v in values],
                hovertemplate="%{text}<extra>" + ticker + "</extra>",
            )
        val = values.loc[window]
        if pd.notna(val) and not reference:
            bar.add_bar(
                name=ticker,
                x=[ticker],
                y=[val],
                marker_color=color,
                marker_cornerradius=4,
                hovertemplate=ticker + " · " + show_number(val, metric, True) + "<extra></extra>",
            )
        if pd.notna(val) and reference and bar.data:
            bar.add_hline(y=val, line_dash="dot", line_color=color)
            bar.update_yaxes(autorangeoptions=dict(include=val))
    for fig in (bar, line):
        fig.update_layout(
            height=310,
            showlegend=fig is line,
            hovermode="x unified" if fig is line else "closest",
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            font=dict(color="#BACDE2", size=12),
            margin=dict(t=15, b=0, l=0, r=12),
            legend=dict(orientation="h", y=1.02, yanchor="bottom"),
            xaxis=dict(
                type="category",
                automargin=True,
                showgrid=False,
                dtick=1 if fig is bar else max(1, (len(trend) + 5) // 6),
            ),
            yaxis=dict(
                gridcolor="#263548",
                automargin=True,
                exponentformat="B",
                tickprefix="" if metric in PERCENT | MULTIPLES else "$",
                ticksuffix="×" if metric in MULTIPLES else "",
                tickformat=".1%" if metric in PERCENT else None,
            ),
        )
    return bar, line


def render_comparison(
    engine: Engine,
    companies: dict[str, str],
    choice: str,
    mode: str,
    date_slot: DeltaGenerator,
    download: DeltaGenerator,
) -> None:
    """Compare selected issuers against an independent local industry universe."""
    focus = companies[choice]
    names = {}
    for name, cik in companies.items():
        names.setdefault(cik, name)
    names[focus] = choice
    tickers = {c: n.split(" · ")[0] for c, n in names.items()}
    info = classifications(engine)
    sic, description = info.get(focus, ("", ""))
    industry = {c for c in names if sic and info.get(c, ("",))[0] == sic and c != focus}
    options = sorted(
        (n for c, n in names.items() if c != focus), key=lambda n: companies[n] not in industry
    )
    st.subheader(f"{tickers[focus]} · Peer comparison", anchor=False)
    if industry:
        st.caption(
            f"SEC SIC {sic} · {description} · Local peers: "
            + ", ".join(sorted(tickers[c] for c in industry))
        )
    else:
        st.info("No local industry peers. Import more issuers with matching SEC SIC codes.")
    left, right = st.columns([2, 1])
    picks = left.multiselect(
        "Compare with",
        options,
        default=options[: min(len(industry) or 2, 5)],
        max_selections=5,
        key="peers_" + focus,
    )
    metric = right.selectbox(
        "Chart metric",
        MEASURES,
        index=MEASURES.index("net_profit_margin"),
        format_func=label,
        key="compare_metric",
    )
    ids = [focus, *(companies[n] for n in picks)]
    with st.spinner("Aligning filings and calculating industry medians…"):
        raw = observations(engine, sorted(set(ids) | industry), mode.lower())
    if raw.empty or focus not in set(raw.cik):
        st.info(f"No {mode.lower()} filings for {tickers[focus]}. Try another frequency.")
        return
    first, last = raw.end.min(), raw.end.max()
    dates = date_slot.date_input(
        "Period ending",
        (first, last),
        min_value=first,
        max_value=last,
        format="YYYY-MM-DD",
        key=f"compare_range_{focus}_{mode}",
    )
    if len(dates) != 2:
        st.info("Select both dates to compare companies.")
        return
    data = align(raw, *dates)
    primary = data[data.cik == focus]
    if primary.empty:
        st.warning("No primary company report in the selected range.")
        return
    medians, counts = benchmark(data, focus, industry)
    windows = pd.period_range(data.window.min(), data.window.max(), freq=data.window.dtype.freq)
    selected = data[data.cik.isin(ids)]
    panel = selected.pivot(index="window", columns="cik", values=metric).reindex(
        index=windows, columns=ids
    )
    panel = panel.rename(columns=tickers)
    panel["Industry median"] = medians[metric]
    choices = primary.window.sort_values(ascending=False).tolist()
    default = next((w for w in choices if panel.loc[w].notna().all()), None)
    if default is None:
        default = next((w for w in choices if panel.loc[w].iloc[:-1].notna().all()), choices[0])
    period_col, context = st.columns([1, 2])
    window = period_col.selectbox(
        "Snapshot · calendar close", choices, index=choices.index(default), format_func=str
    )
    count = counts.reindex(index=[window], fill_value=0).iloc[0]
    median = medians.reindex(index=[window]).iloc[0]
    context.caption(
        "Aligned by calendar year or quarter of the filing period end. "
        "Fiscal dates may differ. The dotted line is the local median, excluding the primary "
        "company. At least two peers must report each metric."
    )
    actual = panel.at[window, tickers[focus]]
    reference = median[metric]
    gap = actual - reference if pd.notna(actual) and pd.notna(reference) else None
    spread = "—"
    if gap is not None:
        spread = (
            f"{gap * 100:+.2f} pp"
            if metric in PERCENT
            else ("+" if gap > 0 else "") + show_number(gap, metric, True)
        )
    a, b, c = st.columns(3)
    a.metric(f"{tickers[focus]} · {label(metric)}", show_number(actual, metric, True), border=True)
    b.metric(
        f"Industry median · {count[metric]} peers",
        show_number(reference, metric, True),
        border=True,
    )
    c.metric("Difference from median", spread, border=True)
    bar, line = figures(panel, metric, window)
    for col, fig, title in zip(
        st.columns(2), (bar, line), (f"{label(metric)} · {window}", "Historical trend"), strict=True
    ):
        with col.container(key="panel_" + ("snapshot" if fig is bar else "trend")):
            st.subheader(title, anchor=False)
            if fig.data:
                st.plotly_chart(fig, theme=None, config={"displaylogo": False, "scrollZoom": False})
            else:
                st.info("No comparable values available.")
    values = data[data.window == window].set_index("cik")
    summary = {}
    for c in ids:
        row = values.loc[c] if c in values.index else {}
        summary[tickers[c]] = [
            row.get("label", "—"),
            str(row.get("end", "—")),
            *[show_number(row.get(k), k, True) for k in MEASURES],
        ]
    summary["Industry median"] = ["—", "—", *[show_number(median[k], k, True) for k in MEASURES]]
    summary["Peers (n)"] = ["—", "—", *[str(count[k]) for k in MEASURES]]
    st.subheader("Side by side", anchor=False)
    st.caption("USD · — indicates unavailable data. Peer counts vary by metric and period.")
    st.dataframe(
        pd.DataFrame(summary, index=["Fiscal period", "Period end", *map(label, MEASURES)]),
        height=500,
        width="stretch",
    )
    export = selected.copy()
    export.insert(1, "ticker", export.cik.map(tickers))
    export = export.join(medians.add_suffix("_median"), on="window").join(
        counts.add_suffix("_n"), on="window"
    )
    export["benchmark_sic"] = sic
    download.download_button(
        "Export CSV",
        export.to_csv(index=False).encode(),
        f"{tickers[focus]}_comparison_{mode}.csv",
        "text/csv",
        icon=":material/download:",
        width="stretch",
        on_click="ignore",
    )
    with st.expander("Benchmark contributors & SEC filings"):
        st.caption(
            "Current SEC classifications are applied across history. This sample covers "
            "local issuers only. Missing values are excluded from each median."
        )
        files = raw[raw.end.isin(values.end)].merge(values.end.reset_index(), on=["cik", "end"])
        files["ticker"] = files.cik.map(tickers)
        files["Industry peer"] = files.cik.isin(industry)
        st.dataframe(
            files[
                ["ticker", "Industry peer", "end", "form", "filed", "source_url"]
            ].drop_duplicates(),
            hide_index=True,
            column_config={
                "source_url": st.column_config.LinkColumn("SEC", display_text="Filing ↗")
            },
        )
