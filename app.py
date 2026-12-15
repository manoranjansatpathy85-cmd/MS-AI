import streamlit as st
import pandas as pd
import threading
import time
from datetime import datetime, timedelta, time as dt_time
from zoneinfo import ZoneInfo

from sahiapi import SahiAPI, SahiFeed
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
            "feed": None,
            "feed_thread": None,
            "feed_started": False,
            "ticks": {},
            "feed_error": None,
            "subscribed": set(),
            "candles": {},
            "candles_at": {},
            "chain": None,
            "chain_at": 0,
            "chain_error": None,
            "lock": threading.Lock(),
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


def on_tick(data, meta):
    if not isinstance(data, dict):
        return

    instrument_id = field(
        data,
        "instrument_id",
        "security_id",
        "id"
    )

    if instrument_id is None:
        return

    with STATE["lock"]:
        STATE["ticks"][str(instrument_id)] = {
            "data": data,
            "time": time.time(),
        }


def consume_feed():
    try:
        STATE["feed"].consume()
    except Exception as error:
        STATE["feed_error"] = str(error)


def start_feed(instrument_id):
    if STATE["feed"] is None:
        STATE["feed"] = SahiFeed(STATE["api"])

    instrument_id = int(instrument_id)

    if instrument_id not in STATE["subscribed"]:
        STATE["feed"].subscribe_ltp(
            [instrument_id],
            on_data_received=on_tick
        )
        STATE["subscribed"].add(instrument_id)

    if not STATE["feed_started"]:
        STATE["feed_thread"] = threading.Thread(
            target=consume_feed,
            daemon=True
        )
        STATE["feed_thread"].start()
        STATE["feed_started"] = True


def get_tick(instrument_id):
    if instrument_id is None:
        return None

    with STATE["lock"]:
        item = STATE["ticks"].get(str(instrument_id))

    if not item:
        return None

    if time.time() - item["time"] > 20:
        return None

    return item["data"]


def get_live_price(instrument_id):
    tick = get_tick(instrument_id)

    if not tick:
        return None

    return rupees(
        field(
            tick,
            "last_trade_price",
            "ltp",
            "last_price"
        )
    )


def fetch_candles(instrument_id, frame):
    now = datetime.now(IST)
    to_ms = int(now.timestamp() * 1000)
    from_ms = int(
        (now - timedelta(days=12)).timestamp() * 1000
    )

    response = STATE["api"].get_candles(
        instrument_id=int(instrument_id),
        size=frame,
        from_ms=from_ms,
        to_ms=to_ms,
        include_partial=True
    )

    candle_rows = response.get("candles", [])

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

    return data.sort_values("timestamp").reset_index(drop=True)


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
    try:
        response = STATE["api"].get_option_chain(
            int(instrument_id)
        )

        if not isinstance(response, dict):
            raise ValueError("Option Chain response गलत है।")

        return response

    except Exception as e:
        st.error(f"Option Chain Error: {e}")
        return None

    return num(field(greeks, name, name.lower()))

def get_greeks(leg, greek):
    if not isinstance(leg, dict):
        return None

    greeks = leg.get("greeks", {})

    if not isinstance(greeks, dict):
        return None

    value = greeks.get(greek)

    return num(value)


