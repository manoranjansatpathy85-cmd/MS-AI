
import streamlit as st
import pandas as pd
import time
import plotly.graph_objects as go

from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo
from sahiapi import SahiAPI


# ==========================================
# MS AI - PAPER SIGNAL DASHBOARD
# ==========================================

st.set_page_config(
    page_title="MS AI Trading",
    layout="wide"
)

IST = ZoneInfo("Asia/Kolkata")

st.title("🚀 MS AI – Trading Signal Dashboard")
st.caption("NIFTY 50 | SENSEX | CE / PE")

st.warning(
    "PAPER TEST ONLY: यह सिस्टम केवल Signal देगा। "
    "कोई वास्तविक BUY/SELL Order नहीं लगाएगा।"
)


# ==========================================
# TRADING RULES
# ==========================================

st.subheader("Trading Rules")

c1, c2, c3 = st.columns(3)

c1.metric("Stop Loss", "10 Points")
c2.metric("Target 1", "+20 Points")
c3.metric("Target 2", "+30 Points")


# ==========================================
# API CONNECTION
# ==========================================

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


# ==========================================
# FIND INDEX
# ==========================================

def find_index(instruments, market):

    if market == "NIFTY 50":
        target_id = "10854"
        target_name = "nifty 50"
    else:
        target_id = "736320"
        target_name = "sensex"

    return [
        row for row in instruments
        if str(row.get("id")) == target_id
        and str(row.get("company_name", "")).strip().lower()
        == target_name
    ]


# ==========================================
# GET CANDLES
# ==========================================

