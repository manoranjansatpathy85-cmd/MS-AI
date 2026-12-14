
import streamlit as st
import pandas as pd
import time
from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo
from sahiapi import SahiAPI

st.set_page_config(page_title="MS AI Trading", layout="wide")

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


def find_index(instruments, name):
    if name == "NIFTY 50":
        matches = [
            x for x in instruments
            if str(x.get("company_name", "")).strip().lower()
            == "nifty 50"
        ]
    else:
        matches = [
            x for x in instruments
            if "sensex" in str(
                x.get("company_name", "")
            ).strip().lower()
        ]
    return matches


def price(value):
    if value is None:
        return None
    return float(value) / 100


def get_candle_df(api, instrument_id):
    now_ms = int(time.time() * 1000)

    result = api.get_candles(
        instrument_id,
        "1m",
        now_ms - 90 * 60 * 1000,
        now_ms,
        include_partial=True
    )

    candles = result.get("candles", [])

    if len(candles) < 25:
        return None

    df = pd.DataFrame(
        candles,
        columns=[
            "Time", "Open", "High",
            "Low", "Close", "Volume"
        ]
    )

    df = df.sort_values("Time").reset_index(drop=True)

    for col in ["Open", "High", "Low", "Close"]:
        df[col] = df[col] / 100

    df["EMA9"] = df["Close"].ewm(
        span=9, adjust=False
    ).mean()

    df["EMA20"] = df["Close"].ewm(
        span=20, adjust=False
    ).mean()

    return df