def build_chain_table(chain):
    strikes = field(chain, "strikes", default=[])

    if not isinstance(strikes, list):
        return None, None, None, []

    rows = []
    choices = []

    for item in strikes:
        if not isinstance(item, dict):
            continue

        strike_raw = num(
            field(item, "strike_price", "strike")
        )

        if strike_raw is None:
            continue

        strike = (
            strike_raw / 100
            if strike_raw > 100000
            else strike_raw
        )

        for side in ["CE", "PE"]:
            leg = field(
                item,
                side.lower(),
                side,
                default={}
            )

            if not isinstance(leg, dict):
                continue

            instrument_id = field(
                leg,
                "instrument_id",
                "security_id",
                "id"
            )

            premium_raw = num(
                field(
                    leg,
                    "last_trade_price",
                    "ltp",
                    "last_price"
                )
            )

            premium = (
                premium_raw / 100
                if premium_raw is not None
                else None
            )

            oi = num(
                field(
                    leg,
                    "open_interest",
                    "oi",
                    default=0
                ),
                0
            )

            previous_oi = num(
                field(
                    leg,
                    "prev_open_interest",
                    "previous_open_interest",
                    "oi_previous",
                    default=0
                ),
                0
            )

            volume = num(
                field(
                    leg,
                    "volume_today",
                    "volume",
                    default=0
                ),
                0
            )

            iv = num(
                field(
                    leg,
                    "implied_volatility",
                    "iv"
                )
            )

            row = {
                "Strike": strike,
                "Option": side,
                "Instrument ID": instrument_id,
                "Premium": premium,
                "Volume": volume,
                "OI": oi,
                "OI Change": oi - previous_oi,
                "IV": iv,
                "Delta": get_greeks(leg, "delta"),
                "Gamma": get_greeks(leg, "gamma"),
                "Theta": get_greeks(leg, "theta"),
                "Vega": get_greeks(leg, "vega"),
            }

            rows.append(row)

            if instrument_id is not None:
                choices.append(str(instrument_id))

    if not rows:
        return None, None, None, []

    df = pd.DataFrame(rows)

    ce_oi = df.loc[
        df["Option"] == "CE", "OI"
    ].sum()

    pe_oi = df.loc[
        df["Option"] == "PE", "OI"
    ].sum()

    pcr = pe_oi / ce_oi if ce_oi > 0 else None

    oi_bias = (
        "PUT OI अधिक"
        if pe_oi > ce_oi
        else "CALL OI अधिक"
        if ce_oi > pe_oi
        else "NEUTRAL"
    )

    return pcr, oi_bias, df, choices


def expiry_is_today(value):
    if not value:
        return False

    try:
        if isinstance(value, datetime):
            expiry = value.date()
        else:
            expiry = datetime.strptime(
                str(value)[:10],
                "%Y-%m-%d"
            ).date()

        return expiry == datetime.now(IST).date()

    except Exception:
        return False


def zero_hero_scan(df, spot, direction, expiry_today):
    if df is None or df.empty or spot is None:
        return pd.DataFrame()

    results = []

    theta_limit = 0.20 if expiry_today else 0.12

    for _, row in df.iterrows():
        strike = num(row["Strike"])
        side = row["Option"]

        premium = num(row["Premium"])
        delta = num(row["Delta"])
        gamma = num(row["Gamma"])
        theta = num(row["Theta"])
        iv = num(row["IV"])
        volume = num(row["Volume"])
        oi = num(row["OI"])

        if strike is None:
            continue

        # केवल OTM विकल्प
        if side == "CE" and strike <= spot:
            continue

        if side == "PE" and strike >= spot:
            continue

        required = [
            premium, delta, gamma, theta,
            iv, volume, oi
        ]

        if any(value is None for value in required):
            results.append({
                "Strike": strike,
                "Option": side,
                "Premium": premium,
                "Delta": delta,
                "Gamma": gamma,
                "Theta": theta,
                "IV": iv,
                "Volume": volume,
                "OI": oi,
                "Score": 0,
                "Signal": "RED",
                "Reason": "Data missing",
            })
            continue

        correct_direction = (
            (side == "CE" and direction == "BULLISH")
            or
            (side == "PE" and direction == "BEARISH")
        )

        score = 0
        reasons = []

        if correct_direction:
            score += 20
        else:
            reasons.append("Direction mismatch")

        if 0.08 <= abs(delta) <= 0.35:
            score += 15
        else:
            reasons.append("Delta range")

        if gamma > 0:
            score += 15
        else:
            reasons.append("Gamma weak")

        theta_burden = (
            abs(theta) / premium
            if premium > 0
            else 999
        )

        if theta < 0 and theta_burden <= theta_limit:
            score += 20
        else:
            reasons.append("Theta risk")

        if 0 < iv < 300:
            score += 10
        else:
            reasons.append("IV invalid")

        if volume > 0:
            score += 10
        else:
            reasons.append("Volume missing")

        if oi > 0:
            score += 10
        else:
            reasons.append("OI missing")

        green_allowed = (
            correct_direction
            and premium > 0
            and 0.08 <= abs(delta) <= 0.35
            and gamma > 0
            and theta < 0
            and theta_burden <= theta_limit
            and 0 < iv < 300
            and volume > 0
            and oi > 0
            and score >= 85
        )

        if green_allowed:
            signal = "GREEN"
        elif score >= 55:
            signal = "YELLOW"
        else:
            signal = "RED"

        results.append({
            "Strike": strike,
            "Option": side,
            "Premium": premium,
            "Delta": delta,
            "Gamma": gamma,
            "Theta": theta,
            "IV": iv,
            "Volume": volume,
            "OI": oi,
            "Score": score,
            "Signal": signal,
            "Reason": ", ".join(reasons) if reasons else "Setup suitable",
        })

    return pd.DataFrame(results)
    st.title("🚀 MS AI – AI Trading Dashboard")
