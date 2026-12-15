
import streamlit as st
import pandas as pd
import time
from datetime import datetime, timedelta, time as dt_time
from zoneinfo import ZoneInfo

from sahiapi import SahiAPI
from streamlit_autorefresh import st_autorefresh


IST = ZoneInfo("Asia/Kolkata")

SL_POINTS = 10
TARGET_1 = 20
TARGET_2 = 30

INDEXES = {
    "NIFTY 50": 10854,
    "SENSEX": 736320,
}

FRAMES = ["30m", "15m", "5m", "3m"]
MAIN_FRAMES = ["30m", "15m", "5m"]


st.set_page_config(
    page_title="MS AI Trading Dashboard",
    page_icon="🚀",
    layout="wide"
)


def get_state():
    if "ms_ai_state" not in st.session_state:
        st.session_state["ms_ai_state"] = {
            "api": None,
            "candles": {},
            "candles_at": {},
            "chain": None,
            "chain_at": 0,
            "chain_instrument": None,
            "chain_error": None,
            "last_candle_request": 0,
            "last_ltp": None,
            "last_ltp_at": 0,
            "last_ltp_instrument": None,
            "api_error": None,
        }

    return st.session_state["ms_ai_state"]


STATE = get_state()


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


def field(data, *names, default=None):
    if not isinstance(data, dict):
        return default

    for name in names:
        if name in data and data[name] is not None:
            return data[name]

    return default


def market_open():
    now = datetime.now(IST)

    if now.weekday() >= 5:
        return False

    return (
        dt_time(9, 15)
        <= now.time()
        <= dt_time(15, 30)
    )


def connect_api():
    if STATE["api"] is not None:
        return True

    try:
        api_key = st.secrets["SAHI_API_KEY_ID"]
        api_secret = st.secrets["SAHI_API_SECRET"]

        STATE["api"] = SahiAPI.from_credentials(
            key_id=api_key,
            secret=api_secret
        )

        STATE["api_error"] = None
        return True

    except Exception as error:
        STATE["api_error"] = str(error)
        return False


def fetch_live_price(instrument_id):
    now = time.time()

    if (
        STATE["last_ltp"] is not None
        and STATE["last_ltp_instrument"] == instrument_id
        and now - STATE["last_ltp_at"] < 4.5
    ):
        return STATE["last_ltp"]

    response = STATE["api"].get_ltp(int(instrument_id))

    data = field(response, "data", default={})

    quote = data.get(str(instrument_id))

    if not isinstance(quote, dict):
        return None

    price = rupees(
        field(quote, "last_trade_price")
    )

    if price is not None:
        STATE["last_ltp"] = price
        STATE["last_ltp_at"] = now
        STATE["last_ltp_instrument"] = instrument_id

    return price


def fetch_candles(instrument_id, frame):
    elapsed = (
        time.time() - STATE["last_candle_request"]
    )

    if elapsed < 0.55:
        time.sleep(0.55 - elapsed)

    now = datetime.now(IST)

    to_ms = int(now.timestamp() * 1000)

    from_ms = int(
        (now - timedelta(days=12)).timestamp() * 1000
    )

    STATE["last_candle_request"] = time.time()

    response = STATE["api"].get_candles(
        instrument_id=int(instrument_id),
        size=frame,
        from_ms=from_ms,
        to_ms=to_ms,
        include_partial=True
    )

    candle_rows = field(
        response,
        "candles",
        default=[]
    )

    if not candle_rows:
        return pd.DataFrame()

    data = pd.DataFrame(
        candle_rows,
        columns=[
            "timestamp",
            "open",
            "high",
            "low",
            "close",
            "volume"
        ]
    )

    data["timestamp"] = pd.to_datetime(
        data["timestamp"],
        unit="ms",
        utc=True
    ).dt.tz_convert(IST)

    for column in ["open", "high", "low", "close"]:
        data[column] = pd.to_numeric(
            data[column],
            errors="coerce"
        ) / 100

    data["volume"] = pd.to_numeric(
        data["volume"],
        errors="coerce"
    )

    data = data.dropna(
        subset=["open", "high", "low", "close"]
    )

    return (
        data.sort_values("timestamp")
        .reset_index(drop=True)
    )


