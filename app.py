

import streamlit as st
import pandas as pd
import plotly.graph_objects as go
import time
from datetime import datetime, timedelta, time as dt_time
from zoneinfo import ZoneInfo

from sahiapi import SahiAPI
from streamlit_autorefresh import st_autorefresh


# =====================================================
# CONFIGURATION
# =====================================================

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


# =====================================================
# GENERAL HELPERS
# =====================================================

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


def extract_data(response):
    """API response से data निकालने की सामान्य सुविधा।"""
    if isinstance(response, dict):
        if "data" in response:
            return response["data"]
        return response
    return response




# =====================================================
# API CONNECTION & INDEX ID
# =====================================================

def connect_api(key_id, secret):
    return SahiAPI.from_credentials(
        key_id=key_id,
        secret=secret
    )


def find_index_id(api, index_name):
    try:
        response = api.get_instruments()
        data = extract_data(response)

        if isinstance(data, dict):
            data = data.get(
                "instruments",
                data.get("data", [])
            )

        if isinstance(data, list):
            for item in data:
                if not isinstance(item, dict):
                    continue

                name = str(
                    item.get(
                        "company_name",
                        item.get("name", "")
                    )
                ).upper().strip()

                instrument_id = item.get(
                    "id",
                    item.get("instrument_id")
                )

                if instrument_id is None:
                    continue

                if index_name == "NIFTY 50" and name == "NIFTY 50":
                    return int(instrument_id)

                if index_name == "SENSEX" and name in (
                    "SENSEX",
                    "BSE SENSEX"
                ):
                    return int(instrument_id)

    except Exception:
        pass

    # Known instrument IDs as fallback
    if index_name == "NIFTY 50":
        return 10854

    if index_name == "SENSEX":
        return 736320

    return None




# =====================================================
# LIVE PRICE
# =====================================================

def fetch_live_price(instrument_id):
    try:
        if st.session_state.api is None:
            return None

        response = st.session_state.api.get_ltp(
            int(instrument_id)
        )

        data = extract_data(response)

        if isinstance(data, dict):
            item = data.get(
                str(instrument_id),
                data.get(instrument_id, data)
            )

            if isinstance(item, dict):
                price = item.get(
                    "last_trade_price",
                    item.get(
                        "ltp",
                        item.get("last_price")
                    )
                )

                return rupees(price)

            if isinstance(item, (int, float)):
                return rupees(item)

        return None

    except Exception:
        return None




# =====================================================
# CANDLE HISTORY
# =====================================================