st.caption("NIFTY 50 | SENSEX | CE / PE")

st.info(
    "MS AI संकेत दिखाता है। यह अपने आप कोई ऑर्डर नहीं लगाएगा।"
)

c1, c2, c3 = st.columns(3)
c1.metric("Stop Loss", "10 Points")
c2.metric("Target 1", "+20 Points")
c3.metric("Target 2", "+30 Points")

st.divider()

market_name = st.selectbox(
    "Index चुनें",
    list(INDEXES.keys())
)

instrument_id = INDEXES[market_name]

st.write(
    f"Selected: {market_name} | ID: {instrument_id}"
)

st.divider()

st.subheader("Sahi API Connection")

if STATE["api"] is None:
    try:
        api_key = st.secrets["SAHI_API_KEY_ID"]
        api_secret = st.secrets["SAHI_API_SECRET"]

        STATE["api"] = SahiAPI.from_credentials(
            key_id=api_key,
            secret=api_secret
        )

        st.success("Sahi API Connected")

    except Exception as error:
        st.error("API Connection Failed")
        st.code(str(error))

if STATE["api"] is not None:
    try:
        start_feed(instrument_id)
        st.success("Live Feed Started")
    except Exception as error:
        STATE["feed_error"] = str(error)
        st.error("Live Feed Error")
        st.code(str(error))

st_autorefresh(
    interval=1000,
    key="ms_ai_refresh"
)

if st.button("🔄 Refresh"):
    st.rerun()

if STATE["feed_error"]:
    st.warning(STATE["feed_error"])

st.divider()

st.subheader("Live Index Price")

spot = get_live_price(instrument_id)
index_fresh = spot is not None

if index_fresh:
    st.metric(
        market_name,
        f"₹{spot:.2f}"
    )
else:
    st.warning("Fresh live index price उपलब्ध नहीं है।")

st.divider()

st.subheader("Live Trend – EMA 9 / EMA 20")

trends = {}

trend_columns = st.columns(4)

for i, frame in enumerate(FRAMES):
    trends[frame] = "WAIT"

    try:
        cache_key = (instrument_id, frame)

        cached = STATE["candles"].get(cache_key)
        cached_at = STATE["candles_at"].get(cache_key, 0)

        if cached is None or time.time() - cached_at > 60:
            candles = fetch_candles(
                instrument_id,
                frame
            )

            candles = add_indicators(candles)

            if not candles.empty:
                STATE["candles"][cache_key] = candles
                STATE["candles_at"][cache_key] = time.time()
                cached = candles

        trends[frame] = get_trend(cached)

    except Exception as error:
        st.warning(f"{frame} Error: {error}")

    trend_columns[i].metric(
        frame,
        trends[frame]
    )

st.divider()

st.subheader("Option Chain")

if (
    STATE["chain"] is None
    or time.time() - STATE["chain_at"] > 60
):
    try:
        STATE["chain"] = fetch_option_chain(instrument_id)
        STATE["chain_at"] = time.time()
        STATE["chain_error"] = None

    except Exception as error:
        STATE["chain_error"] = str(error)

if STATE["chain_error"]:
    st.error("Option Chain Error")
    st.code(STATE["chain_error"])

chain = STATE["chain"]

pcr = None
oi_bias = None
option_df = None
option_ids = []

