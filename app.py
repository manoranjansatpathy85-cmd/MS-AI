
import streamlit as st
import pandas as pd
import time
from datetime import datetime
from sahiapi import SahiAPI

st.set_page_config(page_title="MS AI Trading", layout="wide")

st.title("🚀 MS AI – Trading Dashboard")
st.caption("NIFTY 50 | SENSEX | CE / PE")

st.info("Market data only. अभी कोई वास्तविक BUY/SELL ऑर्डर नहीं लगेगा।")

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


def rupees(value):
    if value is None:
        return "डेटा उपलब्ध नहीं"
    return f"₹{value / 100:.2f}"


def find_index(instruments, name):
    for row in instruments:
        company = str(row.get("company_name", "")).lower()
        symbol = str(row.get("symbol", "")).lower()

        if name == "NIFTY 50" and (
            "nifty 50" in company or "nifty 50" in symbol
        ):
            return row

        if name == "SENSEX" and (
            "sensex" in company or "sensex" in symbol
        ):
            return row

    return None


if st.button("Connect to Sahi"):
    st.session_state["connected"] = True


if st.session_state.get("connected", False):
    try:
        key_id = st.secrets["SAHI_API_KEY_ID"]
        secret = st.secrets["SAHI_API_SECRET"]

        api = connect_sahi(key_id, secret)
        st.success("Sahi API Connected Successfully!")

        instruments = api.get_instruments()

        matches = []

        for row in instruments:
            name = str(row.get("company_name", "")).lower()
            symbol = str(row.get("symbol", "")).lower()

            if (
                "nifty 50" in name
                or "sensex" in name
                or "nifty 50" in symbol
                or "sensex" in symbol
            ):
                matches.append({
                    "id": row.get("id"),
                    "symbol": row.get("symbol"),
                    "company_name": row.get("company_name"),
                    "exchange": row.get("exchange"),
                    "segment": row.get("segment"),
                    "instrument_type": row.get("instrument_type")
                })

        st.write("NIFTY / SENSEX Instruments:", matches)

        market = st.selectbox(
            "Market चुनें",
            ["NIFTY 50", "SENSEX"]
        )

        index_row = find_index(instruments, market)

        if index_row is None:
            st.error("Index Scrip Master में नहीं मिला।")
            st.stop()

        index_id = int(index_row["id"])

        quote_data = api.get_quotes(index_id)
        quote = quote_data["data"].get(str(index_id))

        if quote:
            price = quote.get("last_trade_price")
            st.subheader(market + " Live Market Price")
            st.metric(market, rupees(price))
        else:
            st.warning("अभी Index का भाव उपलब्ध नहीं है।")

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
                    "Time", "Open", "High",
                    "Low", "Close", "Volume"
                ]
            )

            df = df.sort_values("Time")
            df["Close"] = df["Close"] / 100

            df["EMA 9"] = df["Close"].ewm(
                span=9, adjust=False
            ).mean()

            df["EMA 20"] = df["Close"].ewm(
                span=20, adjust=False
            ).mean()

            last = df.iloc[-1]

            e1, e2 = st.columns(2)
            e1.metric("EMA 9", f"₹{last['EMA 9']:.2f}")
            e2.metric("EMA 20", f"₹{last['EMA 20']:.2f}")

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

        expiries = api.get_option_expiries(index_id).get(
            "expiries", []
        )

        if expiries:
            expiry = st.selectbox("Expiry Date", expiries)

            if st.button("Load Option Chain"):
                chain = api.get_option_chain(index_id, expiry)

                strikes = chain.get("strikes", [])
                underlying_price = chain.get("last_price")

                if strikes:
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
                            "CE Premium": rupees(
                                ce.get("last_trade_price")
                            ),
                            "CE OI": ce.get("open_interest"),
                            "PE Premium": rupees(
                                pe.get("last_trade_price")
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
        st.error("API Error: " + str(e))
        st.info("API Key approval और Secrets की जाँच करें।")

else:
    st.warning("पहले Connect to Sahi पर टैप करें।")