def add_indicators(data):
    if data is None or data.empty:
        return data

    data = data.copy()

    data["EMA9"] = data["close"].ewm(
        span=9,
        adjust=False
    ).mean()

    data["EMA20"] = data["close"].ewm(
        span=20,
        adjust=False
    ).mean()

    return data


def get_trend(data):
    if data is None or len(data) < 20:
        return "WAIT"

    latest = data.iloc[-1]

    close = num(latest["close"])
    ema9 = num(latest["EMA9"])
    ema20 = num(latest["EMA20"])

    if None in (close, ema9, ema20):
        return "WAIT"

    if close > ema9 > ema20:
        return "BULLISH"

    if close < ema9 < ema20:
        return "BEARISH"

    return "SIDEWAYS"


def fetch_option_chain(instrument_id):
    response = STATE["api"].get_option_chain(
        int(instrument_id)
    )

    if not isinstance(response, dict):
        raise ValueError("Option Chain response गलत है।")

    if not isinstance(response.get("strikes"), list):
        raise ValueError("Option Chain में strikes नहीं मिले।")

    return response


def get_greeks(leg, greek):
    if not isinstance(leg, dict):
        return None

    greeks = leg.get("greeks")

    if not isinstance(greeks, dict):
        return None

    return num(greeks.get(greek))
def build_chain_table(chain):
    results = []

    if not isinstance(chain, dict):
        return pd.DataFrame()

    strikes = chain.get("strikes", [])

    if isinstance(strikes, dict):
        strikes = list(strikes.values())

    for item in strikes:
        if not isinstance(item, dict):
            continue

        strike_raw = item.get("strike", item.get("strike_price"))
        if strike_raw is None:
            continue

        try:
            strike = float(strike_raw)
            if strike > 100000:
                strike = strike / 100
        except (TypeError, ValueError):
            continue

        ce = item.get("CE", item.get("ce", {})) or {}
        pe = item.get("PE", item.get("pe", {})) or {}

        if not isinstance(ce, dict):
            ce = {}
        if not isinstance(pe, dict):
            pe = {}

        def leg_value(leg, *names):
            for name in names:
                value = leg.get(name)
                if value is not None:
                    return value
            return None

        ce_oi = num(leg_value(ce, "oi", "open_interest"))
        pe_oi = num(leg_value(pe, "oi", "open_interest"))

        ce_prev_oi = num(
            leg_value(ce, "previous_oi", "prev_oi", "previous_open_interest")
        )
        pe_prev_oi = num(
            leg_value(pe, "previous_oi", "prev_oi", "previous_open_interest")
        )

        results.append({
            "Strike": strike,

            "CE LTP": num(leg_value(ce, "last_price", "ltp", "last_trade_price")),
            "CE Volume": num(leg_value(ce, "volume", "volume_today", "total_volume")),
            "CE OI": ce_oi,
            "CE OI Change": ce_oi - ce_prev_oi if ce_oi is not None and ce_prev_oi is not None else None,
            "CE IV": num(leg_value(ce, "iv", "implied_volatility")),
            "CE Delta": get_greeks(ce, "delta"),
            "CE Gamma": get_greeks(ce, "gamma"),
            "CE Theta": get_greeks(ce, "theta"),
            "CE Vega": get_greeks(ce, "vega"),

            "PE LTP": num(leg_value(pe, "last_price", "ltp", "last_trade_price")),
            "PE Volume": num(leg_value(pe, "volume", "volume_today", "total_volume")),
            "PE OI": pe_oi,
            "PE OI Change": pe_oi - pe_prev_oi if pe_oi is not None and pe_prev_oi is not None else None,
            "PE IV": num(leg_value(pe, "iv", "implied_volatility")),
            "PE Delta": get_greeks(pe, "delta"),
            "PE Gamma": get_greeks(pe, "gamma"),
            "PE Theta": get_greeks(pe, "theta"),
            "PE Vega": get_greeks(pe, "vega"),
        })

    return pd.DataFrame(results)


def expiry_is_today(expiry):
    if not expiry:
        return False

    try:
        if isinstance(expiry, (int, float)):
            expiry_date = datetime.fromtimestamp(
                expiry / 1000, tz=ZoneInfo("Asia/Kolkata")
            ).date()
        else:
            expiry_date = pd.to_datetime(expiry).date()

        today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
        return expiry_date == today

    except Exception:
        return False