def fresh_timestamp(timestamp):
    if not timestamp:
        return False

    age = int(time.time() * 1000) - int(timestamp)

    return 0 <= age <= 180000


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

        if len(matches) != 1:
            st.error(
                "Index का सही और एकमात्र रिकॉर्ड नहीं मिला।"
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
        quote = quote_data["data"].get(str(index_id))

        if quote and quote.get("last_trade_price"):
            st.metric(
                market + " Latest Price",
                "₹" + format(
                    price(quote["last_trade_price"]), ",.2f"
                )
            )

        st.divider()
        st.subheader("EMA 9 / EMA 20")

        underlying_df = get_candle_df(api, index_id)

        if underlying_df is None:
            st.warning("EMA के लिए पर्याप्त डेटा नहीं है।")
            st.stop()

        last = underlying_df.iloc[-1]

        a, b = st.columns(2)
        a.metric("EMA 9", f"₹{last['EMA9']:,.2f}")
        b.metric("EMA 20", f"₹{last['EMA20']:,.2f}")

        st.divider()
        st.subheader("Option Chain")

        expiries = api.get_option_expiries(
            index_id
        ).get("expiries", [])

        if not expiries:
            st.warning("Expiry उपलब्ध नहीं है।")
            st.stop()

        expiry = st.selectbox(
            "Expiry Date",
            expiries
        )

        if st.button("Load Option Chain"):
            chain = api.get_option_chain(
                index_id, expiry
            )

            strikes = chain.get("strikes", [])
            underlying_price = chain.get("last_price")

            if not strikes or not underlying_price:
                st.warning("Option Chain डेटा उपलब्ध नहीं है।")
            else:
                atm = underlying_price / 100

                selected = sorted(
                    strikes,
                    key=lambda x: abs(
                        x["strike"] / 100 - atm
                    )
                )[:11]

                rows = []

                for item in selected:
                    ce = item.get("ce") or {}
                    pe = item.get("pe") or {}

                    rows.append({
                        "Strike": item["strike"] / 100,
                        "CE Premium": (
                            f"₹{price(ce['last_trade_price']):.2f}"
                            if ce.get("last_trade_price") is not None
                            else "N/A"
                        ),
                        "CE OI": ce.get("open_interest"),
                        "PE Premium": (
                            f"₹{price(pe['last_trade_price']):.2f}"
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
            "AI Signal जाँचने के लिए नीचे बटन दबाएँ। "
            "यह केवल Paper Signal बनाएगा।"
        )

        if st.button("🔍 CHECK AI SIGNAL", type="primary"):

            signal = "NO TRADE"
            reason = "सभी शर्तों की पुष्टि नहीं हुई।"
            option_type = ""
            strike_value = None
            entry = None
            sl = None
            target1 = None
            target2 = None

            try:
                if not market_is_open():
                    reason = "Market बंद है। अगले Trading Session में जाँचें।"

                elif underlying_df is None:
                    reason = "Underlying Candle Data उपलब्ध नहीं।"

                elif not fresh_timestamp(last["Time"]):
                    reason = "Underlying Market Data पुराना है।"

                else:
                    chain = api.get_option_chain(
                        index_id, expiry
                    )

                    strikes = chain.get("strikes", [])
                    atm = chain.get("last_price", 0) / 100

                    if not strikes or atm <= 0:
                        reason = "Option Chain उपलब्ध नहीं।"
                    else:
                        atm_row = min(
                            strikes,
                            key=lambda x: abs(
                                x["strike"] / 100 - atm
                            )
                        )

                        candidates = []

                        for side in ["CE", "PE"]:

                            leg = atm_row.get(side) or {}

                            option_id = leg.get("instrument_id")
                            premium_raw = leg.get("last_trade_price")
                            oi = leg.get("open_interest")
                            prev_oi = leg.get("prev_open_interest")
                            trade_time = leg.get("last_trade_time")

                            if not option_id or not premium_raw:
                                continue

                            if oi is None or prev_oi is None:
                                continue

                            if int(oi) <= int(prev_oi):
                                continue

                            if not fresh_timestamp(trade_time):
                                continue

                            option_df = get_candle_df(
                                api, int(option_id)
                            )

                            if option_df is None:
                                continue

                            opt_last = option_df.iloc[-1]
                            opt_previous = option_df.iloc[-2]

                            if not fresh_timestamp(opt_last["Time"]):
                                continue

                            premium = price(premium_raw)

                            if premium is None or premium <= 10:
                                continue

                            underlying_up = (
                                last["EMA9"] > last["EMA20"]
                                and last["Close"] > last["EMA9"]
                            )

                            underlying_down = (
                                last["EMA9"] < last["EMA20"]
                                and last["Close"] < last["EMA9"]
                            )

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
                            option_type = chosen["side"]
                            strike_value = chosen["strike"]
                            entry = chosen["premium"]
                            sl = round(entry - 10, 2)
                            target1 = round(entry + 20, 2)
                            target2 = round(entry + 30, 2)
                            reason = (
                                "EMA trend, option momentum और OI "
                                "की शर्तें पूरी हुईं।"
                            )

                        elif len(candidates) > 1:
                            reason = (
                                "CE और PE दोनों में संकेत मिले। "
                                "इसलिए NO TRADE।"
                            )
                        else:
                            reason = (
                                "EMA, Premium, OI और Fresh Data "
                                "की सभी शर्तें एक साथ पूरी नहीं हुईं।"
                            )

            except Exception as e:
                reason = "Signal जाँच में समस्या: " + str(e)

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

            if signal.startswith("BUY"):
                st.success(signal)
                st.metric("Entry Premium", f"₹{entry:.2f}")
                st.metric("Stop Loss", f"₹{sl:.2f}")
                st.metric("Target 1", f"₹{target1:.2f}")
                st.metric("Target 2", f"₹{target2:.2f}")
            else:
                st.warning("NO TRADE")
            
            st.write(reason)

        st.divider()
        st.subheader("📋 Paper Signal Record")

        st.write(
            "Total Checked Signals:",
            len(st.session_state.signal_log)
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
                data=log_df.to_csv(index=False).encode("utf-8"),
                file_name="MS_AI_Signal_History.csv",
                mime="text/csv"
            )

        st.caption(
            "Last checked: "
            + datetime.now(IST).strftime("%d-%m-%Y %H:%M:%S")
        )

    except Exception as e:
        st.error("Sahi API Error: " + str(e))

else:
    st.warning("पहले Connect to Sahi पर टैप करें।")
