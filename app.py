import streamlit as st
from datetime import datetime

st.set_page_config(
    page_title="MS AI Trading",
    page_icon="📈",
    layout="wide"
)

st.title("📈 MS AI")
st.subheader("Indian Market Intelligence System")

st.caption("NIFTY 50 | SENSEX | CE | PE")

col1, col2 = st.columns(2)

with col1:
    st.metric("NIFTY 50", "Demo Mode", "Live data pending")

with col2:
    st.metric("SENSEX", "Demo Mode", "Live data pending")

st.divider()

st.subheader("Trading Signal")

market = st.selectbox(
    "Select Market",
    ["NIFTY 50", "SENSEX"]
)

option = st.selectbox(
    "Option Type",
    ["CE", "PE"]
)

st.info("Waiting for live market data...")

st.subheader("Risk Management")

st.write("Stop Loss: 10 Premium Points")
st.write("Target 1: +20 Premium Points")
st.write("Target 2: +30 Premium Points")

st.warning(
    "DEMO MODE: No real trading signals or orders."
)

st.caption(
    "MS AI | Created for Indian Options Market"
)