def zero_hero_scan(chain_df, spot_price=None, expiry_mode=False):
    if chain_df is None or chain_df.empty:
        return {
            "status": "RED",
            "message": "Option Chain data available nahi hai.",
            "candidates": pd.DataFrame()
        }

    candidates = []

    for _, row in chain_df.iterrows():
        for side in ("CE", "PE"):
            premium = num(row.get(f"{side} LTP"))
            volume = num(row.get(f"{side} Volume"))
            oi = num(row.get(f"{side} OI"))
            oi_change = num(row.get(f"{side} OI Change"))
            iv = num(row.get(f"{side} IV"))
            delta = num(row.get(f"{side} Delta"))
            gamma = num(row.get(f"{side} Gamma"))
            theta = num(row.get(f"{side} Theta"))

            if any(v is None for v in [premium, volume, oi, iv, delta, gamma, theta]):
                continue

            if premium <= 0 or volume <= 0 or oi <= 0:
                continue

            score = 0
            reasons = []

            abs_delta = abs(delta)

            if 0.20 <= abs_delta <= 0.65:
                score += 2
                reasons.append("Delta suitable")

            if gamma > 0:
                score += 1
                reasons.append("Gamma positive")

            if theta < 0:
                score += 1
                reasons.append("Theta checked")

            if 5 <= iv <= 60:
                score += 1
                reasons.append("IV range suitable")

            if volume >= 1000:
                score += 2
                reasons.append("Volume active")

            if oi_change is not None and oi_change > 0:
                score += 2
                reasons.append("OI increasing")

            if expiry_mode:
                if abs_delta >= 0.30:
                    score += 1
                    reasons.append("Expiry mode Delta check")

                if premium <= 200:
                    score += 1
                    reasons.append("Expiry premium check")

            if score >= 7:
                status = "GREEN"
            elif score >= 4:
                status = "YELLOW"
            else:
                status = "RED"

            candidates.append({
                "Status": status,
                "Side": side,
                "Strike": row.get("Strike"),
                "Premium": premium,
                "Score": score,
                "Volume": volume,
                "OI": oi,
                "OI Change": oi_change,
                "IV": iv,
                "Delta": delta,
                "Gamma": gamma,
                "Theta": theta,
                "Reasons": ", ".join(reasons)
            })

    if not candidates:
        return {
            "status": "RED",
            "message": "Valid option data nahi mila. Scanner signal nahi de raha.",
            "candidates": pd.DataFrame()
        }

    result_df = pd.DataFrame(candidates)
    result_df = result_df.sort_values(
        by="Score", ascending=False
    ).reset_index(drop=True)

    best = result_df.iloc[0]

    return {
        "status": best["Status"],
        "message": f'{best["Side"]} {best["Strike"]} | Score: {best["Score"]}',
        "candidates": result_df
        }
    st.title("🚀 MS AI – AI Trading Dashboard")

IST = ZoneInfo("Asia/Kolkata")

st_autorefresh(interval=5000, key="ms_ai_refresh")

# INDEX SELECTION
index_name = st.selectbox(
    "Index चुनें",
    ["NIFTY 50", "SENSEX"]
)

instrument_id = st.number_input(
    "Index Instrument ID",
    min_value=1,
    value=13 if index_name == "NIFTY 50" else 736320,
    step=1
)

st.caption(f"Selected Index: {index_name} | Instrument ID: {int(instrument_id)}")

# API CONNECTION
if STATE["api"] is None:
    if st.button("🔌 Connect Sahi API"):
        try:
            api_key = st.secrets["SAHI_API_KEY_ID"]
            api_secret = st.secrets["SAHI_API_SECRET"]

            if connect_api(api_key, api_secret):
                st.success("Sahi API Connected")
                st.rerun()
            else:
                st.error("API connection nahi hua.")

        except Exception as e:
            st.error(f"API Error: {e}")

if STATE["api"] is None:
    st.warning("Pehle Sahi API connect karein.")
    st.stop()

# LIVE PRICE
try:
    spot_price = fetch_live_price(int(instrument_id))

    if spot_price is not None:
        st.metric("LIVE INDEX PRICE", f"₹ {spot_price:.2f}")
    else:
        st.warning("Live price abhi available nahi hai.")