def get_candles_df(api, instrument_id, interval):

    now_ms = int(time.time() * 1000)

    if interval == "5m":
        days = 5
    elif interval == "15m":
        days = 10
    else:
        days = 5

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
        columns=[
            "Time",
            "Open",
            "High",
            "Low",
            "Close",
            "Volume"
        ]
    )

    df["Time"] = pd.to_numeric(
        df["Time"], errors="coerce"
    )

    for col in [
        "Open", "High", "Low", "Close", "Volume"
    ]:
        df[col] = pd.to_numeric(
            df[col], errors="coerce"
        )

    df = df.dropna(
        subset=["Time", "Open", "High", "Low", "Close"]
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

    df["DateTime"] = pd.to_datetime(
        df["Time"],
        unit="ms",
        utc=True
    ).dt.tz_convert("Asia/Kolkata")

    return df


# ==========================================
# DATA FRESHNESS
# ==========================================

def fresh_data(timestamp, max_age=600000):

    if timestamp is None:
        return False

    try:
        age = int(time.time() * 1000) - int(timestamp)
        return 0 <= age <= max_age
    except Exception:
        return False


# ==========================================
# MARKET HOURS
# ==========================================

def market_is_open():

    now = datetime.now(IST)

    if now.weekday() >= 5:
        return False

    return (
        dt_time(9, 15)
        <= now.time()
        <= dt_time(15, 30)
    )


# ==========================================
# CANDLESTICK CHART
# ==========================================

def show_chart(df, title, signal_marker=None):

    if df is None or df.empty:
        st.warning(title + " का Chart Data उपलब्ध नहीं है।")
        return

    chart_df = df.tail(150)

    fig = go.Figure()

    fig.add_trace(
        go.Candlestick(
            x=chart_df["DateTime"],
            open=chart_df["Open"],
            high=chart_df["High"],
            low=chart_df["Low"],
            close=chart_df["Close"],
            name="Candles"
        )
    )

    fig.add_trace(
        go.Scatter(
            x=chart_df["DateTime"],
            y=chart_df["EMA9"],
            mode="lines",
            name="EMA 9",
            line=dict(width=2)
        )
    )

    fig.add_trace(
        go.Scatter(
            x=chart_df["DateTime"],
            y=chart_df["EMA20"],
            mode="lines",
            name="EMA 20",
            line=dict(width=2)
        )
    )

    if signal_marker:

        fig.add_trace(
            go.Scatter(
                x=[chart_df.iloc[-1]["DateTime"]],
                y=[chart_df.iloc[-1]["Close"]],
                mode="markers+text",
                name="Paper Signal",
                text=[signal_marker],
                textposition="top center",
                marker=dict(size=14, symbol="star")
            )
        )

    fig.update_layout(
        title=title,
        xaxis_title="Time",
        yaxis_title="Index Price",
        height=500,
        xaxis_rangeslider_visible=False,
        legend=dict(orientation="h")
    )

    st.plotly_chart(
        fig,
        use_container_width=True
    )


# ==========================================
# SESSION DATA
# ==========================================

if "connected" not in st.session_state:
    st.session_state.connected = False

if "signal_log" not in st.session_state:
    st.session_state.signal_log = []

if "last_signal" not in st.session_state:
    st.session_state.last_signal = None


# ==========================================
# CONNECT BUTTON
# ==========================================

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
                market + " का सही Index रिकॉर्ड नहीं मिला।"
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

        # ==================================
        # LIVE INDEX PRICE
        # ==================================

        quote_data = api.get_quotes(index_id)

        quote = quote_data.get(
            "data", {}
        ).get(str(index_id))

        if quote and quote.get("last_trade_price") is not None:

            st.metric(
                market + " Latest Price",
                f"₹{rupees(quote['last_trade_price']):,.2f}"
            )

        else:
            st.warning("Index Price उपलब्ध नहीं है।")


        # ==================================
        # 5 MINUTE AND 15 MINUTE DATA
        # ==================================

        st.divider()
        st.header("📊 Live Charts")

        st.info(
            "15 मिनट = Trend Confirmation | "
            "5 मिनट = Entry Signal"
        )

        with st.spinner("5 मिनट और 15 मिनट का Data लोड हो रहा है..."):

            df_5m = get_candles_df(
                api,
                index_id,
                "5m"
            )

            df_15m = get_candles_df(
                api,
                index_id,
                "15m"
            )

        if df_5m is None or len(df_5m) < 20:
            st.warning("5 मिनट का पर्याप्त Candle Data नहीं मिला।")
            st.stop()

        if df_15m is None or len(df_15m) < 20:
            st.warning("15 मिनट का पर्याप्त Candle Data नहीं मिला।")
            st.stop()

        last_5m = df_5m.iloc[-1]
        last_15m = df_15m.iloc[-1]

        # ==================================
        # EMA DISPLAY
        # ==================================

        st.subheader("EMA 9 / EMA 20")

        a, b = st.columns(2)

        with a:
            st.markdown("### 5 Minute")
            st.metric(
                "EMA 9",
                f"₹{last_5m['EMA9']:,.2f}"
            )
            st.metric(
                "EMA 20",
                f"₹{last_5m['EMA20']:,.2f}"
            )

        with b:
            st.markdown("### 15 Minute")
            st.metric(
                "EMA 9",
                f"₹{last_15m['EMA9']:,.2f}"
            )
            st.metric(
                "EMA 20",
                f"₹{last_15m['EMA20']:,.2f}"
            )

        # ==================================
        # TREND STATUS
        # ==================================

        trend_15m = "NEUTRAL"

        if last_15m["EMA9"] > last_15m["EMA20"]:
            trend_15m = "BULLISH"

        elif last_15m["EMA9"] < last_15m["EMA20"]:
            trend_15m = "BEARISH"

        if trend_15m == "BULLISH":
            st.success("15 Minute Trend: BULLISH")

        elif trend_15m == "BEARISH":
            st.warning("15 Minute Trend: BEARISH")

        else:
            st.info("15 Minute Trend: NEUTRAL")

        # ==================================
        # OPTION EXPIRY
        # ==================================

        st.divider()
        st.subheader("Option Chain – CE / PE")

        expiries_data = api.get_option_expiries(index_id)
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
            underlying_price = chain.get("last_price")

            if not strikes or underlying_price is None:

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


        # ==================================
        # SIGNAL SYSTEM
        # ==================================

        st.divider()
        st.header("🤖 MS AI Signal System")

        st.info(
            "15 मिनट Trend + 5 मिनट Entry Confirmation"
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
                        "Market बंद है। अगले Trading Session में जाँचें।"
                    )

                elif not fresh_data(
                    last_5m["Time"],
                    12 * 60 * 1000
                ):

                    reason = "5 मिनट का Index Data पुराना है।"

                elif not fresh_data(
                    last_15m["Time"],
                    22 * 60 * 1000
                ):

                    reason = "15 मिनट का Index Data पुराना है।"

                else:

                    # 15 MINUTE TREND
                    bullish_15m = (
                        last_15m["EMA9"] > last_15m["EMA20"]
                        and last_15m["Close"] > last_15m["EMA9"]
                    )

                    bearish_15m = (
                        last_15m["EMA9"] < last_15m["EMA20"]
                        and last_15m["Close"] < last_15m["EMA9"]
                    )

                    # 5 MINUTE ENTRY
                    bullish_5m = (
                        last_5m["EMA9"] > last_5m["EMA20"]
                        and last_5m["Close"] > last_5m["EMA9"]
                    )

                    bearish_5m = (
                        last_5m["EMA9"] < last_5m["EMA20"]
                        and last_5m["Close"] < last_5m["EMA9"]
                    )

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

                        for side in ["CE", "PE"]:

                            leg = atm_row.get(
                                side.lower()
                            ) or {}

                            option_id = leg.get("instrument_id")
                            premium_raw = leg.get("last_trade_price")
                            trade_time = leg.get("last_trade_time")
                            oi = leg.get("open_interest")
                            prev_oi = leg.get("prev_open_interest")
                            volume = leg.get("volume_today")

                            if not option_id or premium_raw is None:
                                continue

                            if (
                                trade_time is None
                                or not fresh_data(
                                    trade_time,
                                    5 * 60 * 1000
                                )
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
                                api,
                                int(option_id),
                                "5m"
                            )

                            if (
                                option_df is None
                                or len(option_df) < 20
                            ):
                                continue

                            opt_last = option_df.iloc[-1]
                            opt_previous = option_df.iloc[-2]

                            if not fresh_data(
                                opt_last["Time"],
                                12 * 60 * 1000
                            ):
                                continue

                            if float(opt_last["Volume"]) <= 0:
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

                                    "strike": (
                                        atm_row["strike"] / 100
                                    ),

                                    "premium": premium

                                })

                        if len(candidates) == 1:

                            chosen = candidates[0]

                            signal = "BUY " + chosen["side"]

                            reason = (
                                "15 मिनट Trend, 5 मिनट Entry, "
                                "Option EMA और OI की शर्तें पूरी हुईं।"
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

                reason = (
                    "Signal जाँच में API समस्या: " + str(e)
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

            st.session_state.last_signal = {

                "market": market,
                "signal": signal if chosen else None

            }

        
