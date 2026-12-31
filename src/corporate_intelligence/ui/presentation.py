"""Build period-aligned chart series and formatted statement tables."""

import pandas as pd
import plotly.graph_objects as go

from ..analytics.financial import Period, calculate

BLUE = "#579BFF"
TEAL = "#30D4BE"
VIOLET = "#AD99FF"
COLORS = (BLUE, TEAL, VIOLET, "#F5BC67")
MARGINS = ["gross_profit_margin", "operating_profit_margin", "net_profit_margin"]
PERCENT = {
    *MARGINS,
    "revenue_growth_yoy",
    "revenue_cagr",
    "return_on_equity",
    "return_on_assets",
    "operating_cash_flow_margin",
}
NAMES = {
    "revenue_growth_yoy": "Revenue growth YoY",
    "revenue_cagr": "Revenue CAGR",
    "ebitda": "EBITDA",
    "research_development": "Research & development",
    "selling_general_admin": "Selling, general & administrative",
    "general_admin": "General & administrative",
    "sales_marketing": "Sales & marketing",
    "depreciation_amortization": "Depreciation & amortization",
    "gross_profit_margin": "Gross margin",
    "operating_profit_margin": "Operating margin",
    "net_profit_margin": "Net margin",
    "debt_to_equity": "Debt to equity",
    "revenue_less_cost": "Revenue less cost",
    "implied_expenses": "Other operating costs (calculated)",
}


def label(key: str) -> str:
    """Readable metric label."""
    return NAMES.get(key, key.replace("_", " ").capitalize())


def build_series(data: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Compute comparisons before display filtering, with full same-frequency history."""
    rows = []
    history = []
    for end, group in data.groupby("end", sort=True):
        r = group.iloc[0]
        starts = group.start.dropna().unique()
        if len(starts) > 1:
            raise ValueError("Multiple start dates in one period")
        values = dict(zip(group.metric, group.amount, strict=True))
        period = Period(
            r.cik, r.kind, int(r.fy), r.fp, starts[0] if len(starts) else None, end, values
        )
        ratios = calculate(period, history)
        history.append(period)
        name = f"FY {period.fy}" if period.kind == "annual" else f"{period.fp} FY{period.fy}"
        rows.append({"end": end, "label": name, **values, **ratios})
    return pd.DataFrame(rows).set_index("end"), list(ratios)


def show_number(value: float, key: str, compact: bool = False) -> str:
    """Show missing observations distinctly from reported zeros."""
    if pd.isna(value):
        return "—"
    if key in PERCENT:
        return f"{value:.2%}"
    if key in {"quick_ratio", "current_ratio", "interest_coverage", "debt_to_equity"}:
        return f"{value:,.2f}×"
    if compact:
        for unit, scale in (("B", 1e9), ("M", 1e6), ("K", 1e3), ("", 1)):
            if abs(value) >= scale or scale == 1:
                return f"{'-' if value < 0 else ''}${abs(value) / scale:,.2f}{unit}"
    return f"{value / 1e6:,.2f}"


def chart(df: pd.DataFrame, keys: list[str], *, bars: bool = False) -> go.Figure:
    """Plot raw dollars or fractional rates. Missing data breaks lines."""
    fig = go.Figure()
    percent = keys[0] in PERCENT
    for i, key in enumerate(keys):
        if key not in df or df[key].isna().all():
            continue
        color = COLORS[i % len(COLORS)]
        args = dict(
            name=label(key),
            x=df.label.tolist(),
            y=[None if pd.isna(v) else v for v in df[key]],
            customdata=[d.isoformat() for d in df.index],
            hovertemplate="%{customdata}<br>"
            + label(key)
            + "  "
            + ("%{y:.2%}" if percent else "$%{y:,.0f}")
            + "<extra></extra>",
        )
        if bars:
            fig.add_bar(**args, marker_color=color, marker_cornerradius=4)
        else:
            fig.add_scatter(
                **args,
                mode="lines+markers",
                connectgaps=False,
                line=dict(width=2.6, color=color),
                marker=dict(size=7, color=color, line=dict(width=1.5, color="#101D30")),
            )
    fig.update_layout(
        height=300,
        margin=dict(t=5, b=0, l=0, r=10),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Arial", color="#A9BBCE", size=12),
        hovermode="x unified",
        hoverlabel=dict(bgcolor="#16263A", font_color="white"),
        bargap=0.32,
        bargroupgap=0.09,
        legend=dict(orientation="h", y=1.04, yanchor="bottom", x=0, font=dict(color="#D1DDEC")),
        xaxis=dict(
            type="category",
            showgrid=False,
            automargin=True,
            tickangle=-35 if len(df) > 6 else 0,
            dtick=max(1, (len(df) + 5) // 6),
        ),
        yaxis=dict(
            gridcolor="#263548",
            zerolinecolor="#425166",
            automargin=True,
            tickformat=".1%" if percent else None,
            exponentformat="B",
            showexponent="all",
            tickprefix="" if percent else "$",
            rangemode="tozero" if bars else "normal",
        ),
    )
    return fig


def table(df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Render most recent fiscal periods first without altering export precision."""
    subset = df.reindex(columns=keys)
    return pd.DataFrame(
        {
            df.at[d, "label"]: [show_number(subset.at[d, k], k) for k in keys]
            for d in reversed(df.index)
        },
        index=[label(k) for k in keys],
    )
