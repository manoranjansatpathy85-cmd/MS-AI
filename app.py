import streamlit as st
import pandas as pd
import plotly.graph_objects as go
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from sahiapi import SahiAPI
from streamlit_autorefresh import st_autorefresh


IST = ZoneInfo("Asia/Kolkata")

SL_POINTS = 10
TARGET_1 = 20
TARGET_2 = 30

TIMEFRAMES = [
    ("30 Minutes", "30m"),
    ("15 Minutes", "15m"),
    ("5 Minutes", "5m"),
    ("3 Minutes", "3m"),
]

MAIN_FRAMES = ["30m", "15m", "5m"]


st.set_page_config(
    page_title="MS AI Trading",
    page_icon="🚀",
    layout="wide"
)


# -----------------------------
# BASIC FUNCTIONS
# -----------------------------

def num(value, default=None):
    try:
        if value is None:
            return default

        result = float(value)

        if pd.isna(result):
            return default

        return result

    except (TypeError, ValueError):
        return default


def rupees(value):
    value = num(value)

    if value is None:
        return None

    return value / 100


def get_state():
    defaults = {
        "api": None,
        "instruments": None,
        "last_candle_request": 0,
    }

    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


get_state()


# -----------------------------
# API CONNECTION
# -----------------------------

def connect_api(key_id, secret):
    return SahiAPI.from_credentials(
        key_id=key_id.strip(),
        secret=secret.strip()
    )


def find_index_id(api, index_name):

    instruments = api.get_instruments()

    if index_name == "NIFTY 50":

        matches = [
            item for item in instruments
            if str(item.get("company_name", "")).strip().lower()
            == "nifty 50"
        ]

    else:

        matches = [
            item for item in instruments
            if str(item.get("company_name", "")).strip().lower()
            in ["sensex", "bse sensex"]
        ]

    if not matches:
        raise ValueError(
            f"{index_name} ka instrument ID nahi mila."
        )

    return int(matches[0]["id"])


def fetch_live_price(instrument_id):

    response = st.session_state.api.get_ltp(
        int(instrument_id)
    )

    data = response.get("data", {})

    quote = data.get(str(instrument_id))

    if not quote:
        return None

    return rupees(
        quote.get("last_trade_price")
    )


# -----------------------------
# CANDLE DATA
# -----------------------------


def fetch_candles(instrument_id, frame, from_ms=None, to_ms=None):

    now_ms = int(time.time() * 1000)

    if to_ms is None:
        to_ms = now_ms

    if from_ms is None:
        from_ms = to_ms - (
            8 * 24 * 60 * 60 * 1000
        )

    wait_time = 0.55 - (
        time.time() -
        st.session_state.last_candle_request
    )

    if wait_time > 0:
        time.sleep(wait_time)

    candles = st.session_state.api.get_candle_history(
        instrument_id=int(instrument_id),
        size=frame,
        from_ms=from_ms,
        to_ms=to_ms
    )

    st.session_state.last_candle_request = time.time()

    if not candles:
        return pd.DataFrame()

    data = pd.DataFrame(
        candles,
        columns=[
            "timestamp",
            "open",
            "high",
            "low",
            "close",
            "volume"
        ]
    )

    data = data.sort_values(
        "timestamp"
    ).reset_index(drop=True)

    for column in [
        "open",
        "high",
        "low",
        "close"
    ]:
        data[column] = (
            pd.to_numeric(
                data[column],
                errors="coerce"
            ) / 100
        )

    data["volume"] = pd.to_numeric(
        data["volume"],
        errors="coerce"
    )

    data["timestamp"] = pd.to_datetime(
        data["timestamp"],
        unit="ms",
        utc=True
    ).dt.tz_convert(IST)

    data = data.dropna(
        subset=[
            "timestamp",
            "open",
            "high",
            "low",
            "close"
        ]
    ).reset_index(drop=True)

    return data



# -----------------------------
# EMA + VWAP INDICATORS
# -----------------------------