def fetch_candles(
    instrument_id,
    frame,
    from_ms=None,
    to_ms=None
):
    try:
        if st.session_state.api is None:
            return pd.DataFrame()

        now_ms = int(time.time() * 1000)

        if from_ms is None:
            from_ms = now_ms - (8 * 24 * 60 * 60 * 1000)

        if to_ms is None:
            to_ms = now_ms

        last_request = st.session_state.get(
            "last_candle_request", 0
        )

        elapsed = time.time() - last_request

        if elapsed < 0.55:
            time.sleep(0.55 - elapsed)

        st.session_state.last_candle_request = time.time()

        candles = st.session_state.api.get_candle_history(
            int(instrument_id),
            frame,
            int(from_ms),
            int(to_ms)
        )

        candles = extract_data(candles)

        if candles is None:
            return pd.DataFrame()

        if isinstance(candles, pd.DataFrame):
            df = candles.copy()
        else:
            if not isinstance(candles, (list, tuple)) or len(candles) == 0:
                return pd.DataFrame()

            df = pd.DataFrame(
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

        required = [
            "timestamp",
            "open",
            "high",
            "low",
            "close"
        ]

        if not all(col in df.columns for col in required):
            return pd.DataFrame()

        if "volume" not in df.columns:
            df["volume"] = 0

        for col in ["open", "high", "low", "close"]:
            df[col] = pd.to_numeric(
                df[col],
                errors="coerce"
            ) / 100

        df["volume"] = pd.to_numeric(
            df["volume"],
            errors="coerce"
        ).fillna(0)

        df["timestamp"] = pd.to_datetime(
            df["timestamp"],
            unit="ms",
            utc=True,
            errors="coerce"
        ).dt.tz_convert(IST)

        df = df.dropna(
            subset=[
                "timestamp",
                "open",
                "high",
                "low",
                "close"
            ]
        )

        df = df.sort_values("timestamp")
        df = df.drop_duplicates("timestamp")

        return df.reset_index(drop=True)

    except Exception as e:
        print("CANDLE HISTORY ERROR:", e)
        return pd.DataFrame()




# =====================================================
# INDICATORS - VWAP ONLY
# =====================================================

def add_indicators(data):
    if data is None or data.empty:
        return pd.DataFrame()

    data = data.copy()

    typical_price = (
        data["high"] +
        data["low"] +
        data["close"]
    ) / 3

    data["date"] = data["timestamp"].dt.date

    data["PV"] = typical_price * data["volume"]

    data["Cumulative_PV"] = data.groupby(
        "date"
    )["PV"].cumsum()

    data["Cumulative_Volume"] = data.groupby(
        "date"
    )["volume"].cumsum()

    cumulative_volume = data[
        "Cumulative_Volume"
    ].replace(0, float("nan"))

    data["VWAP"] = (
        data["Cumulative_PV"] /
        cumulative_volume
    )

    data["VWAP"] = data["VWAP"].ffill()

    return data


def get_trend(data):
    if data is None or data.empty or len(data) < 2:
        return "DATA NOT AVAILABLE"

    last = data.iloc[-1]

    close = num(last["close"])
    vwap = num(last["VWAP"])

    if close is None or vwap is None:
        return "DATA NOT AVAILABLE"

    if close > vwap:
        return "BULLISH"

    if close < vwap:
        return "BEARISH"

    return "SIDEWAYS"




# =====================================================
# MARKET DIRECTION - VWAP + DELTA CONFIRMATION
# =====================================================

def get_market_direction(trend_values, ce_delta=None, pe_delta=None):

    main_trends = [
        trend_values.get(frame)
        for frame in MAIN_FRAMES
    ]

    entry_trend = trend_values.get("3m")

    # Sabhi timeframes ka data available hona chahiye
    if any(
        value not in ("BULLISH", "BEARISH", "SIDEWAYS")
        for value in main_trends + [entry_trend]
    ):
        return "WAIT"

    # VWAP confirmation + CE Delta
    if (
        all(value == "BULLISH" for value in main_trends)
        and entry_trend == "BULLISH"
        and num(ce_delta) is not None
        and num(ce_delta) >= 0.50
    ):
        return "BUY CE"

    # VWAP confirmation + PE Delta
    if (
        all(value == "BEARISH" for value in main_trends)
        and entry_trend == "BEARISH"
        and num(pe_delta) is not None
        and num(pe_delta) <= -0.50
    ):
        return "BUY PE"

    return "WAIT"


# =====================================================
# TRADINGVIEW STYLE CHART
# =====================================================

def build_chart(data, frame, signal):
    if data is None or data.empty:
        st.warning(
            f"{frame} का Candle Data उपलब्ध नहीं है।"
        )
        return

    chart_data = data.tail(300).copy()

    fig = go.Figure()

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

    fig.add_trace(
        go.Scatter(
            x=chart_data["timestamp"],
            y=chart_data["EMA9"],
            name="EMA 9",
            mode="lines"
        )
    )

    fig.add_trace(
        go.Scatter(
            x=chart_data["timestamp"],
            y=chart_data["EMA20"],
            name="EMA 20",
            mode="lines"
        )
    )

    fig.add_trace(
        go.Scatter(
            x=chart_data["timestamp"],
            y=chart_data["VWAP"],
            name="VWAP",
            mode="lines"
        )
    )

    today = datetime.now(IST).date()

    today_data = chart_data[
        chart_data["timestamp"].dt.date == today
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

    if frame == "3m" and signal in ["BUY CE", "BUY PE"]:
        last = chart_data.iloc[-1]

        fig.add_trace(
            go.Scatter(
                x=[last["timestamp"]],
                y=[last["close"]],
                mode="markers+text",
                text=[signal],
                textposition="top center",
                marker=dict(size=12),
                name="MS AI Signal"
            )
        )

    fig.update_layout(
        title=f"{frame} Trading Chart",
        height=550,
        dragmode="pan",
        hovermode="x unified",
        xaxis_rangeslider_visible=False,
        uirevision=f"ms-ai-{frame}",
        margin=dict(l=10, r=10, t=45, b=10),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="left",
            x=0
        )
    )

    fig.update_xaxes(
        showgrid=True,
        rangeslider_visible=False,

# =====================================================
# TRADINGVIEW STYLE CHART - VWAP ONLY
# =====================================================

def build_chart(data, frame, signal):
    if data is None or data.empty:
        st.warning(
            f"{frame} का Candle Data उपलब्ध नहीं है।"
        )
        return

    chart_data = data.tail(300).copy()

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

    # VWAP
    if "VWAP" in chart_data.columns:
        fig.add_trace(
            go.Scatter(
                x=chart_data["timestamp"],
                y=chart_data["VWAP"],
                name="VWAP",
                mode="lines",
                line=dict(width=2)
            )
        )

    # Today's High and Low
    today = datetime.now(IST).date()

    today_data = chart_data[
        chart_data["timestamp"].dt.date == today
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

    # MS AI Entry Signal
    if frame == "3m" and signal in ["BUY CE", "BUY PE"]:
        last = chart_data.iloc[-1]

        fig.add_trace(
            go.Scatter(
                x=[last["timestamp"]],
                y=[last["close"]],
                mode="markers+text",
                text=[signal],
                textposition="top center",
                marker=dict(size=12),
                name="MS AI Signal"
            )
        )

    fig.update_layout(
        title=f"{frame} Trading Chart",
        height=550,
        dragmode="pan",
        hovermode="x unified",
        xaxis_rangeslider_visible=False,
        uirevision=f"ms-ai-{frame}",
        margin=dict(l=10, r=10, t=45, b=10),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="left",
            x=0
        )
    )

    fig.update_xaxes(
        showgrid=True,
        rangeslider_visible=False,
        fixedrange=False
    )

    fig.update_yaxes(
        showgrid=True,
        fixedrange=False,
        side="right"
    )

    st.plotly_chart(
        fig,
        use_container_width=True,
        config={
            "scrollZoom": True,
            "displayModeBar": True,
            "displaylogo": False,
            "doubleClick": "reset",
            "modeBarButtonsToAdd": [
                "zoom2d",
                "pan2d",
                "zoomIn2d",
                "zoomOut2d",
                "autoScale2d",
                "resetScale2d",
                "drawline",
                "drawrect",
                "drawcircle",
                "drawopenpath",
                "drawclosedpath",
                "drawtext",
                "eraseshape"
            ]
        }
    )




# =====================================================
# OPTION CHAIN
# =====================================================

def fetch_option_expiries(instrument_id):
    try:
        if st.session_state.api is None:
            return []

        response = st.session_state.api.get_option_expiries(
            underlying_id=int(instrument_id)
        )

        data = extract_data(response)

        if isinstance(data, dict):
            data = data.get(
                "expiries",
                data.get("data", [])
            )

        if not isinstance(data, list):
            return []

        result = []

        for item in data:
            if isinstance(item, dict):
                item = item.get(
                    "expiry",
                    item.get("expiry_date")
                )

            if item is not None:
                result.append(item)

        return result

    except Exception as e:
        print("OPTION EXPIRY ERROR:", e)
        return []


def fetch_option_chain(instrument_id, expiry):
    try:
        if st.session_state.api is None:
            return []

        response = st.session_state.api.get_option_chain(
            underlying_id=int(instrument_id),
            expiry=expiry
        )

        data = extract_data(response)

        if isinstance(data, dict):
            data = data.get(
                "strikes",
                data.get(
                    "option_chain",
                    data.get("chain", [])
                )
            )

        return data if isinstance(data, list) else []

    except Exception as e:
        print("OPTION CHAIN ERROR:", e)
        return []


def leg_value(leg, *keys):
    if not isinstance(leg, dict):
        return None

    for key in keys:
        if key in leg:
            return leg.get(key)

    return None


def get_greek(leg, greek):
    if not isinstance(leg, dict):
        return None

    greeks = leg.get("greeks", {})

    if isinstance(greeks, dict):
        return num(greeks.get(greek))

    return num(leg.get(greek))


def build_chain_table(chain):
    rows = []

    if not isinstance(chain, list):
        return pd.DataFrame()

    for item in chain:
        if not isinstance(item, dict):
            continue

        strike = num(item.get("strike"))

        if strike is None:
            continue

        ce = item.get("ce") or {}
        pe = item.get("pe") or {}

        def leg_data(leg):
            if not isinstance(leg, dict):
                leg = {}

            greeks = leg.get("greeks") or {}

            if not isinstance(greeks, dict):
                greeks = {}

            oi = num(
                leg.get("open_interest"),
                0
            )

            prev_oi = num(
                leg.get("prev_open_interest"),
                oi
            )

            return {
                "LTP": rupees(
                    leg.get("last_trade_price")
                ),
                "Volume": num(
                    leg.get("volume_today"),
                    0
                ),
                "OI": oi,
                "OI Change": oi - prev_oi,
                "IV": num(
                    leg.get("implied_volatility")
                ),
                "Delta": num(greeks.get("delta")),
                "Gamma": num(greeks.get("gamma")),
                "Theta": num(greeks.get("theta")),
                "Vega": num(greeks.get("vega"))
            }

        ce_data = leg_data(ce)
        pe_data = leg_data(pe)

        rows.append({
            "Strike": strike / 100,

            "CE LTP": ce_data["LTP"],
            "CE Volume": ce_data["Volume"],
            "CE OI": ce_data["OI"],
            "CE OI Change": ce_data["OI Change"],
            "CE IV": ce_data["IV"],
            "CE Delta": ce_data["Delta"],
            "CE Gamma": ce_data["Gamma"],
            "CE Theta": ce_data["Theta"],
            "CE Vega": ce_data["Vega"],

            "PE LTP": pe_data["LTP"],
            "PE Volume": pe_data["Volume"],
            "PE OI": pe_data["OI"],
            "PE OI Change": pe_data["OI Change"],
            "PE IV": pe_data["IV"],
            "PE Delta": pe_data["Delta"],
            "PE Gamma": pe_data["Gamma"],
            "PE Theta": pe_data["Theta"],
            "PE Vega": pe_data["Vega"]
        })

    return pd.DataFrame(rows)


def calculate_pcr(chain_df):
    if chain_df is None or chain_df.empty:
        return None

    ce_oi = chain_df["CE OI"].sum()
    pe_oi = chain_df["PE OI"].sum()

    if ce_oi <= 0:
        return None

    return pe_oi / ce_oi


def calculate_oi_bias(chain_df):
    if chain_df is None or chain_df.empty:
        return "N/A"

    ce_change = chain_df["CE OI Change"].sum()
    pe_change = chain_df["PE OI Change"].sum()

    if pe_change > ce_change:
        return "BULLISH"

    if ce_change > pe_change:
        return "BEARISH"

    return "NEUTRAL"



# =====================================================
# ZERO HERO SCANNER
# =====================================================

def zero_hero_scan(chain_df, spot_price, direction):
    if (
        chain_df is None
        or chain_df.empty
        or spot_price is None
    ):
        return pd.DataFrame()

    candidates = []

    for _, row in chain_df.iterrows():

        if direction == "BULLISH":
            side = "CE"

            if row["Strike"] <= spot_price:
                continue

        elif direction == "BEARISH":
            side = "PE"

            if row["Strike"] >= spot_price:
                continue

        else:
            return pd.DataFrame()

        premium = num(row.get(f"{side} LTP"))
        volume = num(row.get(f"{side} Volume"), 0)
        oi = num(row.get(f"{side} OI"), 0)
        oi_change = num(row.get(f"{side} OI Change"), 0)
        iv = num(row.get(f"{side} IV"))
        delta = num(row.get(f"{side} Delta"))
        gamma = num(row.get(f"{side} Gamma"))
        theta = num(row.get(f"{side} Theta"))
        vega = num(row.get(f"{side} Vega"))

        if premium is None or premium <= 0:
            continue

        score = 0

        if volume >= 1000:
            score += 1

        if oi > 0:
            score += 1

        if oi_change > 0:
            score += 1

        if iv is not None and iv > 0:
            score += 1

        if delta is not None:
            if side == "CE" and 0.10 <= delta <= 0.45:
                score += 1
            elif side == "PE" and -0.45 <= delta <= -0.10:
                score += 1

        if gamma is not None and gamma > 0:
            score += 1

        if theta is not None and theta < 0:
            score += 1

        if vega is not None and vega > 0:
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
            "Strike": row["Strike"],
            "Premium": premium,
            "Volume": volume,
            "OI": oi,
            "OI Change": oi_change,
            "IV": iv,
            "Delta": delta,
            "Gamma": gamma,
            "Theta": theta,
            "Vega": vega,
            "Score": f"{score}/8",
            "Stop Loss": max(0, premium - SL_POINTS),
            "Target 1": premium + TARGET_1,
            "Target 2": premium + TARGET_2
        })

    result = pd.DataFrame(candidates)

    if result.empty:
        return result

    result["_score"] = (
        result["Score"]
        .str.split("/")
        .str[0]
        .astype(int)
    )

    result = result.sort_values(
        ["_score", "Volume"],
        ascending=[False, False]
    )

    return (
        result.drop(columns=["_score"])
        .reset_index(drop=True)
    )


