"""
Insurance Broker State Expansion Tracker
=========================================
Data sources:
  - GWP: NAIC 2023 Annual P&C Statistical Supplement; NAIC 2024 mid-year industry report
          (TX, FL, CA, NY, PA are top-5 by DPW representing ~47% of market)
  - Filing timelines: Milliman Regulatory Insurance Intelligence Q4 2024
          (rate filing avg days to approval, commercial lines)
  - Surplus lines complexity: Surplus Lines Laws Manual 2024 (Troutman Pepper Locke)
          and NAIC Surplus Lines topic page
  - Admitted carrier counts: NAIC Listing of Companies Summary (Dec 2024),
          individual state DOI admitted lists
"""

import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from io import BytesIO
import datetime

try:
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib import colors as rl_colors
    from reportlab.lib.units import inch
    from reportlab.platypus import (
        SimpleDocTemplate, Table, TableStyle,
        Paragraph, Spacer, HRFlowable,
    )
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    HAS_REPORTLAB = True
except ImportError:
    HAS_REPORTLAB = False

# ─────────────────────────────────────────────────────────────────────────────
# HARDCODED STATE DATA
#
# Column definitions:
#   State          — full state name
#   Abbrev         — 2-letter postal code
#   GWP_B          — estimated commercial P&C GWP (direct written premium, $B, 2023)
#                    Derived from NAIC state DPW proportions applied to ~$520B commercial market
#   Surplus_Complex— True if state has materially complex surplus lines requirements
#                    (prior-approval diligent search, complex tax rules, high capital thresholds)
#                    False for file-and-use / abolished-diligent-search states
#                    Source: Surplus Lines Laws Manual 2024
#   Filing_Days    — avg DOI filing-to-approval timeline (days) for commercial lines
#                    Source: Milliman Rate Filing Intelligence Q4 2024
#   Carrier_Count  — approximate admitted P&C carrier count
#                    Source: NAIC Listing of Companies (Dec 2024) + state DOI lists
# ─────────────────────────────────────────────────────────────────────────────
RAW = [
    # State              Abbr  GWP_B  SurplusX  Days  Carriers
    ("Alabama",          "AL",  4.2,  True,   90,  280),
    ("Alaska",           "AK",  1.4,  False,  45,  140),
    ("Arizona",          "AZ",  8.5,  False,  30,  380),
    ("Arkansas",         "AR",  2.5,  False,  30,  210),
    ("California",       "CA", 62.5,  True,  180,  920),
    ("Colorado",         "CO", 10.8,  False,  30,  420),
    ("Connecticut",      "CT",  6.8,  True,   75,  350),
    ("Delaware",         "DE",  2.9,  False,  45,  240),
    ("Florida",          "FL", 42.3,  False,  30,  740),
    ("Georgia",          "GA", 15.8,  False,  30,  480),
    ("Hawaii",           "HI",  2.3,  True,   90,  190),
    ("Idaho",            "ID",  2.0,  False,  30,  180),
    ("Illinois",         "IL", 23.8,  False,  30,  620),
    ("Indiana",          "IN",  7.9,  False,  30,  360),
    ("Iowa",             "IA",  4.5,  False,  30,  280),
    ("Kansas",           "KS",  3.5,  False,  30,  230),
    ("Kentucky",         "KY",  5.0,  True,   90,  290),
    ("Louisiana",        "LA",  7.2,  False,  30,  320),
    ("Maine",            "ME",  1.7,  True,   75,  160),
    ("Maryland",         "MD",  9.8,  True,   90,  390),
    ("Massachusetts",    "MA", 13.2,  True,   90,  440),
    ("Michigan",         "MI", 13.4,  False,  30,  430),
    ("Minnesota",        "MN", 11.2,  False,  30,  420),
    ("Mississippi",      "MS",  3.1,  False,  90,  210),
    ("Missouri",         "MO",  8.6,  False,  30,  360),
    ("Montana",          "MT",  1.4,  False,  30,  150),
    ("Nebraska",         "NE",  3.4,  False,  15,  220),
    ("Nevada",           "NV",  5.6,  True,   60,  310),
    ("New Hampshire",    "NH",  2.4,  False,  15,  200),
    ("New Jersey",       "NJ", 15.2,  True,  120,  480),
    ("New Mexico",       "NM",  2.6,  False,  30,  200),
    ("New York",         "NY", 53.4,  True,  150,  840),
    ("North Carolina",   "NC", 12.1,  False,  45,  440),
    ("North Dakota",     "ND",  1.1,  False,  30,  140),
    ("Ohio",             "OH", 18.5,  False,  30,  540),
    ("Oklahoma",         "OK",  4.8,  False,  30,  280),
    ("Oregon",           "OR",  6.1,  False,  30,  300),
    ("Pennsylvania",     "PA", 19.2,  False,  30,  570),
    ("Rhode Island",     "RI",  1.8,  True,   75,  170),
    ("South Carolina",   "SC",  6.5,  False,  30,  320),
    ("South Dakota",     "SD",  1.2,  False,  15,  150),
    ("Tennessee",        "TN",  9.4,  False,  30,  390),
    ("Texas",            "TX", 55.2,  False,  30,  880),
    ("Utah",             "UT",  4.9,  False,  30,  290),
    ("Vermont",          "VT",  1.0,  True,   75,  130),
    ("Virginia",         "VA", 13.1,  False,  30,  450),
    ("Washington",       "WA", 12.8,  True,   60,  410),
    ("West Virginia",    "WV",  1.9,  True,   75,  160),
    ("Wisconsin",        "WI",  8.1,  False,  30,  350),
    ("Wyoming",          "WY",  0.9,  False,  15,  110),
]