def add_indicators(data):

    if data.empty:
        return data

    data = data.copy()

    data["EMA 9"] = data["close"].ewm(
        span=9,
        adjust=False
    ).mean()

    data["EMA 20"] = data["close"].ewm(
        span=20,
        adjust=False
    ).mean()

    data["volume"] = pd.to_numeric(
        data["volume"],
        errors="coerce"
    )

    typical_price = (
        data["high"] +
        data["low"] +
        data["close"]
    ) / 3

    data["PV"] = (
        typical_price * data["volume"]
    )

    # VWAP har trading day par reset hoga.
    session_date = data["timestamp"].dt.date

    cumulative_pv = (
        data["PV"]
        .groupby(session_date)
        .cumsum()
    )

    cumulative_volume = (
        data["volume"]
        .groupby(session_date)
        .cumsum()
    )

    data["VWAP"] = (
        cumulative_pv /
        cumulative_volume.where(
            cumulative_volume > 0
        )
    )

    return data


# -----------------------------
# TREND ANALYSIS
# -----------------------------

def get_trend(data):
    if data.empty or len(data) < 20:
        return "DATA NOT AVAILABLE"

    last = data.iloc[-1]

    close = num(last["close"])
    ema9 = num(last["EMA 9"])
    ema20 = num(last["EMA 20"])
    vwap = num(last["VWAP"])

    if any(
        value is None
        for value in [close, ema9, ema20, vwap]
    ):
        return "VWAP DATA NOT AVAILABLE"

    # EMA + VWAP confirmation

    if close > ema9 > ema20 and close > vwap:
        return "BULLISH"

    if close < ema9 < ema20 and close < vwap:
        return "BEARISH"

    return "SIDEWAYS"


def get_market_direction(trend_values):

    main_trends = [
        trend_values.get("30m"),
        trend_values.get("15m"),
        trend_values.get("5m"),
    ]

    entry_trend = trend_values.get("3m")

    if all(
        value == "BULLISH"
        for value in main_trends
    ):

        if entry_trend == "BULLISH":
            return "BUY CE"

    if all(
        value == "BEARISH"
        for value in main_trends
    ):

        if entry_trend == "BEARISH":
            return "BUY PE"

    return "WAIT"


# -----------------------------
# TRADINGVIEW STYLE CHART
# -----------------------------

