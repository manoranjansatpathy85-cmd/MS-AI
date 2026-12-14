
import streamlit as st
import pandas as pd
import time
from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo
from sahiapi import SahiAPI

st.set_page_config(
    page_title="MS AI Trading",
    layout="wide"
)

IST = ZoneInfo("Asia/Kolkata")

st.title("🚀 MS AI – AI Trading Signal")
st.caption("NIFTY 50 | SENSEX | CE / PE")

st.warning(
    "PAPER TEST ONLY: कोई वास्तविक BUY/SELL ऑर्डर नहीं लगेगा।"
)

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
        return None
    return float(value) / 100


def find_index(instruments, market):

    if market == "NIFTY 50":
        matches = [
            row for row in instruments
            if str(row.get("company_name", "")).strip().lower()
            == "nifty 50"
            and str(row.get("exchange", "")).upper() == "NSE"
        ]

    else:
        matches = [
            row for row in instruments
            if "sensex" in str(
                row.get("company_name", "")
            ).lower()
            and str(row.get("exchange", "")).upper() == "BSE"
        ]

    index_matches = [
        row for row in matches
        if str(row.get("instrument_type", "")).upper()
        in ["IDX", "INDEX"]
    ]

    if index_matches:
        return index_matches

    return matches


def get_candles_df(api, instrument_id):

    now_ms = int(time.time() * 1000)

    result = api.get_candles(
        int(instrument_id),
        "1m",
        now_ms - 5 * 24 * 60 * 60 * 1000,
        now_ms,
        include_partial=True
    )

    candles = result.get("candles", [])

    if not candles:
        return None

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

    df = df.sort_values("Time").reset_index(drop=True)

    for col in ["Open", "High", "Low", "Close"]:
        df[col] = df[col] / 100

    df["EMA9"] = df["Close"].ewm(
        span=9,
        adjust=False
    ).mean()

    df["EMA20"] = df["Close"].ewm(
        span=20,
        adjust=False
    ).mean()

    return df


def fresh_data(timestamp, max_age=180000):

    if timestamp is None:
        return False

    try:
        age = int(time.time() * 1000) - int(timestamp)
        return 0 <= age <= max_age
    except Exception:
        return False


def market_is_open():

    now = datetime.now(IST)

    if now.weekday() >= 5:
        return False

    return (
        dt_time(9, 15)
        <= now.time()
        <= dt_time(15, 30)
    )


if "connected" not in st.session_state:
    st.session_state.connected = False

if "signal_log" not in st.session_state:
    st.session_state.signal_log = []


if st.button("Connect to Sahi"):
    st.session_state.connected = True


