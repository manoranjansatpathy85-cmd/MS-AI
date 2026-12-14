
import streamlit as st
import requests

st.set_page_config(
    page_title="MS AI Trading",
    page_icon="📈",
    layout="wide"
)

st.title("📈 MS AI")
st.subheader("Indian Market Intelligence System")
st.write("NIFTY 50 | SENSEX | CE | PE")

st.divider()

st.subheader("Sahi API Connection")

if st.button("Connect to Sahi"):
    try:
        key_id = st.secrets["SAHI_API_KEY_ID"]
        secret = st.secrets["SAHI_API_SECRET"]

        response = requests.post(
            "https://apis.sahi.com/api/v1/apikeys/token",
            json={
                "key_id": key_id,
                "secret": secret,
                "scopes": ["marketdata.read"]
            },
            timeout=20
        )

        if response.status_code == 200:
            data = response.json()
            if data.get("access_token"):
                st.success("Sahi API Connected Successfully!")
                st.write("Market data permission:", data.get("scope"))
                st.write("Token expiry:", data.get("expires_at"))
            else:
                st.error("Access token not received.")
        else:
            st.error("Connection failed. Please check API approval and credentials.")

    except Exception as e:
        st.error("Connection error: " + str(e))

st.divider()

st.subheader("Trading Rules")
st.write("Stop Loss: 10 Premium Points")
st.write("Target 1: +20 Points")
st.write("Target 2: +30 Points")

st.warning("Testing Mode: No real orders will be placed.")

st.caption("MS AI | NIFTY 50 & SENSEX")