def build_chart(data, frame, signal):

    if data.empty:
        st.warning(
            f"{frame} chart data available nahi hai."
        )
        return

    chart_data = data.copy()

    fig = go.Figure()

    # Candlestick

    fig.add_trace(
        go.Candlestick(
            x=chart_data["timestamp"],
            open=chart_data["open"],
            high=chart_data["high"],
            low=chart_data["low"],
            close=chart_data["close"],
            name="Candles"
        )
    )

    # EMA 9

    fig.add_trace(
        go.Scatter(
            x=chart_data["timestamp"],
            y=chart_data["EMA 9"],
            mode="lines",
            name="EMA 9",
            line=dict(width=2)
        )
    )

    # EMA 20

    fig.add_trace(
        go.Scatter(
            x=chart_data["timestamp"],
            y=chart_data["EMA 20"],
            mode="lines",
            name="EMA 20",
            line=dict(width=2)
        )
    )

    # VWAP

    fig.add_trace(
        go.Scatter(
            x=chart_data["timestamp"],
            y=chart_data["VWAP"],
            mode="lines",
            name="VWAP",
            line=dict(
                width=2,
                dash="dash"
            )
        )
    )

    # Current trading day High / Low

    last_date = chart_data[
        "timestamp"
    ].dt.date.iloc[-1]

    today_data = chart_data[
        chart_data["timestamp"].dt.date == last_date
    ]

    if not today_data.empty:

        day_high = today_data["high"].max()
        day_low = today_data["low"].min()

        fig.add_hline(
            y=day_high,
            line_dash="dot",
            annotation_text="Day High"
        )

        fig.add_hline(
            y=day_low,
            line_dash="dot",
            annotation_text="Day Low"
        )

    # Signal marker only on 3-minute entry chart

    if frame == "3m" and signal in [
        "BUY CE",
        "BUY PE"
    ]:

        last = chart_data.iloc[-1]

        marker_color = (
            "green"
            if signal == "BUY CE"
            else "red"
        )

        fig.add_trace(
            go.Scatter(
                x=[last["timestamp"]],
                y=[last["close"]],
                mode="markers+text",
                name=signal,
                text=[signal],
                textposition="top center",
                marker=dict(
                    size=14,
                    color=marker_color,
                    symbol=(
                        "triangle-up"
                        if signal == "BUY CE"
                        else "triangle-down"
                    )
                )
            )
        )

    fig.update_layout(
    title=f"{frame} Trading Chart",
    uirevision=f"ms-ai-{frame}",    
    xaxis_title="Time",
    yaxis_title="Price",
    height=550,
    xaxis_rangeslider_visible=False,
    hovermode="x unified",
    dragmode="pan",    
    legend=dict(
        orientation="h",
        yanchor="bottom",
        y=1.02,
        xanchor="left",
        x=0
    ),
    margin=dict(
        l=20,
        r=20,
        t=70,
        b=20
    )
    )

    
    st.plotly_chart(
        fig,
        use_container_width=True,
        config={
            "scrollZoom": True,
            "displayModeBar": True,
            "modeBarButtonsToAdd": [
                "zoom2d",
                "pan2d",
                "zoomIn2d",
                "zoomOut2d",
                "autoScale2d",
                "resetScale2d"
            ],
            "doubleClick": "reset"
        }
    )



# -----------------------------
# OPTION CHAIN
# -----------------------------

def fetch_option_expiries(instrument_id):

    response = st.session_state.api.get_option_expiries(
        int(instrument_id)
    )

    return response.get("expiries", [])


def fetch_option_chain(instrument_id, expiry):

    return st.session_state.api.get_option_chain(
        int(instrument_id),
        expiry=expiry
    )


def leg_value(leg, key):

    if not isinstance(leg, dict):
        return None

    return leg.get(key)


def get_greek(leg, name):

    if not isinstance(leg, dict):
        return None

    greeks = leg.get("greeks") or {}

    return num(greeks.get(name))


def build_chain_table(chain):

    rows = []

    for item in chain.get("strikes", []):

        strike = rupees(
            item.get("strike")
        )

        ce = item.get("ce")
        pe = item.get("pe")

        ce_oi = num(
            leg_value(ce, "open_interest"),
            0
        )

        pe_oi = num(
            leg_value(pe, "open_interest"),
            0
        )

        ce_prev = num(
            leg_value(ce, "prev_open_interest")
        )

        pe_prev = num(
            leg_value(pe, "prev_open_interest")
        )

        ce_oi_change = (
            ce_oi - ce_prev
            if ce_prev is not None
            else None
        )

        pe_oi_change = (
            pe_oi - pe_prev
            if pe_prev is not None
            else None
        )

        rows.append({

            "Strike": strike,

            "CE LTP": rupees(
                leg_value(ce, "last_trade_price")
            ),

            "CE Volume": num(
                leg_value(ce, "volume_today")
            ),

            "CE OI": ce_oi,

            "CE OI Change": ce_oi_change,

            "CE IV": num(
                leg_value(ce, "implied_volatility")
            ),

            "CE Delta": get_greek(ce, "delta"),

            "CE Gamma": get_greek(ce, "gamma"),

            "CE Theta": get_greek(ce, "theta"),

            "CE Vega": get_greek(ce, "vega"),

            "PE LTP": rupees(
                leg_value(pe, "last_trade_price")
            ),

            "PE Volume": num(
                leg_value(pe, "volume_today")
            ),

            "PE OI": pe_oi,

            "PE OI Change": pe_oi_change,

            "PE IV": num(
                leg_value(pe, "implied_volatility")
            ),

            "PE Delta": get_greek(pe, "delta"),

            "PE Gamma": get_greek(pe, "gamma"),

            "PE Theta": get_greek(pe, "theta"),

            "PE Vega": get_greek(pe, "vega"),

        })

    return pd.DataFrame(rows)


