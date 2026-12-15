
import streamlit as st
import pandas as pd
import time
import plotly.graph_objects as go
from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo
from sahiapi import SahiAPI

st.set_page_config(page_title="MS AI Trading", layout="wide")
IST = ZoneInfo("Asia/Kolkata")

st.title("🚀 MS AI – Trading Dashboard")
st.caption("NIFTY 50 | SENSEX | CE / PE")
st.warning("PAPER TEST ONLY: केवल Signal मिलेगा। कोई वास्तविक ऑर्डर नहीं लगेगा।")

c1, c2, c3 = st.columns(3)
c1.metric("Stop Loss", "10 Points")
c2.metric("Target 1", "+20 Points")
c3.metric("Target 2", "+30 Points")


@st.cache_resource
def connect_sahi(key_id, secret):
    return SahiAPI.from_credentials(key_id=key_id, secret=secret)


def rupees(value):
    if value is None:
        return None
    return float(value) / 100


def display_value(value, digits=4):
    if value is None:
        return "Not Available"
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return "Not Available"


def find_index(instruments, market):
    if market == "NIFTY 50":
        target_id, target_name = "10854", "nifty 50"
    else:
        target_id, target_name = "736320", "sensex"

    return [
        row for row in instruments
        if str(row.get("id")) == target_id
        and str(row.get("company_name", "")).strip().lower()
        == target_name
    ]


def get_candles_df(api, instrument_id, interval):
    now_ms = int(time.time() * 1000)
    days = 10 if interval == "15m" else 5

    result = api.get_candles(
        int(instrument_id),
        interval,
        now_ms - days * 24 * 60 * 60 * 1000,
        now_ms,
        include_partial=True
    )

    candles = result.get("candles", [])

    if not candles:
        return None

    df = pd.DataFrame(
        candles,
        columns=["Time", "Open", "High", "Low", "Close", "Volume"]
    )

    for col in ["Time", "Open", "High", "Low", "Close", "Volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(
        subset=["Time", "Open", "High", "Low", "Close"]
    )

    df = (
        df.sort_values("Time")
        .drop_duplicates(subset=["Time"])
        .reset_index(drop=True)
    )

    if df.empty:
        return None

    for col in ["Open", "High", "Low", "Close"]:
        df[col] = df[col] / 100

    df["EMA9"] = df["Close"].ewm(span=9, adjust=False).mean()
    df["EMA20"] = df["Close"].ewm(span=20, adjust=False).mean()

    df["DateTime"] = (
        pd.to_datetime(df["Time"], unit="ms", utc=True)
        .dt.tz_convert(IST)
    )

    return df


def fresh_data(timestamp, max_age=900000):
    try:
        age = int(time.time() * 1000) - int(timestamp)
        return 0 <= age <= max_age
    except (TypeError, ValueError):
        return False


def market_is_open():
    now = datetime.now(IST)
    return (
        now.weekday() < 5
        and dt_time(9, 15) <= now.time() <= dt_time(15, 30)
    )


def show_chart(df, title, marker=None):
    if df is None or df.empty:
        st.warning(title + " का डेटा उपलब्ध नहीं है।")
        return

    view = df.tail(150)
    fig = go.Figure()

    fig.add_trace(go.Candlestick(
        x=view["DateTime"],
        open=view["Open"],
        high=view["High"],
        low=view["Low"],
        close=view["Close"],
        name="Candles"
    ))

    fig.add_trace(go.Scatter(
        x=view["DateTime"],
        y=view["EMA9"],
        mode="lines",
        name="EMA 9"
    ))

    fig.add_trace(go.Scatter(
        x=view["DateTime"],
        y=view["EMA20"],
        mode="lines",
        name="EMA 20"
    ))

    if marker:
        fig.add_trace(go.Scatter(
            x=[view.iloc[-1]["DateTime"]],
            y=[view.iloc[-1]["Close"]],
            mode="markers+text",
            text=[marker],
            textposition="top center",
            name="Paper Signal",
            marker={"size": 14, "symbol": "star"}
        ))

    fig.update_layout(
        title=title,
        height=450,
        xaxis_rangeslider_visible=False,
        xaxis_title="Time",
        yaxis_title="Price"
    )

    st.plotly_chart(fig, use_container_width=True)