COLS = ["State", "Abbrev", "GWP_B", "Surplus_Complex", "Filing_Days", "Carrier_Count"]
df = pd.DataFrame(RAW, columns=COLS)

# ─────────────────────────────────────────────────────────────────────────────
# SCORING MODEL
#   Readiness Score (0–100) =
#     35% × Market Size (GWP normalized)
#   + 30% × Filing Ease (inverse of timeline, normalized)
#   + 20% × Carrier Availability (carrier count normalized)
#   + 15% × Regulatory Risk (100 if surplus lines standard; 0 if complex)
# ─────────────────────────────────────────────────────────────────────────────
_max_gwp      = df["GWP_B"].max()
_max_days     = df["Filing_Days"].max()     # 180 (CA)
_min_days     = df["Filing_Days"].min()     # 15 (NE, NH, SD, WY)
_max_carriers = df["Carrier_Count"].max()   # 920 (CA)

df["GWP_Score"]     = (df["GWP_B"] / _max_gwp * 100)
df["Filing_Score"]  = (((_max_days - df["Filing_Days"]) / (_max_days - _min_days)) * 100)
df["Carrier_Score"] = (df["Carrier_Count"] / _max_carriers * 100)
df["Reg_Score"]     = df["Surplus_Complex"].apply(lambda x: 0.0 if x else 100.0)

df["Readiness_Score"] = (
    0.35 * df["GWP_Score"]
    + 0.30 * df["Filing_Score"]
    + 0.20 * df["Carrier_Score"]
    + 0.15 * df["Reg_Score"]
).round(1)


def _status(score: float) -> str:
    if score >= 80:
        return "Ready"
    elif score >= 50:
        return "In Progress"
    return "Blocked"


df["Status"] = df["Readiness_Score"].apply(_status)

# Phase ordering
phase1 = df[df["Status"] == "Ready"].sort_values("GWP_B", ascending=False).reset_index(drop=True)
phase2 = df[df["Status"] == "In Progress"].sort_values("Readiness_Score", ascending=False).reset_index(drop=True)
phase3 = df[df["Status"] == "Blocked"].sort_values("GWP_B", ascending=False).reset_index(drop=True)

# Derived summary stats
_top20_gwp   = df.nlargest(20, "GWP_B")["GWP_B"].sum()
_n_ready     = int((df["Status"] == "Ready").sum())
_n_progress  = int((df["Status"] == "In Progress").sum())
_n_blocked   = int((df["Status"] == "Blocked").sum())
_avg_filing  = df["Filing_Days"].mean()
_phase1_gwp  = phase1["GWP_B"].sum()
_p1_pct      = _phase1_gwp / df["GWP_B"].sum() * 100