# =====================================================
# MARKET HOURS
# =====================================================

def market_open():
    now = datetime.now(IST)

    if now.weekday() >= 5:
        return False

    current_time = now.time()

    return (
        dt_time(9, 15) <= current_time <= dt_time(15, 30)
    )



# =====================================================
# MARKET HOURS
# =====================================================

def market_open():
    now = datetime.now(IST)

    if now.weekday() >= 5:
        return False

    current_time = now.time()

    return (
        dt_time(9, 15) <= current_time <= dt_time(15, 30)
    )


# =====================================================
# MAIN DASHBOARD
# =====================================================

get_state()

st.title("🚀 MS AI – AI Trading Dashboard")

st.caption(
    "NIFTY 50 | SENSEX | VWAP + OPTION DELTA | "
    "30m + 15m + 5m + 3m"
)

# Refresh every 30 seconds
st_autorefresh(
    interval=30000,
    key="ms_ai_refresh"
)

# =====================================================
# SIDEBAR CONNECTION
# =====================================================

st.sidebar.header("Sahi API Connection")

key_id = st.sidebar.text_input(
    "Sahi API Key ID",
    type="password"
)

secret = st.sidebar.text_input(
    "Sahi API Secret",
    type="password"
)

if st.sidebar.button("Connect API"):
    try:
        api = connect_api(key_id, secret)
        st.session_state.api = api
        st.sidebar.success("Sahi API Connected Successfully!")

    except Exception as error:
        st.session_state.api = None
        st.sidebar.error(f"API Connection Error: {error}")