if chain:
    pcr, oi_bias, option_df, option_ids = build_chain_table(chain)

    if option_df is not None:
        m1, m2 = st.columns(2)

        m1.metric(
            "PCR",
            f"{pcr:.2f}" if pcr is not None else "N/A"
        )

        m2.metric("OI Bias", oi_bias)

        st.dataframe(
            option_df,
            use_container_width=True,
            hide_index=True
        )

    with st.expander("Option Chain Diagnostic"):
        st.write("Chain keys:")
        st.write(list(chain.keys()))

        strikes = field(chain, "strikes", default=[])

        if strikes:
            st.json(strikes[0])

st.divider()

st.subheader("Zero Hero Scanner")

expiry_value = field(
    chain,
    "expiry",
    "expiry_date",
    "expiryDate"
) if isinstance(chain, dict) else None

expiry_today = expiry_is_today(expiry_value)

if expiry_today:
    st.warning("Expiry Mode")
else:
    st.info("Normal Mode")

if (
    trends["30m"] == "BULLISH"
    and trends["15m"] == "BULLISH"
    and trends["5m"] == "BULLISH"
):
    scanner_direction = "BULLISH"

elif (
    trends["30m"] == "BEARISH"
    and trends["15m"] == "BEARISH"
    and trends["5m"] == "BEARISH"
):
    scanner_direction = "BEARISH"

else:
    scanner_direction = "WAIT"

st.write("Scanner Direction:", scanner_direction)

chain_fresh = (
    chain is not None
    and STATE["chain_error"] is None
    and time.time() - STATE["chain_at"] <= 90
)

if (
    market_open()
    and index_fresh
    and chain_fresh
    and option_df is not None
    and not option_df.empty
    and scanner_direction != "WAIT"
):
    scan_df = zero_hero_scan(
        option_df,
        spot,
        scanner_direction,
        expiry_today
    )

    if not scan_df.empty:
        scan_df = scan_df.sort_values(
            "Score",
            ascending=False
        )

        def color_signal(value):
            if value == "GREEN":
                return (
                    "background-color: #087f23;"
                    "color: white; font-weight: bold"
                )

            if value == "YELLOW":
                return (
                    "background-color: #f9a825;"
                    "color: black; font-weight: bold"
                )

            return (
                "background-color: #c62828;"
                "color: white; font-weight: bold"
            )

        st.dataframe(
            scan_df.style.map(
                color_signal,
                subset=["Signal"]
            ),
            use_container_width=True,
            hide_index=True
        )

        best = scan_df.iloc[0]

        if best["Signal"] == "GREEN":
            st.success(
                f"🟢 GREEN Candidate: "
                f"{best['Strike']} {best['Option']} "
                f"| Score: {best['Score']}"
            )

        elif best["Signal"] == "YELLOW":
            st.warning(
                f"🟡 WAIT: {best['Strike']} {best['Option']} "
                f"| Score: {best['Score']}"
            )

        else:
            st.error("🔴 मजबूत Zero Hero setup नहीं मिला।")

    else:
        st.warning("अभी योग्य OTM विकल्प नहीं मिला।")

else:
    st.warning(
        "Fresh live data और तीनों timeframe की एक दिशा जरूरी है। "
        "अभी GREEN संकेत नहीं दिखाया जाएगा।"
    )

st.divider()

st.subheader("MS AI Trading Signal")

if not market_open():
    st.warning("Market बंद है – NO TRADE")

elif not index_fresh:
    st.warning("Live index data नहीं है – NO TRADE")

elif (
    all(trends[f] == "BULLISH" for f in MAIN_FRAMES)
    and trends["3m"] == "BULLISH"
):
    st.success("🟢 BUY CE Signal")

elif (
    all(trends[f] == "BEARISH" for f in MAIN_FRAMES)
    and trends["3m"] == "BEARISH"
):
    st.error("🔴 BUY PE Signal")

else:
    st.info("NO TRADE – Setup पूरा नहीं है।")

st.caption(
    "MS AI केवल संकेत और जानकारी दिखाता है। "
    "ऑर्डर लगाने से पहले Sahi में contract, "
    "premium और जोखिम स्वयं जाँचें।"
)
