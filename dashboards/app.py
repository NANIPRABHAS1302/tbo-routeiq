"""Streamlit dashboard for TBO RouteIQ (reads data/outputs/metrics.json only)."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import streamlit as st

st.set_page_config(page_title="TBO RouteIQ — Round 2 Prototype", layout="wide")

st.title("TBO RouteIQ — Multi Supplier Optimization")
st.warning("SYNTHETIC prototype benchmarks (not TBO production metrics). VoyageHack 4.0 · Team: Catch Me If You Can.")

metrics_path = Path("data/outputs/metrics.json")
if not metrics_path.exists():
    st.error("`data/outputs/metrics.json` not found. Run `python -m routeiq.simulator` first.")
    st.stop()

with metrics_path.open("r", encoding="utf-8") as f:
    payload = json.load(f)

df = pd.DataFrame(payload.get("results", []))
abl_df = pd.DataFrame(payload.get("ablations", []))

if df.empty:
    st.info("No simulation results found in metrics.json.")
    st.stop()

scenarios = sorted(df["scenario"].unique().tolist())
selected_scenario = st.sidebar.selectbox("Scenario", scenarios, index=0)
st.sidebar.caption(f"Seed: `{payload.get('seed')}`")
st.sidebar.caption(f"Suppliers: `{payload.get('num_suppliers')}`")
st.sidebar.caption(f"Requests/Scenario: `{payload.get('requests_per_scenario')}`")

scen_df = df[df["scenario"] == selected_scenario]
routeiq_row = scen_df[scen_df["strategy"] == "lgbm_epsilon_greedy"]

col1, col2, col3, col4 = st.columns(4)
if not routeiq_row.empty:
    r = routeiq_row.iloc[0]
    col1.metric("Supplier Call Savings", f"{r['call_savings_pct']:.1f}%")
    col2.metric("Avg Expected Profit Score", f"{r['avg_expected_profit_score']:.2f}")
    col3.metric("P95 Latency", f"{r['p95_latency_ms']:.1f} ms")
    col4.metric("Incompatible Merges", f"{int(r['incompatible_merge_count'])}")

st.subheader(f"Scenario Comparison: {selected_scenario}")
st.dataframe(scen_df, use_container_width=True)

chart_col1, chart_col2 = st.columns(2)
with chart_col1:
    st.caption("Average Expected Profit Score by Strategy")
    st.bar_chart(scen_df.set_index("strategy")["avg_expected_profit_score"])
with chart_col2:
    st.caption("P95 Latency (ms) by Strategy")
    st.bar_chart(scen_df.set_index("strategy")["p95_latency_ms"])

if not abl_df.empty:
    st.subheader("Ablation Checks")
    st.dataframe(abl_df, use_container_width=True)