if st.session_state.api is None:
    st.warning(
        "पहले Sidebar में Sahi API Key और Secret डालकर Connect API करें।"
    )
    st.stop()


# =====================================================
# INDEX SELECTION
# =====================================================

index_name = st.selectbox(
    "Select Index",
    ["NIFTY 50", "SENSEX"]
)

try:
    instrument_id = find_index_id(
        st.session_state.api,
        index_name
    )

    if instrument_id is None:
        st.error("Index Instrument ID नहीं मिला।")
        st.stop()

    st.success(
        f"{index_name} Connected | Instrument ID: {instrument_id}"
    )

except Exception as error:
    st.error(f"Instrument Error: {error}")
    st.stop()


# =====================================================
# LIVE SPOT PRICE
# =====================================================

try:
    spot_price = fetch_live_price(instrument_id)

    if spot_price is None:
        st.error("Live Price उपलब्ध नहीं है।")
        st.stop()

    st.metric(
        f"{index_name} Live Price",
        f"₹{spot_price:,.2f}"
    )

except Exception as error:
    st.error(f"Live Price Error: {error}")
    st.stop()


# =====================================================
# TREND ANALYSIS
# =====================================================

st.divider()
st.subheader("Multi Timeframe Trend Analysis")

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

            candles = add_indicators(candles)

            candle_data[frame] = candles

            trend = get_trend(candles)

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