# -----------------------------
# PCR AND OI
# -----------------------------

def calculate_pcr(chain_df):
    if chain_df.empty:
        return None

    ce_oi = pd.to_numeric(
        chain_df["CE OI"],
        errors="coerce"
    ).fillna(0).sum()

    pe_oi = pd.to_numeric(
        chain_df["PE OI"],
        errors="coerce"
    ).fillna(0).sum()

    if ce_oi == 0:
        return None

    return pe_oi / ce_oi


def calculate_oi_bias(chain_df):

    if chain_df.empty:
        return "DATA NOT AVAILABLE"

    ce_change = pd.to_numeric(
        chain_df["CE OI Change"],
        errors="coerce"
    ).sum()

    pe_change = pd.to_numeric(
        chain_df["PE OI Change"],
        errors="coerce"
    ).sum()

    if pd.isna(ce_change) or pd.isna(pe_change):
        return "DATA NOT AVAILABLE"

    if pe_change > ce_change:
        return "BULLISH"

    if ce_change > pe_change:
        return "BEARISH"

    return "NEUTRAL"


# -----------------------------
# ZERO HERO OTM SCANNER
# -----------------------------

def zero_hero_scan(chain_df, spot_price, direction):

    if chain_df.empty or spot_price is None:
        return pd.DataFrame()

    candidates = []

    for _, row in chain_df.iterrows():

        strike = num(row["Strike"])

        if strike is None:
            continue

        for side in ["CE", "PE"]:

            if side == "CE":

                if strike <= spot_price:
                    continue

                premium = num(row["CE LTP"])
                volume = num(row["CE Volume"])
                oi = num(row["CE OI"])
                oi_change = num(row["CE OI Change"])
                iv = num(row["CE IV"])
                delta = num(row["CE Delta"])
                gamma = num(row["CE Gamma"])
                theta = num(row["CE Theta"])
                vega = num(row["CE Vega"])

                if direction != "BULLISH":
                    continue

            else:

                if strike >= spot_price:
                    continue

                premium = num(row["PE LTP"])
                volume = num(row["PE Volume"])
                oi = num(row["PE OI"])
                oi_change = num(row["PE OI Change"])
                iv = num(row["PE IV"])
                delta = num(row["PE Delta"])
                gamma = num(row["PE Gamma"])
                theta = num(row["PE Theta"])
                vega = num(row["PE Vega"])

                if direction != "BEARISH":
                    continue

            required = [
                premium,
                volume,
                oi,
                oi_change,
                iv,
                delta,
                gamma,
                theta,
                vega
            ]

            if any(
                value is None
                for value in required
            ):
                continue

            if premium <= 0 or volume <= 0 or oi <= 0:
                continue

            score = 0

            if volume >= 1000:
                score += 1

            if oi_change > 0:
                score += 1

            if iv > 0:
                score += 1

            if side == "CE" and 0.35 <= delta <= 0.65:
                score += 1

            if side == "PE" and -0.65 <= delta <= -0.35:
                score += 1

            if gamma > 0:
                score += 1

            if theta < 0:
                score += 1

            if vega > 0:
                score += 1

            if score >= 7:
                status = "GREEN"

            elif score >= 5:
                status = "YELLOW"

            else:
                status = "RED"

            candidates.append({

                "Status": status,
                "Side": side,
                "Strike": strike,
                "Premium": premium,
                "Volume": volume,
                "OI": oi,
                "OI Change": oi_change,
                "IV": iv,
                "Delta": delta,
                "Gamma": gamma,
                "Theta": theta,
                "Vega": vega,
                "Score": score,

                "Stop Loss": premium - SL_POINTS,

                "Target 1": premium + TARGET_1,

                "Target 2": premium + TARGET_2,

            })

    if not candidates:
        return pd.DataFrame()

    result = pd.DataFrame(candidates)

    result = result.sort_values(
        by=["Score", "Volume"],
        ascending=[False, False]
    ).reset_index(drop=True)

    return result