except Exception as e:
    spot_price = None
    st.error(f"Live Price Error: {e}")

st.divider()

# MULTI TIMEFRAME TREND
st.subheader("📊 Multi Timeframe Trend")

timeframes = [
    ("30 Minutes", 30),
    ("15 Minutes", 15),
    ("5 Minutes", 5),
    ("3 Minutes", 3)
]

trend_values = {}

cols = st.columns(4)

for i, (label, size) in enumerate(timeframes):
    try:
        candles = fetch_candles(int(instrument_id), size)

        if candles is not None and not candles.empty:
            candles = add_indicators(candles)
            trend = get_trend(candles)
        else:
            trend = "DATA NOT AVAILABLE"

    except Exception:
        trend = "DATA NOT AVAILABLE"

    trend_values[size] = trend

    with cols[i]:
        st.write(f"**{label}**")

        if trend == "BULLISH":
            st.success("BULLISH")
        elif trend == "BEARISH":
            st.error("BEARISH")
        else:
            st.warning(str(trend))

# FINAL SIGNAL
st.divider()
st.subheader("🎯 MS AI Trading Signal")

main_trends = [
    trend_values.get(30),
    trend_values.get(15),
    trend_values.get(5)
]

entry_trend = trend_values.get(3)

if all(x == "BULLISH" for x in main_trends) and entry_trend == "BULLISH":
    signal = "BUY CE"
    st.success("🟢 BUY CE SIGNAL")

elif all(x == "BEARISH" for x in main_trends) and entry_trend == "BEARISH":
    signal = "BUY PE"
    st.error("🔴 BUY PE SIGNAL")

else:
    signal = "WAIT"
    st.warning("🟡 WAIT – Sabhi timeframe ki direction ek nahi hai.")

st.write(f"**Current Signal: {signal}**")

st.caption("Stop Loss: 10 points on CE/PE premium")
st.caption("Target 1: +20 points | Target 2: +30 points")

# OPTION CHAIN
st.divider()
st.subheader("📋 Option Chain")

try:
    chain = fetch_option_chain(int(instrument_id))

    if chain:
        chain_df = build_chain_table(chain)

        if not chain_df.empty:
            st.dataframe(
                chain_df,
                use_container_width=True,
                hide_index=True
            )

            # PCR
            ce_oi_total = pd.to_numeric(
                chain_df["CE OI"], errors="coerce"
            ).sum()

            pe_oi_total = pd.to_numeric(
                chain_df["PE OI"], errors="coerce"
            ).sum()

            pcr = pe_oi_total / ce_oi_total if ce_oi_total > 0 else None

            if pcr is not None:
                st.metric("PCR", f"{pcr:.2f}")
            else:
                st.warning("PCR data available nahi hai.")

        else:
            st.warning("Option Chain data nahi mila.")

    else:
        st.warning("Option Chain abhi available nahi hai.")

except Exception as e:
    st.error(f"Option Chain Error: {e}")

# ZERO HERO SCANNER
st.divider()
st.subheader("⚡ ZERO HERO SCANNER")

expiry_mode = st.checkbox("Expiry Mode")

try:
    if "chain_df" in locals() and not chain_df.empty:
        scan = zero_hero_scan(
            chain_df,
            spot_price,
            expiry_mode
        )

        if scan["status"] == "GREEN":
            st.success("🟢 GREEN – Potential Candidate")
        elif scan["status"] == "YELLOW":
            st.warning("🟡 YELLOW – Wait")
        else:
            st.error("🔴 RED – Weak Setup / Data Missing")

        st.write(scan["message"])

        if not scan["candidates"].empty:
            st.dataframe(
                scan["candidates"],
                use_container_width=True,
                hide_index=True
            )
    else:
        st.warning("Scanner ke liye Option Chain data zaroori hai.")

except Exception as e:
    st.error(f"Zero Hero Scanner Error: {e}")

st.divider()

st.caption("MS AI केवल संकेत और जानकारी दिखाता है।")
st.caption("ऑर्डर लगाने से पहले Sahi में contract, premium और जोखिम स्वयं जाँचें।")
st.caption("GREEN लाभ की गारंटी नहीं है। बाजार में जोखिम रहता है।")
    