if st.session_state.connected:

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

        matches = find_index(instruments, market)

        if len(matches) == 0:

            st.error(
                market + " का Index रिकॉर्ड नहीं मिला।"
            )

            st.stop()

        if len(matches) > 1:

            st.error(
                "एक से अधिक Index रिकॉर्ड मिले हैं। "
                "गलत रिकॉर्ड चुनने से बचने के लिए आगे नहीं बढ़े।"
            )

            st.dataframe(
                pd.DataFrame(matches),
                use_container_width=True
            )

            st.stop()

        index_row = matches[0]
        index_id = int(index_row["id"])

        st.caption(
            "Selected Index: "
            + str(index_row.get("company_name"))
            + " | Instrument ID: "
            + str(index_id)
        )

        quote_data = api.get_quotes(index_id)

        quote = quote_data.get(
            "data", {}
        ).get(str(index_id))

        if quote and quote.get("last_trade_price") is not None:

            index_price = rupees(
                quote["last_trade_price"]
            )

            st.metric(
                market + " Latest Price",
                f"₹{index_price:,.2f}"
            )

        else:
            st.warning("Index Price उपलब्ध नहीं है।")

        st.divider()
        st.subheader("EMA 9 / EMA 20")

        underlying_df = get_candles_df(
            api,
            index_id
        )

        if underlying_df is None or len(underlying_df) < 20:

            st.warning(
                "EMA के लिए पर्याप्त Historical Candle Data नहीं मिला।"
            )

            st.stop()

        last = underlying_df.iloc[-1]

        e1, e2 = st.columns(2)

        e1.metric(
            "EMA 9",
            f"₹{last['EMA9']:,.2f}"
        )

        e2.metric(
            "EMA 20",
            f"₹{last['EMA20']:,.2f}"
        )

        if last["EMA9"] > last["EMA20"]:
            st.success("EMA Trend: Positive")

        elif last["EMA9"] < last["EMA20"]:
            st.warning("EMA Trend: Negative")

        else:
            st.info("EMA Trend: Neutral")

        st.caption(
            "Latest Candle Time: "
            + datetime.fromtimestamp(
                int(last["Time"]) / 1000,
                IST
            ).strftime("%d-%m-%Y %H:%M:%S")
        )

        st.divider()
        st.subheader("Option Chain – CE / PE")

        expiries_data = api.get_option_expiries(
            index_id
        )

        expiries = expiries_data.get("expiries", [])

        if not expiries:
            st.warning("Expiry उपलब्ध नहीं है।")
            st.stop()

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

            if not strikes:

                st.warning(
                    "Option Chain डेटा उपलब्ध नहीं है।"
                )

            else:

                atm_price = chain.get("last_price")

                if atm_price is None:

                    st.warning(
                        "Underlying Price उपलब्ध नहीं है।"
                    )

                else:

                    atm = atm_price / 100

                    selected_strikes = sorted(
                        strikes,
                        key=lambda x: abs(
                            x["strike"] / 100 - atm
                        )
                    )[:11]

                    rows = []

                    for item in selected_strikes:

                        ce = item.get("ce") or {}
                        pe = item.get("pe") or {}

                        rows.append({
                            "Strike": item["strike"] / 100,

                            "CE Premium": (
                                f"₹{rupees(ce['last_trade_price']):.2f}"
                                if ce.get("last_trade_price") is not None
                                else "N/A"
                            ),

                            "CE OI": ce.get("open_interest"),

                            "PE Premium": (
                                f"₹{rupees(pe['last_trade_price']):.2f}"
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

        st.divider()
        st.subheader("🤖 MS AI Signal System")

        st.info(
            "CHECK AI SIGNAL दबाकर Paper Signal जाँचें।"
        )

        if st.button(
            "🔍 CHECK AI SIGNAL",
            type="primary"
        ):

            signal = "NO TRADE"
            reason = "सभी शर्तें पूरी नहीं हुईं।"

            chosen = None

            try:

                if not market_is_open():

                    reason = (
                        "Market बंद है। "
                        "अगले Trading Session में जाँचें।"
                    )

                elif not fresh_data(last["Time"]):

                    reason = (
                        "Index Candle Data पुराना है।"
                    )

                elif float(last["Volume"]) <= 0:

                    reason = (
                        "Index की Latest Candle में Volume नहीं है।"
                    )

                else:

                    chain = api.get_option_chain(
                        index_id,
                        expiry
                    )

                    strikes = chain.get("strikes", [])
                    atm_price = chain.get("last_price")

                    if not strikes or atm_price is None:

                        reason = "Option Chain उपलब्ध नहीं है।"

                    else:

                        atm = atm_price / 100

                        atm_row = min(
                            strikes,
                            key=lambda x: abs(
                                x["strike"] / 100 - atm
                            )
                        )

                        candidates = []

                        underlying_up = (
                            last["EMA9"] > last["EMA20"]
                            and last["Close"] > last["EMA9"]
                        )

                        underlying_down = (
                            last["EMA9"] < last["EMA20"]
                            and last["Close"] < last["EMA9"]
                        )

                        for side in ["CE", "PE"]:

                            leg = atm_row.get(side.lower()) or {}

                            option_id = leg.get("instrument_id")
                            premium_raw = leg.get("last_trade_price")
                            trade_time = leg.get("last_trade_time")

                            oi = leg.get("open_interest")
                            prev_oi = leg.get("prev_open_interest")
                            volume = leg.get("volume_today")

                            if not option_id:
                                continue

                            if premium_raw is None:
                                continue

                            if trade_time is None:
                                continue

                            if not fresh_data(trade_time):
                                continue

                            if oi is None or prev_oi is None:
                                continue

                            if int(oi) <= int(prev_oi):
                                continue

                            if not volume or int(volume) <= 0:
                                continue

                            premium = rupees(premium_raw)

                            if premium is None or premium <= 10:
                                continue

                            option_df = get_candles_df(
                                api,
                                int(option_id)
                            )

                            if option_df is None:
                                continue

                            if len(option_df) < 20:
                                continue

                            opt_last = option_df.iloc[-1]
                            opt_previous = option_df.iloc[-2]

                            if not fresh_data(opt_last["Time"]):
                                continue

                            if float(opt_last["Volume"]) <= 0:
                                continue

                            option_up = (
                                opt_last["EMA9"] > opt_last["EMA20"]
                                and opt_last["Close"] > opt_previous["Close"]
                            )

                            if side == "CE":
                                valid = underlying_up and option_up
                            else:
                                valid = underlying_down and option_up

                            if valid:

                                candidates.append({
                                    "side": side,
                                    "strike": atm_row["strike"] / 100,
                                    "premium": premium,
                                    "oi": oi
                                })

                        if len(candidates) == 1:

                            chosen = candidates[0]

                            signal = "BUY " + chosen["side"]

                            reason = (
                                "Index EMA, Option EMA, "
                                "Premium और OI की शर्तें पूरी हुईं।"
                            )

                        elif len(candidates) > 1:

                            reason = (
                                "एक से अधिक संकेत मिले। "
                                "इसलिए NO TRADE।"
                            )

                        else:

                            reason = (
                                "EMA, Premium, OI और Fresh Data "
                                "की सभी शर्तें पूरी नहीं हुईं।"
                            )

            except Exception as e:

                reason = (
                    "Signal जाँच में API समस्या: "
                    + str(e)
                )

            entry = None
            sl = None
            target1 = None
            target2 = None
            strike_value = None

            if chosen:

                entry = chosen["premium"]
                strike_value = chosen["strike"]

                sl = round(entry - 10, 2)
                target1 = round(entry + 20, 2)
                target2 = round(entry + 30, 2)

            record = {
                "Time": datetime.now(IST).strftime(
                    "%d-%m-%Y %H:%M:%S"
                ),

                "Market": market,
                "Expiry": expiry,
                "Signal": signal,
                "Strike": strike_value,
                "Entry": entry,
                "Stop Loss": sl,
                "Target 1": target1,
                "Target 2": target2,
                "Reason": reason
            }

            st.session_state.signal_log.append(record)

            if chosen:

                st.success(signal)

                st.write(
                    "Strike:",
                    strike_value
                )

                st.metric(
                    "Entry Premium",
                    f"₹{entry:.2f}"
                )

                st.metric(
                    "Stop Loss",
                    f"₹{sl:.2f}"
                )

                st.metric(
                    "Target 1",
                    f"₹{target1:.2f}"
                )

                st.metric(
                    "Target 2",
                    f"₹{target2:.2f}"
                )

            else:

                st.warning("NO TRADE")

            st.write("कारण:", reason)

        st.divider()
        st.subheader("📋 Paper Signal History")

        total = len(st.session_state.signal_log)

        st.metric(
            "Total Checked Signals",
            total
        )

        if st.session_state.signal_log:

            log_df = pd.DataFrame(
                st.session_state.signal_log
            )

            st.dataframe(
                log_df,
                use_container_width=True,
                hide_index=True
            )

            st.download_button(
                "Download Signal History CSV",

                data=log_df.to_csv(
                    index=False
                ).encode("utf-8"),

                file_name="MS_AI_Signal_History.csv",
                mime="text/csv"
            )

        st.caption(
            "Last checked: "
            + datetime.now(IST).strftime(
                "%d-%m-%Y %H:%M:%S"
            )
        )

    except Exception as e:

        st.error(
            "Sahi API Error: " + str(e)
        )

else:

    st.warning(
        "पहले Connect to Sahi पर टैप करें।"
    )