# -----------------------------
# MARKET HOURS
# -----------------------------

def market_open():

    now = datetime.now(IST)

    if now.weekday() >= 5:
        return False

    current_time = now.time()

    start = datetime.strptime(
        "09:15",
        "%H:%M"
    ).time()

    end = datetime.strptime(
        "15:30",
        "%H:%M"
    ).time()

    return start <= current_time <= end


# -----------------------------
# MAIN DASHBOARD
# -----------------------------

st.title("🚀 MS AI – AI Trading Dashboard")

st.caption(
    "NIFTY 50 / SENSEX | Live Market Analysis | "
    "EMA 9 + EMA 20 + VWAP"
)

st_autorefresh(
    interval=30000,
    key="ms_ai_refresh"
)


# -----------------------------
# SIDEBAR API
# -----------------------------

with st.sidebar:

    st.header("API Connection")

    api_key = st.text_input(
        "Sahi API Key",
        type="password"
    )

    api_secret = st.text_input(
        "Sahi API Secret",
        type="password"
    )

    if st.button("Connect API"):

        try:

            api = connect_api(
                api_key,
                api_secret
            )

            st.session_state.api = api

            st.success("API Connected")

        except Exception as error:

            st.session_state.api = None

            st.error(
                f"Connection Error: {error}"
            )


if st.session_state.api is None:

    st.warning(
        "पहले Sidebar में Sahi API Connect करें।"
    )

    st.stop()


# -----------------------------
# INDEX SELECTION
# -----------------------------

index_name = st.selectbox(
    "Select Index",
    ["NIFTY 50", "SENSEX"]
)


try:

    instrument_id = find_index_id(
        st.session_state.api,
        index_name
    )

    st.success(
        f"{index_name} Instrument ID: {instrument_id}"
    )

except Exception as error:

    st.error(
        f"Index Error: {error}"
    )

    st.stop()


# -----------------------------
# LIVE PRICE
# -----------------------------

try:

    spot_price = fetch_live_price(
        instrument_id
    )

    if spot_price is None:

        st.error("Live price नहीं मिला।")

        st.stop()

    st.metric(
        f"{index_name} Spot Price",
        f"₹{spot_price:,.2f}"
    )

except Exception as error:

    st.error(
        f"Live Price Error: {error}"
    )

    st.stop()


# -----------------------------
# TREND ANALYSIS
# -----------------------------

st.divider()

st.subheader("Market Trend Analysis")

trend_values = {}

candle_data = {}

trend_columns = st.columns(4)


for i, (label, frame) in enumerate(TIMEFRAMES):

    with trend_columns[i]:

        try:

            candles = fetch_candles(
                instrument_id,
                frame
            )

            candles = add_indicators(
                candles
            )

            candle_data[frame] = candles

            trend = get_trend(
                candles
            )

            trend_values[frame] = trend

            st.metric(
                label,
                trend
            )

        except Exception as error:

            trend_values[frame] = "DATA NOT AVAILABLE"

            candle_data[frame] = pd.DataFrame()

            st.error(
                f"{label}: {error}"
            )


# -----------------------------
# TRADING SIGNAL
# -----------------------------

signal = get_market_direction(
    trend_values
)

st.divider()

st.subheader("MS AI Trading Signal")


if signal == "BUY CE":

    st.success(
        "BUY CE – 30m, 15m, 5m और 3m Bullish हैं। VWAP confirmation भी मिला है।"
    )

elif signal == "BUY PE":

    st.error(
        "BUY PE – 30m, 15m, 5m और 3m Bearish हैं। VWAP confirmation भी मिला है।"
    )