def get_greek_rows(strikes):
    rows = []

    for item in strikes:
        ce = item.get("ce") or {}
        pe = item.get("pe") or {}

        ce_greeks = ce.get("greeks") or {}
        pe_greeks = pe.get("greeks") or {}

        row = {
            "Strike": display_value(rupees(item.get("strike")), 2),

            "CE Premium": display_value(
                rupees(ce.get("last_trade_price")), 2
            ),
            "CE IV (%)": display_value(
                ce.get("implied_volatility"), 2
            ),
            "CE Delta": display_value(ce_greeks.get("delta")),
            "CE Gamma": display_value(ce_greeks.get("gamma")),
            "CE Theta": display_value(ce_greeks.get("theta")),
            "CE Vega": display_value(ce_greeks.get("vega")),

            "PE Premium": display_value(
                rupees(pe.get("last_trade_price")), 2
            ),
            "PE IV (%)": display_value(
                pe.get("implied_volatility"), 2
            ),
            "PE Delta": display_value(pe_greeks.get("delta")),
            "PE Gamma": display_value(pe_greeks.get("gamma")),
            "PE Theta": display_value(pe_greeks.get("theta")),
            "PE Vega": display_value(pe_greeks.get("vega"))
        }

        rows.append(row)

    return rows


def count_greeks(strikes):
    counts = {
        "CE": {"Delta": 0, "Gamma": 0, "Theta": 0, "Vega": 0, "IV": 0},
        "PE": {"Delta": 0, "Gamma": 0, "Theta": 0, "Vega": 0, "IV": 0}
    }

    for item in strikes:
        for side in ["CE", "PE"]:
            leg = item.get(side.lower()) or {}
            greeks = leg.get("greeks") or {}

            for name in ["Delta", "Gamma", "Theta", "Vega"]:
                if greeks.get(name.lower()) is not None:
                    counts[side][name] += 1

            if leg.get("implied_volatility") is not None:
                counts[side]["IV"] += 1

    return counts


if "connected" not in st.session_state:
    st.session_state.connected = False

if "signal_log" not in st.session_state:
    st.session_state.signal_log = []

if "last_signal" not in st.session_state:
    st.session_state.last_signal = None

if "greeks_chain" not in st.session_state:
    st.session_state.greeks_chain = None

if "greeks_chain_key" not in st.session_state:
    st.session_state.greeks_chain_key = None


if st.button("Connect to Sahi"):
    st.session_state.connected = True