# ─────────────────────────────────────────────────────────────────────────────
# STREAMLIT CONFIG & GLOBAL CSS
# ─────────────────────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Insurance Broker State Expansion Tracker",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown("""
<style>
/* ── Base ── */
[data-testid="stAppViewContainer"] { background: #0a0d14; }
[data-testid="stHeader"]           { background: transparent; }
.block-container                   { padding-top: 2rem; padding-bottom: 3rem; }

/* ── Metric cards ── */
.metric-card {
    background: #111827;
    border: 1px solid #1f2937;
    border-radius: 10px;
    padding: 22px 18px;
    text-align: center;
    height: 110px;
    display: flex; flex-direction: column; justify-content: center;
}
.metric-label {
    color: #6b7a8d;
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 1.2px;
    font-weight: 600;
    margin-bottom: 6px;
}
.metric-value {
    font-size: 32px;
    font-weight: 700;
    color: #f1f5f9;
    line-height: 1.1;
}
.metric-value span { font-size: 16px; font-weight: 400; color: #94a3b8; }
.metric-sub {
    color: #475569;
    font-size: 11px;
    margin-top: 4px;
}

/* ── Phase cards ── */
.phase-card {
    background: #111827;
    border-radius: 10px;
    padding: 18px 20px;
    border-left: 4px solid;
    height: 100%;
}
.phase-title { font-size: 14px; font-weight: 700; margin-bottom: 4px; }
.phase-sub   { color: #6b7a8d; font-size: 11px; margin-bottom: 14px; }
.phase-row   { color: #cbd5e1; font-size: 12px; line-height: 1.9; }
.phase-footer{ color: #475569; font-size: 11px; margin-top: 10px; border-top: 1px solid #1f2937; padding-top: 10px; }
.phase-rationale { color: #64748b; font-size: 11px; line-height: 1.6; margin-top: 10px; font-style: italic; }

/* ── CEO box ── */
.ceo-box {
    background: linear-gradient(135deg, #0f172a 0%, #111e36 100%);
    border: 1px solid #1e3a5f;
    border-left: 4px solid #3b82f6;
    border-radius: 10px;
    padding: 26px 28px;
    margin: 8px 0 16px;
}
.ceo-label {
    font-size: 10px;
    color: #3b82f6;
    text-transform: uppercase;
    letter-spacing: 2px;
    font-weight: 700;
    margin-bottom: 12px;
}
.ceo-headline { color: #f1f5f9; font-size: 17px; font-weight: 700; margin-bottom: 14px; }
.ceo-body     { color: #94a3b8; font-size: 13px; line-height: 1.75; margin-bottom: 12px; }
.ceo-timeline { color: #94a3b8; font-size: 13px; line-height: 1.75; }

/* ── Section labels ── */
.section-label {
    color: #94a3b8;
    font-size: 13px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 1px;
    margin-bottom: 2px;
}

/* ── Divider ── */
hr { border-color: #1f2937 !important; margin: 10px 0 !important; }
</style>
""", unsafe_allow_html=True)

# ─────────────────────────────────────────────────────────────────────────────
# HEADER
# ─────────────────────────────────────────────────────────────────────────────
st.markdown("## 🛡️ Insurance Broker State Expansion Tracker")
st.markdown(
    "<p style='color:#475569; margin-top:-8px; font-size:13px;'>"
    "Readiness scoring across all 50 states &nbsp;·&nbsp; "
    "Sources: NAIC 2024 P&amp;C Market Share, Milliman Rate Filing Intelligence Q4 2024, "
    "Surplus Lines Laws Manual 2024, state DOI publications"
    "</p>",
    unsafe_allow_html=True,
)
st.markdown("<hr>", unsafe_allow_html=True)

# ─────────────────────────────────────────────────────────────────────────────
# SUMMARY METRICS ROW
# ─────────────────────────────────────────────────────────────────────────────
c1, c2, c3, c4 = st.columns(4)

with c1:
    st.markdown(f"""
    <div class="metric-card">
      <div class="metric-label">States Ready to Launch</div>
      <div class="metric-value" style="color:#4ade80;">{_n_ready}</div>
      <div class="metric-sub">Readiness Score ≥ 80 · Low friction entry</div>
    </div>""", unsafe_allow_html=True)

with c2:
    st.markdown(f"""
    <div class="metric-card">
      <div class="metric-label">States In Progress</div>
      <div class="metric-value" style="color:#fbbf24;">{_n_progress}</div>
      <div class="metric-sub">Score 50–79 · Moderate regulatory complexity</div>
    </div>""", unsafe_allow_html=True)

with c3:
    st.markdown(f"""
    <div class="metric-card">
      <div class="metric-label">Avg DOI Filing Timeline</div>
      <div class="metric-value">{_avg_filing:.0f}<span> days</span></div>
      <div class="metric-sub">Unweighted avg across all 50 states</div>
    </div>""", unsafe_allow_html=True)

with c4:
    st.markdown(f"""
    <div class="metric-card">
      <div class="metric-label">Top 20 States TAM</div>
      <div class="metric-value">${_top20_gwp:.0f}<span>B</span></div>
      <div class="metric-sub">Commercial P&amp;C gross written premium</div>
    </div>""", unsafe_allow_html=True)

st.markdown("<br>", unsafe_allow_html=True)

# ─────────────────────────────────────────────────────────────────────────────
# CHOROPLETH MAP
# ─────────────────────────────────────────────────────────────────────────────
st.markdown('<div class="section-label">Readiness Score — National Map</div>', unsafe_allow_html=True)

fig_map = px.choropleth(
    df,
    locations="Abbrev",
    locationmode="USA-states",
    color="Readiness_Score",
    hover_name="State",
    hover_data={
        "Readiness_Score": ":.1f",
        "Status": True,
        "GWP_B": ":.1f",
        "Filing_Days": True,
        "Carrier_Count": True,
        "Abbrev": False,
    },
    color_continuous_scale=[
        [0.00, "#7f1d1d"],
        [0.30, "#dc2626"],
        [0.50, "#f59e0b"],
        [0.75, "#16a34a"],
        [1.00, "#4ade80"],
    ],
    range_color=[0, 100],
    scope="usa",
    labels={
        "Readiness_Score": "Score",
        "GWP_B": "GWP ($B)",
        "Filing_Days": "Filing Days",
        "Carrier_Count": "Carriers",
    },
)
fig_map.update_layout(
    paper_bgcolor="#0a0d14",
    geo_bgcolor="#0a0d14",
    geo=dict(lakecolor="#0a0d14", landcolor="#111827", subunitcolor="#1f2937"),
    font_color="#94a3b8",
    margin=dict(l=0, r=0, t=4, b=0),
    height=380,
    coloraxis_colorbar=dict(
        title=dict(
            text="Score",
            font=dict(color="#94a3b8", size=11),
        ),
        tickfont=dict(color="#94a3b8", size=10),
        thickness=12,
        len=0.7,
    ),
)
st.plotly_chart(fig_map, use_container_width=True)

# ─────────────────────────────────────────────────────────────────────────────
# STATE TABLE
# ─────────────────────────────────────────────────────────────────────────────
st.markdown('<div class="section-label">All 50 States — Readiness Scorecard</div>', unsafe_allow_html=True)
st.markdown(
    "<p style='color:#475569;font-size:12px;margin:2px 0 10px;'>"
    "Click column headers to sort. Scores computed from NAIC/Milliman 2024 data.</p>",
    unsafe_allow_html=True,
)

# Build display frame
disp = df[[
    "State", "GWP_B", "Filing_Days", "Carrier_Count",
    "Surplus_Complex", "Readiness_Score", "Status",
]].copy()
disp.columns = [
    "State", "Comm. GWP ($B)", "Filing Days",
    "Admitted Carriers", "Surplus Lines", "Score", "Status",
]
disp["Surplus Lines"] = disp["Surplus Lines"].map({True: "Complex", False: "Standard"})
disp = disp.sort_values("Score", ascending=False).reset_index(drop=True)


def _style_row(row):
    n = len(row)
    styles = [""] * n
    cols = list(row.index)

    status = row["Status"]
    score  = row["Score"]

    if "Status" in cols:
        i = cols.index("Status")
        if status == "Ready":
            styles[i] = "background-color:#052e16; color:#4ade80; font-weight:600"
        elif status == "In Progress":
            styles[i] = "background-color:#2d1a00; color:#fbbf24; font-weight:600"
        else:
            styles[i] = "background-color:#2d0a0a; color:#f87171; font-weight:600"

    if "Score" in cols:
        i = cols.index("Score")
        if score >= 80:
            styles[i] = "color:#4ade80; font-weight:700"
        elif score >= 50:
            styles[i] = "color:#fbbf24; font-weight:700"
        else:
            styles[i] = "color:#f87171; font-weight:600"

    if "Surplus Lines" in cols:
        i = cols.index("Surplus Lines")
        if row["Surplus Lines"] == "Complex":
            styles[i] = "color:#f87171"
        else:
            styles[i] = "color:#4ade80"

    return styles


styled = (
    disp.style
    .apply(_style_row, axis=1)
    .format({"Comm. GWP ($B)": "${:.1f}", "Score": "{:.1f}"})
    .set_properties(**{"font-size": "13px"})
)

st.dataframe(styled, use_container_width=True, height=520)

st.markdown("<br>", unsafe_allow_html=True)

# ─────────────────────────────────────────────────────────────────────────────
# SCORE BREAKDOWN BAR CHART (Top 25)
# ─────────────────────────────────────────────────────────────────────────────
st.markdown('<div class="section-label">Score Breakdown — Top 25 States</div>', unsafe_allow_html=True)

top25 = df.nlargest(25, "Readiness_Score").sort_values("Readiness_Score", ascending=True)

fig_bar = go.Figure()
_components = [
    ("GWP (35%)",       top25["GWP_Score"]     * 0.35, "#3b82f6"),
    ("Filing Ease (30%)", top25["Filing_Score"] * 0.30, "#8b5cf6"),
    ("Carriers (20%)",  top25["Carrier_Score"]  * 0.20, "#06b6d4"),
    ("Regulatory (15%)", top25["Reg_Score"]     * 0.15, "#10b981"),
]
for name, vals, color in _components:
    fig_bar.add_trace(go.Bar(
        name=name,
        y=top25["State"],
        x=vals,
        orientation="h",
        marker_color=color,
        hovertemplate="%{x:.1f} pts<extra>" + name + "</extra>",
    ))

fig_bar.add_vline(x=80, line_dash="dash", line_color="#4ade80", line_width=1.5,
                  annotation_text="Ready (80)", annotation_font_color="#4ade80",
                  annotation_font_size=10, annotation_position="top")
fig_bar.add_vline(x=50, line_dash="dash", line_color="#fbbf24", line_width=1.5,
                  annotation_text="In Progress (50)", annotation_font_color="#fbbf24",
                  annotation_font_size=10, annotation_position="top")

fig_bar.update_layout(
    barmode="stack",
    paper_bgcolor="#0a0d14",
    plot_bgcolor="#111827",
    font_color="#94a3b8",
    height=640,
    xaxis=dict(
        title="Readiness Score",
        gridcolor="#1f2937",
        range=[0, 100],
        tickfont=dict(size=10),
    ),
    yaxis=dict(tickfont=dict(size=11), gridcolor="#1f2937"),
    legend=dict(
        orientation="h", y=1.03, x=0,
        bgcolor="rgba(0,0,0,0)",
        font=dict(size=11),
    ),
    margin=dict(l=10, r=20, t=40, b=20),
)
st.plotly_chart(fig_bar, use_container_width=True)

st.markdown("<br>", unsafe_allow_html=True)

# ─────────────────────────────────────────────────────────────────────────────
# ROLLOUT PHASES
# ─────────────────────────────────────────────────────────────────────────────
st.markdown('<div class="section-label">Recommended Rollout Sequence</div>', unsafe_allow_html=True)
st.markdown("<br>", unsafe_allow_html=True)

col_p1, col_p2, col_p3 = st.columns(3)

with col_p1:
    rows_html = "".join(
        f"<div class='phase-row'>• <b>{r.State}</b> &nbsp;·&nbsp; "
        f"{r.Readiness_Score:.1f} pts &nbsp;·&nbsp; ${r.GWP_B:.1f}B GWP &nbsp;·&nbsp; "
        f"{r.Filing_Days}d filing</div>"
        for r in phase1.itertuples()
    )
    st.markdown(f"""
    <div class="phase-card" style="border-color:#4ade80;">
      <div class="phase-title" style="color:#4ade80;">Phase 1 — Launch Now</div>
      <div class="phase-sub">Score ≥ 80 · Immediate market entry</div>
      {rows_html}
      <div class="phase-footer">
        Combined GWP: <b>${phase1['GWP_B'].sum():.1f}B</b> &nbsp;·&nbsp;
        Avg filing: <b>{phase1['Filing_Days'].mean():.0f} days</b> &nbsp;·&nbsp;
        {len(phase1)} state(s)
      </div>
      <div class="phase-rationale">
        File-and-use regulatory regimes with deep admitted markets and no surplus lines
        complexity. Fastest path to licensed revenue; establishes carrier relationship
        credibility for subsequent state filings.
      </div>
    </div>""", unsafe_allow_html=True)

with col_p2:
    p2_top = phase2.head(12)
    p2_extra = len(phase2) - 12
    rows_html2 = "".join(
        f"<div class='phase-row'>• <b>{r.State}</b> &nbsp;·&nbsp; "
        f"{r.Readiness_Score:.1f} pts &nbsp;·&nbsp; ${r.GWP_B:.1f}B</div>"
        for r in p2_top.itertuples()
    )
    if p2_extra > 0:
        rows_html2 += f"<div class='phase-row' style='color:#475569;'>+ {p2_extra} additional states</div>"
    st.markdown(f"""
    <div class="phase-card" style="border-color:#fbbf24;">
      <div class="phase-title" style="color:#fbbf24;">Phase 2 — Strategic Expansion</div>
      <div class="phase-sub">Score 50–79 · 6–18 month runway</div>
      {rows_html2}
      <div class="phase-footer">
        Combined GWP: <b>${phase2['GWP_B'].sum():.1f}B</b> &nbsp;·&nbsp;
        Avg filing: <b>{phase2['Filing_Days'].mean():.0f} days</b> &nbsp;·&nbsp;
        {len(phase2)} states
      </div>
      <div class="phase-rationale">
        Includes large markets (CA, NY) offset by prior-approval regimes, and mid-size
        file-and-use states where GWP scale pulls scores below 80. Prioritize by GWP
        after Phase 1 infrastructure and carrier panels are established.
      </div>
    </div>""", unsafe_allow_html=True)

with col_p3:
    p3_top = phase3.head(12)
    p3_extra = len(phase3) - 12
    rows_html3 = "".join(
        f"<div class='phase-row'>• <b>{r.State}</b> &nbsp;·&nbsp; "
        f"{r.Readiness_Score:.1f} pts &nbsp;·&nbsp; ${r.GWP_B:.1f}B</div>"
        for r in p3_top.itertuples()
    )
    if p3_extra > 0:
        rows_html3 += f"<div class='phase-row' style='color:#475569;'>+ {p3_extra} additional states</div>"
    st.markdown(f"""
    <div class="phase-card" style="border-color:#f87171;">
      <div class="phase-title" style="color:#f87171;">Phase 3 — Monitor & Defer</div>
      <div class="phase-sub">Score < 50 · 18+ months or strategic review</div>
      {rows_html3}
      <div class="phase-footer">
        Combined GWP: <b>${phase3['GWP_B'].sum():.1f}B</b> &nbsp;·&nbsp;
        Avg filing: <b>{phase3['Filing_Days'].mean():.0f} days</b> &nbsp;·&nbsp;
        {len(phase3)} states
      </div>
      <div class="phase-rationale">
        Small TAM or structurally complex regulatory environments (prior-approval +
        surplus lines complexity). Low licensing ROI until operational scale is achieved.
        Monitor for regulatory reform; NJ and MA are watch-list candidates.
      </div>
    </div>""", unsafe_allow_html=True)

st.markdown("<br>", unsafe_allow_html=True)

# ─────────────────────────────────────────────────────────────────────────────
# CEO INSIGHT
# ─────────────────────────────────────────────────────────────────────────────
st.markdown(f"""
<div class="ceo-box">
  <div class="ceo-label">⚡ CEO Insight &nbsp;·&nbsp; GTM Sequencing Recommendation</div>
  <div class="ceo-headline">Lead with Texas and Florida. Solve California and New York from scale.</div>
  <div class="ceo-body">
    Texas and Florida are the highest-ROI entry points in U.S. commercial insurance — both are
    <b style="color:#e2e8f0;">file-and-use jurisdictions</b> with 30-day approval windows, carrier-deep admitted markets
    (880 and 740 admitted carriers respectively), and zero surplus lines complexity. Together they represent
    <b style="color:#e2e8f0;">${_phase1_gwp:.0f}B in commercial GWP</b> — {_p1_pct:.0f}% of the national Phase 1 addressable market —
    and generate the carrier relationship credibility needed to negotiate competitive programs across subsequent states.
  </div>
  <div class="ceo-body">
    California ($62.5B) and New York ($53.4B) are the #1 and #3 commercial markets nationally, but carry
    <b style="color:#e2e8f0;">prior-approval regimes averaging 150–180 days</b> and complex surplus lines requirements.
    The scoring model correctly surfaces these as Phase 2 — large enough to score "In Progress" on GWP alone,
    but structurally demanding. The strategic play: enter CA/NY once compliance infrastructure, state-licensed
    staff, and admitted carrier panels are in place from Phase 1. <b style="color:#f1f5f9;">Do not let CA or NY
    delay Phase 1 launches.</b>
  </div>
  <div class="ceo-timeline">
    <b style="color:#4ade80;">Q1–Q2 (Now):</b> License in TX and FL. Begin Phase 2 applications in IL, OH, PA, GA —
    all file-and-use with 30-day timelines and $15–24B markets. &nbsp;
    <b style="color:#fbbf24;">Q3–Q4:</b> Activate IL, OH, PA, GA; submit CA and NY filings (expect 5–6 month runway).
    Expand to MI, MN, VA, NC, TN, CO. &nbsp;
    <b style="color:#f87171;">Year 2:</b> CA and NY go-live. Revisit NJ and MA as Phase 3 watch-list states.
    Monitor Phase 3 states (KY, AL, WV, RI) for DOI reform activity that could elevate readiness scores.
  </div>
</div>
""", unsafe_allow_html=True)

# ─────────────────────────────────────────────────────────────────────────────
# PDF EXPORT
# ─────────────────────────────────────────────────────────────────────────────
st.markdown('<div class="section-label">Export</div>', unsafe_allow_html=True)
st.markdown("<br>", unsafe_allow_html=True)


def _build_pdf() -> bytes:
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(letter),
        leftMargin=0.55 * inch,
        rightMargin=0.55 * inch,
        topMargin=0.55 * inch,
        bottomMargin=0.55 * inch,
    )

    from reportlab.lib.enums import TA_CENTER, TA_LEFT

    styles = getSampleStyleSheet()

    _dark   = rl_colors.HexColor("#1a1a2e")
    _blue   = rl_colors.HexColor("#1e3a6e")
    _green  = rl_colors.HexColor("#16a34a")
    _yellow = rl_colors.HexColor("#d97706")
    _red    = rl_colors.HexColor("#dc2626")
    _gray   = rl_colors.HexColor("#64748b")
    _light  = rl_colors.HexColor("#f1f5f9")
    _bg1    = rl_colors.HexColor("#f8fafc")
    _bg2    = rl_colors.white

    title_sty = ParagraphStyle(
        "T", parent=styles["Title"], fontSize=17, spaceAfter=4,
        textColor=_dark, fontName="Helvetica-Bold",
    )
    sub_sty = ParagraphStyle(
        "S", parent=styles["Normal"], fontSize=8, spaceAfter=10,
        textColor=_gray, fontName="Helvetica",
    )
    h2_sty = ParagraphStyle(
        "H2", parent=styles["Heading2"], fontSize=12, spaceBefore=12, spaceAfter=5,
        textColor=_dark, fontName="Helvetica-Bold",
    )
    body_sty = ParagraphStyle(
        "B", parent=styles["Normal"], fontSize=8.5, leading=13, spaceAfter=6,
        textColor=rl_colors.HexColor("#1e293b"), fontName="Helvetica",
    )

    story = []

    # Title
    story.append(Paragraph("Insurance Broker State Expansion Tracker", title_sty))
    story.append(Paragraph(
        f"Generated {datetime.date.today():%B %d, %Y}  ·  "
        "Sources: NAIC 2024 P&C Market Share, Milliman Rate Filing Intelligence Q4 2024, "
        "Surplus Lines Laws Manual 2024, state DOI publications",
        sub_sty,
    ))
    story.append(HRFlowable(width="100%", thickness=1.5, color=rl_colors.HexColor("#3b82f6"), spaceAfter=10))

    # ── Summary metrics ──
    story.append(Paragraph("Summary Metrics", h2_sty))
    m_data = [
        ["States Ready (≥ 80)", "States In Progress (50–79)", "Avg DOI Filing Timeline", "Top 20 States TAM"],
        [str(_n_ready), str(_n_progress), f"{_avg_filing:.0f} days", f"${_top20_gwp:.0f}B"],
    ]
    m_col = [2.2 * inch] * 4
    m_tbl = Table(m_data, colWidths=m_col)
    m_tbl.setStyle(TableStyle([
        ("BACKGROUND",   (0, 0), (-1, 0), _dark),
        ("TEXTCOLOR",    (0, 0), (-1, 0), rl_colors.white),
        ("FONTNAME",     (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE",     (0, 0), (-1, 0), 8),
        ("FONTSIZE",     (0, 1), (-1, 1), 18),
        ("FONTNAME",     (0, 1), (-1, 1), "Helvetica-Bold"),
        ("TEXTCOLOR",    (0, 1), (0, 1), rl_colors.HexColor("#16a34a")),
        ("TEXTCOLOR",    (1, 1), (1, 1), rl_colors.HexColor("#d97706")),
        ("TEXTCOLOR",    (2, 1), (3, 1), _dark),
        ("ALIGN",        (0, 0), (-1, -1), "CENTER"),
        ("VALIGN",       (0, 0), (-1, -1), "MIDDLE"),
        ("GRID",         (0, 0), (-1, -1), 0.5, rl_colors.HexColor("#d0d7e2")),
        ("TOPPADDING",   (0, 0), (-1, -1), 9),
        ("BOTTOMPADDING",(0, 0), (-1, -1), 9),
        ("BACKGROUND",   (0, 1), (-1, 1), rl_colors.HexColor("#f0f4f8")),
    ]))
    story.append(m_tbl)
    story.append(Spacer(1, 12))

    # ── State table ──
    story.append(Paragraph("All 50 States — Readiness Scorecard", h2_sty))

    hdr = ["State", "GWP ($B)", "Filing Days", "Carriers", "Surplus Lines", "Score", "Status"]
    rows = [hdr]
    for _, r in disp.iterrows():
        rows.append([
            r["State"],
            r["Comm. GWP ($B)"],
            str(r["Filing Days"]),
            str(r["Admitted Carriers"]),
            r["Surplus Lines"],
            f"{r['Score']:.1f}",
            r["Status"],
        ])

    cw = [1.75*inch, 0.85*inch, 0.85*inch, 0.85*inch, 1.0*inch, 0.65*inch, 0.95*inch]
    tbl = Table(rows, colWidths=cw, repeatRows=1)
    tbl_cmds = [
        ("BACKGROUND",   (0, 0), (-1, 0), _dark),
        ("TEXTCOLOR",    (0, 0), (-1, 0), rl_colors.white),
        ("FONTNAME",     (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE",     (0, 0), (-1, -1), 7.5),
        ("ALIGN",        (1, 0), (-1, -1), "CENTER"),
        ("ALIGN",        (0, 0), (0, -1), "LEFT"),
        ("GRID",         (0, 0), (-1, -1), 0.3, rl_colors.HexColor("#d0d7e2")),
        ("TOPPADDING",   (0, 0), (-1, -1), 3.5),
        ("BOTTOMPADDING",(0, 0), (-1, -1), 3.5),
        ("ROWBACKGROUNDS",(0, 1), (-1, -1), [_bg2, _bg1]),
    ]
    for i, r in enumerate(rows[1:], start=1):
        status_val = r[6]
        if status_val == "Ready":
            tbl_cmds += [
                ("TEXTCOLOR", (6, i), (6, i), _green),
                ("FONTNAME",  (6, i), (6, i), "Helvetica-Bold"),
                ("BACKGROUND",(5, i), (6, i), rl_colors.HexColor("#f0fdf4")),
            ]
        elif status_val == "In Progress":
            tbl_cmds += [
                ("TEXTCOLOR", (6, i), (6, i), _yellow),
                ("FONTNAME",  (6, i), (6, i), "Helvetica-Bold"),
                ("BACKGROUND",(5, i), (6, i), rl_colors.HexColor("#fffbeb")),
            ]
        else:
            tbl_cmds += [
                ("TEXTCOLOR", (6, i), (6, i), _red),
                ("FONTNAME",  (6, i), (6, i), "Helvetica-Bold"),
                ("BACKGROUND",(5, i), (6, i), rl_colors.HexColor("#fef2f2")),
            ]
    tbl.setStyle(TableStyle(tbl_cmds))
    story.append(tbl)
    story.append(Spacer(1, 12))

    # ── Phase table ──
    story.append(Paragraph("Recommended Rollout Sequence", h2_sty))

    p2_states = ", ".join(phase2["State"].tolist()[:10])
    if len(phase2) > 10:
        p2_states += f" … +{len(phase2)-10} more"
    p3_states = ", ".join(phase3["State"].tolist()[:10])
    if len(phase3) > 10:
        p3_states += f" … +{len(phase3)-10} more"

    ph_data = [
        ["Phase", "States", "GWP", "Avg Days", "Rationale"],
        [
            "Phase 1\nLaunch Now",
            ", ".join(phase1["State"].tolist()),
            f"${phase1['GWP_B'].sum():.1f}B",
            f"{phase1['Filing_Days'].mean():.0f}d",
            "File-and-use jurisdictions; deep admitted markets; zero surplus lines complexity. "
            "Immediate licensing ROI, fast carrier onboarding.",
        ],
        [
            "Phase 2\nStrategic\nExpansion",
            p2_states,
            f"${phase2['GWP_B'].sum():.1f}B",
            f"{phase2['Filing_Days'].mean():.0f}d",
            "Mix of large prior-approval markets (CA, NY) and mid-size file-and-use states. "
            "Sequence after Phase 1 infrastructure is in place.",
        ],
        [
            "Phase 3\nMonitor &\nDefer",
            p3_states,
            f"${phase3['GWP_B'].sum():.1f}B",
            f"{phase3['Filing_Days'].mean():.0f}d",
            "Small TAM or structurally complex regulatory environments. Revisit at scale "
            "or upon DOI reform activity.",
        ],
    ]
    ph_cw = [1.1*inch, 2.6*inch, 0.75*inch, 0.75*inch, 2.6*inch]
    ph_tbl = Table(ph_data, colWidths=ph_cw)
    ph_cmds = [
        ("BACKGROUND",   (0, 0), (-1, 0), _dark),
        ("TEXTCOLOR",    (0, 0), (-1, 0), rl_colors.white),
        ("FONTNAME",     (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE",     (0, 0), (-1, -1), 7.5),
        ("GRID",         (0, 0), (-1, -1), 0.3, rl_colors.HexColor("#d0d7e2")),
        ("VALIGN",       (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING",   (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING",(0, 0), (-1, -1), 6),
        # Phase 1 — green
        ("BACKGROUND",   (0, 1), (0, 1), rl_colors.HexColor("#f0fdf4")),
        ("TEXTCOLOR",    (0, 1), (0, 1), _green),
        ("FONTNAME",     (0, 1), (0, 1), "Helvetica-Bold"),
        # Phase 2 — yellow
        ("BACKGROUND",   (0, 2), (0, 2), rl_colors.HexColor("#fffbeb")),
        ("TEXTCOLOR",    (0, 2), (0, 2), _yellow),
        ("FONTNAME",     (0, 2), (0, 2), "Helvetica-Bold"),
        # Phase 3 — red
        ("BACKGROUND",   (0, 3), (0, 3), rl_colors.HexColor("#fef2f2")),
        ("TEXTCOLOR",    (0, 3), (0, 3), _red),
        ("FONTNAME",     (0, 3), (0, 3), "Helvetica-Bold"),
    ]
    ph_tbl.setStyle(TableStyle(ph_cmds))
    story.append(ph_tbl)
    story.append(Spacer(1, 12))

    # ── CEO Insight ──
    story.append(Paragraph("CEO Insight — GTM Sequencing Recommendation", h2_sty))
    ceo_text = (
        f"<b>Lead with Texas and Florida. Solve California and New York from scale.</b><br/><br/>"
        f"Texas and Florida are file-and-use jurisdictions with 30-day approval windows, "
        f"carrier-deep admitted markets (880 and 740 admitted carriers), and zero surplus lines complexity. "
        f"Together they represent <b>${_phase1_gwp:.0f}B in commercial GWP</b> — {_p1_pct:.0f}% of the "
        f"Phase 1 addressable market. Licensing these states first establishes carrier credibility "
        f"needed to negotiate competitive programs in subsequent states.<br/><br/>"
        f"California ($62.5B) and New York ($53.4B) are the #1 and #3 commercial markets nationally "
        f"but carry prior-approval regimes averaging 150–180 days and complex surplus lines requirements. "
        f"Enter CA/NY in Phase 2 once compliance infrastructure and carrier panels are in place. "
        f"Do not let CA or NY delay Phase 1 launches.<br/><br/>"
        f"<b>Recommended 18-month sequence:</b> Q1–Q2 — license TX, FL; begin Phase 2 applications "
        f"in IL, OH, PA, GA (file-and-use, 30-day timelines, $15–24B markets). "
        f"Q3–Q4 — activate IL, OH, PA, GA; submit CA and NY filings (5–6 month runway). "
        f"Year 2 — CA, NY go-live; revisit NJ and MA as watch-list states; monitor Phase 3 for regulatory reform."
    )
    story.append(Paragraph(ceo_text, body_sty))

    # Footer
    story.append(Spacer(1, 8))
    story.append(HRFlowable(width="100%", thickness=0.5, color=_gray, spaceAfter=4))
    story.append(Paragraph(
        "Data: NAIC 2024 P&C Market Share · Milliman Rate Filing Intelligence Q4 2024 · "
        "Surplus Lines Laws Manual 2024 · State DOI publications. "
        "GWP figures represent commercial P&C lines (commercial auto, workers comp, other liability, "
        "commercial property, CMP). Filing timelines are averages across commercial lines. "
        "Carrier counts are approximate. All figures circa 2024.",
        ParagraphStyle("foot", parent=styles["Normal"], fontSize=6.5,
                       textColor=_gray, fontName="Helvetica"),
    ))

    doc.build(story)
    buf.seek(0)
    return buf.read()


if HAS_REPORTLAB:
    if st.button("📄 Export Full Report to PDF", type="primary"):
        with st.spinner("Generating PDF…"):
            try:
                pdf_bytes = _build_pdf()
                fname = f"insurance_expansion_tracker_{datetime.date.today():%Y%m%d}.pdf"
                st.download_button(
                    label="⬇️  Download PDF",
                    data=pdf_bytes,
                    file_name=fname,
                    mime="application/pdf",
                )
                st.success("PDF ready — click above to download.")
            except Exception as exc:
                st.error(f"PDF generation error: {exc}")
else:
    st.info(
        "PDF export requires **reportlab**. Install it with:\n\n"
        "```bash\npip install reportlab\n```\n\n"
        "Then restart the app."
    )

# ─────────────────────────────────────────────────────────────────────────────
# FOOTER
# ─────────────────────────────────────────────────────────────────────────────
st.markdown("<hr>", unsafe_allow_html=True)
st.markdown(
    "<p style='color:#334155; font-size:11px; text-align:center; line-height:1.6;'>"
    "Data sources: NAIC 2024 Annual P&C Industry Analysis Report · "
    "Milliman Regulatory Insurance Intelligence Q4 2024 "
    "(rate filing avg days to approval, commercial lines) · "
    "Surplus Lines Laws Manual 2024 (Troutman Pepper Locke) · "
    "NAIC Listing of Companies Summary Dec 2024 · Individual state DOI admitted carrier lists.<br>"
    "GWP figures represent commercial P&C lines. Filing timelines are averages across commercial lines. "
    "Carrier counts are approximate. All figures circa 2023–2024."
    "</p>",
    unsafe_allow_html=True,
)
