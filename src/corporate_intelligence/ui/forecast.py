"""Interactive annual projections and historical forecast errors."""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from streamlit.delta_generator import DeltaGenerator

from ..forecasting.trend import TARGETS, Forecast, annual_inputs, forecast
from .presentation import BLUE, TEAL, label, show_number


def trend_chart(result: Forecast, confidence: int) -> go.Figure:
    """Draw separate bands for uncertainty about the mean and a new observation."""
    fig = go.Figure()
    future = result.future
    x = future.index.tolist()
    for key, title, opacity in [
        ("prediction", "Prediction interval", 0.13),
        ("mean", "Mean confidence interval", 0.32),
    ]:
        if len(x) == 1:
            fig.add_scatter(
                x=x,
                y=future.estimate.tolist(),
                mode="markers",
                marker=dict(size=1, color=TEAL),
                name=f"{confidence}% {title}",
                error_y=dict(
                    type="data",
                    array=(future[f"{key}_high"] - future.estimate).tolist(),
                    thickness=6 if key == "mean" else 2,
                    color=TEAL if key == "mean" else BLUE,
                ),
                hovertemplate=f"{title} · $%{{y:,.0f}}<extra></extra>",
            )
            continue
        for side in ("low", "high"):
            top = side == "high"
            fig.add_scatter(
                x=x,
                y=future[f"{key}_{side}"].tolist(),
                mode="lines",
                legendgroup=key,
                showlegend=top,
                name=f"{confidence}% {title}",
                line=dict(width=1, color=f"rgba(87,155,255,{opacity + 0.2})"),
                fill="tonexty" if top else None,
                fillcolor=f"rgba(87,155,255,{opacity})",
                hovertemplate=f"{title} {side} · $%{{y:,.0f}}<extra></extra>",
            )
    actual = result.actual
    fig.add_scatter(
        x=actual.index.tolist(),
        y=actual.tolist(),
        name="Reported",
        mode="lines+markers",
        line=dict(color=BLUE, width=3),
        hovertemplate="Reported · $%{y:,.0f}<extra></extra>",
    )
    fig.add_shape(
        type="line",
        x0=actual.index[-1],
        y0=actual.iloc[-1],
        x1=x[0],
        y1=future.estimate.iloc[0],
        line=dict(color=TEAL, width=2, dash="dot"),
    )
    fig.add_scatter(
        x=x,
        y=future.estimate.tolist(),
        name="Forecast",
        mode="lines+markers",
        line=dict(color=TEAL, width=3, dash="dot"),
        hovertemplate="Trend · $%{y:,.0f}<extra></extra>",
    )
    fig.add_vline(x=actual.index[-1] + 0.5, line_color="#7794AD", line_dash="dot")
    fig.update_layout(
        height=400,
        hovermode="x unified",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=5, r=12, t=10, b=0),
        font=dict(color="#BED0E3"),
        legend=dict(orientation="h", y=1.02, yanchor="bottom"),
        xaxis=dict(dtick=1, tickprefix="FY ", automargin=True, showgrid=False),
        yaxis=dict(exponentformat="B", tickprefix="$", gridcolor="#263548", automargin=True),
    )
    return fig


def render_forecast(
    raw: pd.DataFrame, choice: str, b: DeltaGenerator, c: DeltaGenerator, d: DeltaGenerator
) -> None:
    """Show all three next-year estimates and inspect one metric at a time."""
    if raw.empty:
        st.info("Import annual SEC filings to train the forecasts.")
        return
    horizon = b.selectbox("Forecast years", [1, 2, 3, 4, 5], index=2)
    level = c.selectbox("Confidence level", [80, 90, 95], index=2, format_func=lambda n: f"{n}%")
    inputs = annual_inputs(raw)
    st.subheader(choice, anchor=False)
    st.caption(
        f"Annual SEC data through {raw.end.max():%d %b %Y} · Linear regression by fiscal year "
        "· Estimates in USD"
    )
    models = {}
    for col, key in zip(st.columns(3), TARGETS, strict=True):
        try:
            models[key] = forecast(inputs[key], horizon, level)
        except ValueError as exc:
            col.info(f"{label(key)} · {exc}")
            continue
        result = models[key]
        col.metric(
            f"{label(key)} · FY {result.future.index[0]}",
            show_number(result.future.estimate.iloc[0], "usd", compact=True),
            border=True,
        )
    if not models:
        st.info("Import more annual history with the --years 10 option.")
        return
    export = pd.concat(
        {key: r.future for key, r in models.items()}, names=["metric", "fiscal_year"]
    )
    d.download_button(
        "Export CSV",
        export.assign(confidence_pct=level, issuer=choice).to_csv(),
        f"{choice.split()[0]}_forecast.csv",
        "text/csv",
        width="stretch",
        on_click="ignore",
    )
    metric = st.segmented_control(
        "Explore",
        list(models),
        default=next(iter(models)),
        format_func=label,
        required=True,
        label_visibility="collapsed",
    )
    result = models[metric]
    with st.container(key="panel_forecast"):
        st.subheader(f"{label(metric)} · {len(result.actual)} annual observations", anchor=False)
        st.plotly_chart(trend_chart(result, level), theme=None, config={"displayModeBar": False})
        st.caption(
            "The inner interval estimates the mean trend. The outer interval describes "
            "uncertainty for an individual result under the model assumptions."
        )
    if metric == "revenue" and result.future.prediction_low.min() < 0:
        st.warning(
            "The linear model extends below zero. Negative revenue scenarios may be unrealistic."
        )
    st.caption("Annual forecast · USD millions")
    table = (result.future / 1e6).round(2)
    table.columns = ["Estimate", "Mean low", "Mean high", "Prediction low", "Prediction high"]
    st.dataframe(table.rename_axis("Fiscal year"), height="content", width="stretch")
    st.subheader("One-year forecast accuracy", anchor=False)
    errors = result.scores()
    if errors["MAE"] > errors["Prior-year MAE"]:
        st.info(
            f"For {label(metric).lower()}, repeating the prior year had lower average "
            "absolute error than the trend model."
        )
    st.caption(
        "USD millions · Lower errors are better. Each test uses only earlier years. "
        "The baseline repeats the prior year. MAE is mean absolute error. "
        "RMSE gives larger misses more weight."
    )
    scores = {
        label(k): {
            "Test years": len(r.tests),
            **{name: round(v / 1e6, 2) for name, v in r.scores().items()},
        }
        for k, r in models.items()
    }
    st.dataframe(pd.DataFrame.from_dict(scores, orient="index"), height="content", width="stretch")
    with st.expander("Backtest results and model limits"):
        st.caption(
            f"{label(metric)} · USD millions · Expanding training window starting at three years."
        )
        st.dataframe((result.tests / 1e6).round(2).rename_axis("Fiscal year"), height="content")
        st.write(
            "Intervals assume a stable linear relationship with independent, normally "
            "distributed errors of constant variance. Short histories, restatements and structural "
            "changes can make the estimates unreliable. Backtests use the latest stored filings. "
            "Free cash flow equals operating cash flow less capital expenditures."
        )