if not st.session_state.connected:
    st.info("पहले Connect to Sahi पर टैप करें।")
    st.stop()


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
        st.error(market + " का सही Index रिकॉर्ड नहीं मिला।")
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
    quote = quote_data.get("data", {}).get(str(index_id))

    if quote and quote.get("last_trade_price") is not None:
        st.metric(
            market + " Latest Price",
            f"₹{rupees(quote['last_trade_price']):,.2f}"
        )
    else:
        st.warning("Index Price उपलब्ध नहीं है।")

    st.divider()
    st.header("📊 Live Charts")
    st.info("15 मिनट = Trend Confirmation | 5 मिनट = Entry Signal")

    with st.spinner("5 मिनट और 15 मिनट का डेटा लोड हो रहा है..."):
        df_5m = get_candles_df(api, index_id, "5m")
        df_15m = get_candles_df(api, index_id, "15m")

    if df_5m is None or len(df_5m) < 20:
        st.warning("5 मिनट के EMA के लिए पर्याप्त Candle Data नहीं मिला।")
        st.stop()

    if df_15m is None or len(df_15m) < 20:
        st.warning("15 मिनट के EMA के लिए पर्याप्त Candle Data नहीं मिला।")
        st.stop()

    last_5m = df_5m.iloc[-1]
    last_15m = df_15m.iloc[-1]

    st.subheader("EMA 9 / EMA 20")

    col5, col15 = st.columns(2)

    with col5:
        st.markdown("**5 Minute**")
        st.metric("EMA 9", f"₹{last_5m['EMA9']:,.2f}")
        st.metric("EMA 20", f"₹{last_5m['EMA20']:,.2f}")

    with col15:
        st.markdown("**15 Minute**")
        st.metric("EMA 9", f"₹{last_15m['EMA9']:,.2f}")
        st.metric("EMA 20", f"₹{last_15m['EMA20']:,.2f}")

    bullish_15m = (
        last_15m["EMA9"] > last_15m["EMA20"]
        and last_15m["Close"] > last_15m["EMA9"]
    )

    bearish_15m = (
        last_15m["EMA9"] < last_15m["EMA20"]
        and last_15m["Close"] < last_15m["EMA9"]
    )

    if bullish_15m:
        st.success("15 Minute Trend: BULLISH")
    elif bearish_15m:
        st.warning("15 Minute Trend: BEARISH")
    else:
        st.info("15 Minute Trend: NEUTRAL")

    st.caption("5m Latest Candle: " + str(last_5m["DateTime"]))
    st.caption("15m Latest Candle: " + str(last_15m["DateTime"]))

    st.divider()
    st.subheader("Option Chain – CE / PE")

    expiries_data = api.get_option_expiries(index_id)
    expiries = expiries_data.get("expiries", [])

    if not expiries:
        st.warning("Expiry उपलब्ध नहीं है।")
        st.stop()

    expiry = st.selectbox("Expiry Date", expiries)

    chain_key = (market, index_id, expiry)

    if st.button("Load Option Chain + Greeks Test"):
        with st.spinner("Option Chain और Greeks डेटा जाँचा जा रहा है..."):
            chain = api.get_option_chain(index_id, expiry)

            st.session_state.greeks_chain = chain
            st.session_state.greeks_chain_key = chain_key

    saved_chain = st.session_state.greeks_chain
    saved_key = st.session_state.greeks_chain_key

    if saved_chain is not None and saved_key == chain_key:
        strikes = saved_chain.get("strikes", [])
        underlying_price = saved_chain.get("last_price")

        if not strikes or underlying_price is None:
            st.warning("Option Chain डेटा उपलब्ध नहीं है।")
        else:
            atm = underlying_price / 100

            selected = sorted(
                strikes,
                key=lambda item: abs(item["strike"] / 100 - atm)
            )[:11]

            st.success("Option Chain सफलतापूर्वक लोड हुई।")

            st.subheader("📋 Option Chain Data")

            basic_rows = []

            for item in selected:
                ce = item.get("ce") or {}
                pe = item.get("pe") or {}

                basic_rows.append({
                    "Strike": rupees(item.get("strike")),
                    "CE Premium": (
                        rupees(ce["last_trade_price"])
                        if ce.get("last_trade_price") is not None
                        else None
                    ),
                    "CE OI": ce.get("open_interest"),
                    "PE Premium": (
                        rupees(pe["last_trade_price"])
                        if pe.get("last_trade_price") is not None
                        else None
                    ),
                    "PE OI": pe.get("open_interest")
                })

            st.dataframe(
                pd.DataFrame(basic_rows),
                use_container_width=True,
                hide_index=True
            )

            st.divider()
            st.header("🧪 Greeks Data Test")

            st.caption(
                "ATM के आसपास के 11 strikes में CE और PE Greeks की उपलब्धता जाँची जा रही है।"
            )

            counts = count_greeks(selected)

            st.subheader("CE Greeks Availability")

            ce_cols = st.columns(5)

            for col, name in zip(
                ce_cols,
                ["Delta", "Gamma", "Theta", "Vega", "IV"]
            ):
                col.metric(
                    name,
                    f"{counts['CE'][name]} / {len(selected)}"
                )

            st.subheader("PE Greeks Availability")

            pe_cols = st.columns(5)

            for col, name in zip(
                pe_cols,
                ["Delta", "Gamma", "Theta", "Vega", "IV"]
            ):
                col.metric(
                    name,
                    f"{counts['PE'][name]} / {len(selected)}"
                )

            total_available = sum(counts["CE"].values()) + sum(
                counts["PE"].values()
            )

            total_possible = len(selected) * 10

            if total_available == total_possible:
                st.success("सभी चुने हुए CE और PE Greeks उपलब्ध हैं।")
            elif total_available > 0:
                st.warning(
                    "कुछ Greeks उपलब्ध हैं और कुछ Not Available हैं।"
                )
            else:
                st.error(
                    "इन 11 strikes में Greeks की कोई वैल्यू नहीं मिली।"
                )

            st.subheader("Detailed Greeks Values")

            greek_rows = get_greek_rows(selected)

            st.dataframe(
                pd.DataFrame(greek_rows),
                use_container_width=True,
                hide_index=True
            )

            st.caption(
                "IV प्रतिशत में है। Greeks की values Sahi API के response से ली गई हैं।"
            )

            st.info(
                "यह केवल डेटा उपलब्धता की जाँच है। अभी Greeks का इस्तेमाल BUY CE / BUY PE Signal में नहीं किया जा रहा है।"
            )

    elif saved_chain is not None:
        st.info(
            "Market या Expiry बदल गई है। नया Option Chain + Greeks Test लोड करें।"
        )

    st.divider()
    st.header("🤖 MS AI Signal System")
    st.info("15 मिनट Trend + 5 मिनट Entry Confirmation")

    if st.button("🔍 CHECK AI SIGNAL", type="primary"):
        signal = "NO TRADE"
        reason = "सभी शर्तें पूरी नहीं हुईं।"
        chosen = None

        try:
            if not market_is_open():
                reason = "Market बंद है। अगले Trading Session में जाँचें।"

            elif not fresh_data(last_5m["Time"], 12 * 60 * 1000):
                reason = "5 मिनट का Index Candle Data पुराना है।"

            elif not fresh_data(last_15m["Time"], 22 * 60 * 1000):
                reason = "15 मिनट का Index Candle Data पुराना है।"

            else:
                bullish_5m = (
                    last_5m["EMA9"] > last_5m["EMA20"]
                    and last_5m["Close"] > last_5m["EMA9"]
                )

                bearish_5m = (
                    last_5m["EMA9"] < last_5m["EMA20"]
                    and last_5m["Close"] < last_5m["EMA9"]
                )

                chain = api.get_option_chain(index_id, expiry)

                strikes = chain.get("strikes", [])
                atm_price = chain.get("last_price")

                if not strikes or atm_price is None:
                    reason = "Option Chain उपलब्ध नहीं है।"

                else:
                    atm = atm_price / 100

                    atm_row = min(
                        strikes,
                        key=lambda item: abs(item["strike"] / 100 - atm)
                    )

                    candidates = []

                    for side in ["CE", "PE"]:
                        leg = atm_row.get(side.lower()) or {}

                        option_id = leg.get("instrument_id")
                        premium_raw = leg.get("last_trade_price")
                        trade_time = leg.get("last_trade_time")
                        oi = leg.get("open_interest")
                        prev_oi = leg.get("prev_open_interest")
                        volume = leg.get("volume_today")

                        if not option_id or premium_raw is None:
                            continue

                        if trade_time is None or not fresh_data(
                            trade_time, 5 * 60 * 1000
                        ):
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
                            api, int(option_id), "5m"
                        )

                        if option_df is None or len(option_df) < 20:
                            continue

                        opt_last = option_df.iloc[-1]
                        opt_previous = option_df.iloc[-2]

                        if not fresh_data(
                            opt_last["Time"], 12 * 60 * 1000
                        ):
                            continue

                        if (
                            pd.isna(opt_last["Volume"])
                            or float(opt_last["Volume"]) <= 0
                        ):
                            continue

                        option_up = (
                            opt_last["EMA9"] > opt_last["EMA20"]
                            and opt_last["Close"] > opt_previous["Close"]
                        )

                        if side == "CE":
                            valid = (
                                bullish_15m
                                and bullish_5m
                                and option_up
                            )
                        else:
                            valid = (
                                bearish_15m
                                and bearish_5m
                                and option_up
                            )

                        if valid:
                            candidates.append({
                                "side": side,
                                "strike": atm_row["strike"] / 100,
                                "premium": premium
                            })

                    if len(candidates) == 1:
                        chosen = candidates[0]
                        signal = "BUY " + chosen["side"]

                        reason = (
                            "15m Trend, 5m Entry, Option EMA और OI की "
                            "शर्तें पूरी हुईं।"
                        )

                    elif len(candidates) > 1:
                        reason = (
                            "एक से अधिक संकेत मिले। इसलिए NO TRADE।"
                        )

                    else:
                        reason = (
                            "Trend, Entry, Premium, OI और Fresh Data "
                            "की सभी शर्तें पूरी नहीं हुईं।"
                        )

        except Exception as e:
            reason = "Signal जाँच में API समस्या: " + str(e)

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
            "Time": datetime.now(IST).strftime("%d-%m-%Y %H:%M:%S"),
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
            st.session_state.last_signal = {
                "market": market,
                "signal": signal
            }

            st.s