# =====================================================
# TRADING SIGNAL
# =====================================================

st.divider()
st.subheader("MS AI Trading Signal")

# Delta confirmation आने तक WAIT
signal = "WAIT"

st.warning(
    "WAIT – VWAP Trend Analysis पूरा हुआ है। "
    "Option Delta confirmation मिलने के बाद ही BUY Signal बनेगा।"
)


# =====================================================
# TRADING CHARTS
# =====================================================

st.divider()
st.subheader("📊 MS AI TradingView Style Charts")

st.caption(
    "Candlesticks | VWAP | Day High | Day Low | "
    "Zoom | Pan | Drawing Tools"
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

for tab, frame in zip(chart_tabs, chart_frames):

    with tab:
        build_chart(
            candle_data.get(
                frame,
                pd.DataFrame()
            ),
            frame,
            signal
        )


# =====================================================
# OPTION CHAIN
# =====================================================

st.divider()
st.subheader("Option Chain")

try:
    expiries = fetch_option_expiries(
        instrument_id
    )

    if not expiries:
        st.warning("Expiry data उपलब्ध नहीं है।")
        st.stop()

    expiry = st.selectbox(
        "Select Expiry",
        expiries
    )

    chain = fetch_option_chain(
        instrument_id,
        expiry
    )

    chain_df = build_chain_table(chain)

    if chain_df.empty:
        st.warning("Option Chain खाली है।")
        st.stop()

    try:
        pcr = calculate_pcr(chain_df)
    except Exception:
        pcr = None

    try:
        oi_bias = calculate_oi_bias(chain_df)
    except Exception:
        oi_bias = "N/A"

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
    st.error(f"Option Chain Error: {error}")
    st.stop()


# =====================================================
# ZERO HERO SCANNER
# =====================================================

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
        "WAIT – VWAP और ATM Option Delta confirmation "
        "पूरी होने के बाद Zero Hero Scanner candidates दिखाएगा।"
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


# =====================================================
# FOOTER
# =====================================================

st.divider()

if market_open():
    st.caption("🟢 Market Status: OPEN")
else:
    st.caption("🔴 Market Status: CLOSED")

st.caption(
    "MS AI केवल Analysis और Trading Signals दिखाता है। "
    "यह अपने आप कोई Live Order Place नहीं करता।"
)

st.caption(
    f"Last Refresh (IST): "
    f"{datetime.now(IST).strftime('%d-%m-%Y %I:%M:%S %p')}"
)