else:

    st.warning(
        "WAIT – अभी सभी टाइमफ्रेम की EMA और VWAP confirmation एक जैसी नहीं है।"
    )


# -----------------------------
# TRADING CHARTS
# -----------------------------

st.divider()

st.subheader("📊 MS AI TradingView Style Charts")

st.caption(
    "Candles | EMA 9 | EMA 20 | VWAP | Day High | Day Low"
)

chart_tabs = st.tabs([
    "30 Minutes",
    "15 Minutes",
    "5 Minutes",
    "3 Minutes"
])

chart_frames = [
    "30m",
    "15m",
    "5m",
    "3m"
]

for tab, frame in zip(
    chart_tabs,
    chart_frames
):

    with tab:

        build_chart(
            candle_data.get(
                frame,
                pd.DataFrame()
            ),
            frame,
            signal
        )


# -----------------------------
# OPTION CHAIN
# -----------------------------

st.divider()

st.subheader("Option Chain")

try:

    expiries = fetch_option_expiries(
        instrument_id
    )

    if not expiries:

        st.warning(
            "Expiry data उपलब्ध नहीं है।"
        )

        st.stop()

    expiry = st.selectbox(
        "Select Expiry",
        expiries
    )

    chain = fetch_option_chain(
        instrument_id,
        expiry
    )

    chain_df = build_chain_table(
        chain
    )

    if chain_df.empty:

        st.warning(
            "Option Chain खाली है।"
        )

        st.stop()

    pcr = calculate_pcr(
        chain_df
    )

    oi_bias = calculate_oi_bias(
        chain_df
    )

    col1, col2 = st.columns(2)

    with col1:

        st.metric(
            "PCR",
            f"{pcr:.2f}" if pcr is not None else "N/A"
        )

    with col2:

        st.metric(
            "OI Bias",
            oi_bias
        )

    st.dataframe(
        chain_df,
        use_container_width=True,
        hide_index=True
    )

except Exception as error:

    st.error(
        f"Option Chain Error: {error}"
    )

    st.stop()


# -----------------------------
# ZERO HERO SCANNER
# -----------------------------

st.divider()

st.subheader("Zero Hero OTM Scanner")


if signal == "BUY CE":

    direction = "BULLISH"

elif signal == "BUY PE":

    direction = "BEARISH"

else:

    direction = "WAIT"


if direction == "WAIT":

    st.warning(
        "Market direction clear नहीं है। "
        "Zero Hero scanner अभी कोई candidate नहीं दिखाएगा।"
    )

else:

    candidates = zero_hero_scan(
        chain_df,
        spot_price,
        direction
    )

    if candidates.empty:

        st.info(
            "अभी कोई योग्य OTM candidate नहीं मिला।"
        )

    else:

        st.dataframe(
            candidates,
            use_container_width=True,
            hide_index=True
        )

        best = candidates.iloc[0]

        st.subheader("Top Candidate")

        st.write(
            f"**{best['Status']} — "
            f"{best['Side']} {best['Strike']:.0f}**"
        )

        st.metric(
            "Option Premium",
            f"₹{best['Premium']:.2f}"
        )

        col1, col2, col3 = st.columns(3)

        with col1:

            st.metric(
                "Stop Loss",
                f"₹{best['Stop Loss']:.2f}"
            )

        with col2:

            st.metric(
                "Target 1",
                f"₹{best['Target 1']:.2f}"
            )

        with col3:

            st.metric(
                "Target 2",
                f"₹{best['Target 2']:.2f}"
            )


# -----------------------------
# FOOTER
# -----------------------------

st.divider()

if market_open():

    st.caption(
        "Market Status: OPEN"
    )

else:

    st.caption(
        "Market Status: CLOSED"
    )


st.caption(
    "MS AI अभी analysis और signals दिखाता है। "
    "यह अपने आप live orders place नहीं करता।"
)

st.caption(
    f"Last Refresh: "
    f"{datetime.now(IST).strftime('%d-%m-%Y %I:%M:%S %p')}"
    )
