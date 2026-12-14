
import streamlit as st
import pandas as pd
import time
from datetime import datetime
from sahiapi import SahiAPI

st.set_page_config(page_title="MS AI Trading", layout="wide")

st.title("🚀 MS AI – Trading Dashboard")
st.caption("NIFTY 50 | SENSEX | CE / PE")

st.info("Market data only. कोई वास्तविक BUY/SELL ऑर्डर नहीं लगेगा।")

st.subheader("Trading Rules")
c1, c2, c3 = st.columns(3)
c1.metric("Stop Loss", "10 Points")
c2.metric("Target 1", "+20 Points")
c3.metric("Target 2", "+30 Points")


@st.cache_resource
def connect_sahi(key_id, secret):
    return SahiAPI.from_credentials(
        key_id=key_id,
        secret=secret
    )


def find_index(instruments, name):

    if name == "NIFTY 50":
        matches = [
            row for row in instruments
            if str(row.get("company_name", "")).strip().lower()
            == "nifty 50"
        ]

    else:
        matches = [
            row for row in instruments
            if "sensex" in str(
                row.get("company_name", "")
            ).strip().lower()
        ]

    return matches


def rupees(value):
    if value is None:
        return None
    return float(value) / 100


if st.button("Connect to Sahi"):
    st.session_state["connected"] = True


if st.session_state.get("connected", False):

    try:
        key_id = st.secrets["SAHI_API_KEY_ID"]
        secret = st.secrets["SAHI_API_SECRET"]

        api = connect_sahi(key_id, secret)

        st.success("Sahi API Connected Successfully!")

        instruments = api.get_instruments()

        market = st.selectbox(
            "Market चुनें",
            ["NIFTY 50", "SENSEX"]
        )

        index_matches = find_index(instruments, market)

        if len(index_matches) == 0:
            st.error("इस Index का सही रिकॉर्ड नहीं मिला।")

            candidates = [
                {
                    "company_name": row.get("company_name"),
                    "id": row.get("id"),
                    "exchange": row.get("exchange"),
                    "instrument_type": row.get("instrument_type")
                }
                for row in instruments
                if any(
                    word in str(row.get("company_name", "")).lower()
                    for word in ["nifty", "sensex"]
                )
            ]

            st.write("Index Records की जाँच:")
            st.dataframe(
                pd.DataFrame(candidates),
                use_container_width=True,
                hide_index=True
            )

            st.stop()

        if len(index_matches) > 1:
            st.warning("एक से अधिक Index रिकॉर्ड मिले हैं।")
            st.dataframe(
                pd.DataFrame(index_matches),
                use_container_width=True
            )
            st.stop()

        index_row = index_matches[0]
        index_id = int(index_row["id"])

        st.caption(
            "Selected Index: "
            + str(index_row.get("company_name"))
            + " | Instrument ID: "
            + str(index_id)
        )

        quote_data = api.get_quotes(index_id)
        quote = quote_data["data"].get(str(index_id))

        if quote and quote.get("last_trade_price") is not None:

            price = rupees(quote["last_trade_price"])

            st.subheader(market + " Latest Market Price")
            st.metric(market, f"₹{price:,.2f}")

        else:
            st.warning("Market Price उपलब्ध नहीं है।")

        st.divider()
        st.subheader("EMA 9 / EMA 20")

        now_ms = int(time.time() * 1000)

        candles_data = api.get_candles(
            index_id,
            "1m",
            now_ms - 6 * 60 * 60 * 1000,
            now_ms,
            include_partial=True
        )

        candles = candles_data.get("candles", [])

        if len(candles) >= 20:

            df = pd.DataFrame(
                candles,
                columns=[
                    "Time",
                    "Open",
                    "High",
                    "Low",
                    "Close",
                    "Volume"
                ]
            )

            df = df.sort_values("Time")
            df["Close"] = df["Close"] / 100

            df["EMA 9"] = df["Close"].ewm(
                span=9,
                adjust=False
            ).mean()

            df["EMA 20"] = df["Close"].ewm(
                span=20,
                adjust=False
            ).mean()

            last = df.iloc[-1]

            e1, e2 = st.columns(2)

            e1.metric(
                "EMA 9",
                f"₹{last['EMA 9']:,.2f}"
            )

            e2.metric(
                "EMA 20",
                f"₹{last['EMA 20']:,.2f}"
            )

            if last["EMA 9"] > last["EMA 20"]:
                st.success("EMA Trend: Positive")

            elif last["EMA 9"] < last["EMA 20"]:
                st.warning("EMA Trend: Negative")

            else:
                st.info("EMA Trend: Neutral")

        else:
            st.warning("EMA के लिए पर्याप्त Candle Data नहीं मिला।")

        st.divider()
        st.subheader("Option Chain – CE / PE")

        expiries_data = api.get_option_expiries(index_id)
        expiries = expiries_data.get("expiries", [])

        if expiries:

            expiry = st.selectbox(
                "Expiry Date",
                expiries
            )

            if st.button("Load Option Chain"):

                chain = api.get_option_chain(
                    index_id,
                    expiry
                )

                strikes = chain.get("strikes", [])

                if strikes:

                    underlying_price = chain.get("last_price")

                    if underlying_price:
                        atm = underlying_price / 100

                        strikes = sorted(
                            strikes,
                            key=lambda x: abs(
                                x["strike"] / 100 - atm
                            )
                        )[:11]

                    rows = []

                    for item in strikes:

                        ce = item.get("ce") or {}
                        pe = item.get("pe") or {}

                        rows.append({
                            "Strike": item["strike"] / 100,
                            "CE Premium": (
                                f"₹{rupees(ce.get('last_trade_price')):.2f}"
                                if ce.get("last_trade_price") is not None
                                else "N/A"
                            ),
                            "CE OI": ce.get("open_interest"),
                            "PE Premium": (
                                f"₹{rupees(pe.get('last_trade_price')):.2f}"
                                if pe.get("last_trade_price") is not None
                                else "N/A"
                            ),
                            "PE OI": pe.get("open_interest")
                        })

                    st.dataframe(
                        pd.DataFrame(rows),
                        use_container_width=True,
                        hide_index=True
                    )

                else:
                    st.warning("Option Chain डेटा उपलब्ध नहीं है।")

        else:
            st.warning("इस Index की Expiry उपलब्ध नहीं है।")

        st.caption(
            "Last checked: "
            + datetime.now().strftime("%d-%m-%Y %H:%M:%S")
        )

    except Exception as e:

        st.error("Sahi API Error: " + str(e))

else:
    st.warning("पहले Connect to Sahi पर टैप करें।")
