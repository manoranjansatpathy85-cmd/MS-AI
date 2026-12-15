import streamlit as st
import pandas as pd
import threading
import time
from datetime import datetime, date, time as dt_time
from zoneinfo import ZoneInfo

from sahiapi import SahiAPI
from sahiapi import SahiFeed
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
ENTRY_FRAME = "3m"


st.set_page_config(
    page_title="MS AI – Trading Dashboard",
    page_icon="🚀",
    layout="wide"
)


def get_state():
    if "ms_state" not in st.session_state:
        st.session_state.ms_state = {
            "api": None,
            "feed": None,
            "thread": None,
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

    return st.session_state.ms_state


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


def paise(value):
    result = num(value)

    if result is None:
        return None

    return result / 100


def field(data, *names, default=None):
    if not isinstance(data, dict):
        return default

    for name in names:
        if name in data and data[name] is not None:
            return data[name]

    return default


def unwrap_response(response):
    if isinstance(response, dict):
        for key in ("data", "result", "response"):
            value = response.get(key)

            if isinstance(value, dict):
                return value

    return response


def on_tick(tick):
    if not isinstance(tick, dict):
        return

    instrument_id = field(
        tick,
        "instrument_id",
        "security_id",
        "id"
    )

    if instrument_id is None:
        return

    STATE["ticks"][str(instrument_id)] = {
        "data": tick,
        "time": time.time(),
    }


def consume_feed():
    while True:
        try:
            feed = STATE.get("feed")

            if feed is None:
                time.sleep(1)
                continue

            tick = feed.get_data()

            if tick:
                on_tick(tick)

        except Exception as error:
            STATE["feed_error"] = str(error)
            time.sleep(1)


def start_feed():
    if STATE["thread"] is not None:
        return

    STATE["thread"] = threading.Thread(
        target=consume_feed,
        daemon=True
    )

    STATE["thread"].start()


def get_tick(instrument_id):
    if instrument_id is None:
        return None

    item = STATE["ticks"].get(str(instrument_id))

    if not item:
        return None

    if time.time() - item["time"] > 15:
        return None

    return item["data"]


def market_open():
    now = datetime.now(IST)

    if now.weekday() >= 5:
        return False

    current = now.time()

    return (
        current >= dt_time(9, 15)
        and current <= dt_time(15, 30)
    )


def trend(data):
    if data is None or len(data) < 20:
        return "WAIT"

    latest = data.iloc[-1]

    ema9 = num(latest.get("EMA9"))
    ema20 = num(latest.get("EMA20"))
    close = num(latest.get("close"))

    if None in (ema9, ema20, close):
        return "WAIT"

    if close > ema9 > ema20:
        return "BULLISH"

    if close < ema9 < ema20:
        return "BEARISH"

    return "SIDEWAYS"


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
    def apply_tick(instrument_id, price):
    if instrument_id is None or price is None:
        return

    key = str(instrument_id)

    if key not in STATE["ticks"]:
        STATE["ticks"][key] = {
            "data": {},
            "time": time.time(),
        }

    STATE["ticks"][key]["data"]["last_price"] = price
    STATE["ticks"][key]["time"] = time.time()


def greek(leg, name):
    if not isinstance(leg, dict):
        return None

    greeks = field(leg, "greeks", "Greeks", default={})

    if not isinstance(greeks, dict):
        return None

    return num(field(greeks, name, name.lower()))


def build_chain_table(chain, spot):
    chain = unwrap_response(chain)

    if not isinstance(chain, dict):
        return None, None, []

    strikes = field(chain, "strikes", default=[])

    if not isinstance(strikes, list):
        return None, None, []

    rows = []
    choices = []

    for item in strikes:
        if not isinstance(item, dict):
            continue

        strike_raw = num(field(item, "strike_price", "strike"))
        if strike_raw is None:
            continue

        strike = strike_raw / 100 if strike_raw > 100000 else strike_raw

        for side in ("ce", "pe"):
            leg = field(item, side, side.upper(), default={})

            if not isinstance(leg, dict):
                continue

            instrument_id = field(
                leg,
                "instrument_id",
                "security_id",
                "id"
            )

            ltp = paise(field(leg, "last_trade_price", "ltp", "last_price"))

            oi = num(field(
                leg,
                "open_interest",
                "oi",
                default=0
            ), 0)

            previous_oi = num(field(
                leg,
                "prev_open_interest",
                "previous_open_interest",
                "oi_previous",
                default=0
            ), 0)

            volume = num(field(
                leg,
                "volume_today",
                "volume",
                default=0
            ), 0)

            iv = num(field(
                leg,
                "implied_volatility",
                "iv"
            ))

            delta = greek(leg, "delta")
            gamma = greek(leg, "gamma")
            theta = greek(leg, "theta")

            row = {
                "strike": strike,
                "type": side.upper(),
                "instrument_id": str(instrument_id) if instrument_id is not None else None,
                "premium": ltp,
                "oi": oi,
                "previous_oi": previous_oi,
                "oi_change": oi - previous_oi,
                "volume": volume,
                "iv": iv,
                "delta": delta,
                "gamma": gamma,
                "theta": theta,
            }

            rows.append(row)

            if instrument_id is not None:
                choices.append(str(instrument_id))

    if not rows:
        return None, None, []

    option_df = pd.DataFrame(rows)

    ce_oi = option_df.loc[
        option_df["type"] == "CE", "oi"
    ].sum()

    pe_oi = option_df.loc[
        option_df["type"] == "PE", "oi"
    ].sum()

    pcr = pe_oi / ce_oi if ce_oi > 0 else None

    oi_bias = (
        "PUT WRITING"
        if pe_oi > ce_oi
        else "CALL WRITING"
        if ce_oi > pe_oi
        else "NEUTRAL"
    )

    return pcr, oi_bias, option_df, choices


def expiry_is_today(expiry_value):
    if expiry_value is None:
        return False

    try:
        if isinstance(expiry_value, datetime):
            expiry_date = expiry_value.date()

        elif isinstance(expiry_value, date):
            expiry_date = expiry_value

        else:
            text_value = str(expiry_value).strip()

            expiry_date = None

            for fmt in (
                "%Y-%m-%d",
                "%d-%m-%Y",
                "%d/%m/%Y",
                "%Y/%m/%d",
                "%d-%b-%Y",
                "%d %b %Y",
            ):
                try:
                    expiry_date = datetime.strptime(
                        text_value[:11],
                        fmt
                    ).date()
                    break
                except ValueError:
                    continue

            if expiry_date is None:
                return False

        return expiry_date == datetime.now(IST).date()

    except Exception:
        return False


def zero_hero_scan(option_df, spot_price, market_trends, expiry_today):
    if option_df is None or option_df.empty:
        return pd.DataFrame()

    if spot_price is None or spot_price <= 0:
        return pd.DataFrame()

    direction = "BULLISH" if market_trends == "BULLISH" else (
        "BEARISH" if market_trends == "BEARISH" else "WAIT"
    )

    results = []

    for _, row in option_df.iterrows():
        side = row.get("type")
        strike = num(row.get("strike"))
        premium = num(row.get("premium"))
        delta = num(row.get("delta"))
        gamma = num(row.get("gamma"))
        theta = num(row.get("theta"))
        iv = num(row.get("iv"))
        volume = num(row.get("volume"))
        oi = num(row.get("oi"))

        if strike is None:
            continue

        # केवल OTM विकल्प
        if side == "CE" and strike <= spot_price:
            continue

        if side == "PE" and strike >= spot_price:
            continue

        score = 0
        reasons = []

        data_complete = all(
            value is not None
            for value in (
                premium, delta, gamma, theta,
                iv, volume, oi
            )
        )

        if not data_complete:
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

        if correct_direction:
            score += 20
        else:
            reasons.append("Market direction mismatch")

        if 0.08 <= abs(delta) <= 0.35:
            score += 15
        else:
            reasons.append("Delta outside range")

        if gamma > 0:
            score += 15
        else:
            reasons.append("Gamma weak")

        theta_limit = 0.20 if expiry_today else 0.12
        theta_burden = abs(theta) / premium if premium > 0 else 999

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
    "Market data only. कोई वास्तविक BUY/SELL ऑर्डर नहीं लगेगा।"
)

st.subheader("Trading Rules")

c1, c2, c3 = st.columns(3)
c1.metric("Stop Loss", "10 Points")
c2.metric("Target 1", "+20 Points")
c3.metric("Target 2", "+30 Points")

st.divider()

market_name = st.selectbox(
    "Market चुनें",
    list(INDEXES.keys())
)

instrument_id = INDEXES[market_name]

st.write(
    f"Selected Index: {market_name} | Instrument ID: {instrument_id}"
)

st.divider()

st.subheader("Sahi API Connection")

if STATE["api"] is None:
    try:
        api_key = st.secrets["SAHI_API_KEY_ID"]
        api_secret = st.secrets["SAHI_API_SECRET"]

        STATE["api"] = SahiAPI(
            api_key=api_key,
            api_secret=api_secret
        )

        st.success("Sahi API Connected Successfully!")

    except Exception as error:
        st.error("API Connection Failed")
        st.code(str(error))

if STATE["api"] is not None:
    if STATE["feed"] is None:
        try:
            STATE["feed"] = SahiFeed(STATE["api"])
            start_feed()
            st.success("Live Feed Started")
        except Exception as error:
            st.error("Live Feed Error")
            st.code(str(error))

st.divider()

st.subheader("Live Market Data")

st_autorefresh(
    interval=1000,
    key="ms_ai_refresh"
)

if st.button("🔄 Refresh Data"):
    st.rerun()

if STATE["feed_error"]:
    st.warning(STATE["feed_error"])

tick = get_tick(instrument_id)

spot = None

if tick:
    spot = paise(field(
        tick,
        "last_price",
        "ltp",
        "close"
    ))

if spot is not None:
    st.metric(
        f"{market_name} Live Price",
        f"₹{spot:.2f}"
    )
else:
    st.warning(
        "Index का fresh live tick अभी उपलब्ध नहीं है।"
    )

st.divider()

st.subheader("Market Trend – EMA 9 / EMA 20")

market_trends = {}

for frame in FRAMES:
    market_trends[frame] = "WAIT"

    try:
        cached = STATE["candles"].get(
            (instrument_id, frame)
        )

        cached_at = STATE["candles_at"].get(
            (instrument_id, frame),
            0
        )

        if cached is None or time.time() - cached_at > 60:
            candles = STATE["api"].get_historical_data(
                instrument_id=instrument_id,
                interval=frame,
                days=12
            )

            candles = unwrap_response(candles)

            if isinstance(candles, dict):
                candles = field(
                    candles,
                    "candles",
                    "data",
                    default=[]
                )

            if isinstance(candles, list) and candles:
                data = pd.DataFrame(candles)

                if "timestamp" in data.columns:
                    data["timestamp"] = pd.to_datetime(
                        data["timestamp"],
                        unit="ms",
                        utc=True,
                        errors="coerce"
                    ).dt.tz_convert(IST)

                for col in ("open", "high", "low", "close"):
                    if col in data.columns:
                        data[col] = data[col].apply(paise)

                data = add_indicators(data)

                STATE["candles"][
                    (instrument_id, frame)
                ] = data

                STATE["candles_at"][
                    (instrument_id, frame)
                ] = time.time()

                cached = data

        market_trends[frame] = trend(cached)

    except Exception as error:
        st.warning(f"{frame} data: {error}")

cols = st.columns(4)

for i, frame in enumerate(FRAMES):
    cols[i].metric(
        frame,
        market_trends[frame]
    )

st.divider()

st.subheader("Option Chain")

if (
    STATE["chain"] is None
    or time.time() - STATE["chain_at"] > 60
):
    try:
        response = STATE["api"].get_option_chain(
            instrument_id=instrument_id
        )

        STATE["chain"] = unwrap_response(response)
        STATE["chain_at"] = time.time()
        STATE["chain_error"] = None

    except Exception as error:
        STATE["chain_error"] = str(error)

if STATE["chain_error"]:
    st.error("Option Chain Error")
    st.code(STATE["chain_error"])

chain = STATE["chain"]

if chain:
    st.success("Option Chain Data Received")

    with st.expander("Option Chain Diagnostic"):
        st.write("Response keys:")
        if isinstance(chain, dict):
            st.write(list(chain.keys()))

        strikes = field(chain, "strikes", default=[])

        if isinstance(strikes, list) and strikes:
            st.write("Sample Option Chain:")
            st.json(strikes[0])

pcr = None
oi_bias = None
option_df = None
choices = []

if chain and spot is not None:
    try:
        pcr, oi_bias, option_df, choices = build_chain_table(
            chain,
            spot
        )

        if option_df is not None:
            st.metric(
                "PCR",
                f"{pcr:.2f}" if pcr is not None else "N/A"
            )

            st.metric("OI Bias", oi_bias)

            st.dataframe(
                option_df,
                use_container_width=True,
                hide_index=True
            )

    except Exception as error:
        st.error("Option Chain Processing Error")
        st.code(str(error))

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
    st.warning("Expiry Mode Active")
else:
    st.info("Normal Mode Active")

if market_trends["30m"] == "BULLISH" and market_trends["15m"] == "BULLISH":
    scanner_direction = "BULLISH"
elif market_trends["30m"] == "BEARISH" and market_trends["15m"] == "BEARISH":
    scanner_direction = "BEARISH"
else:
    scanner_direction = "WAIT"

st.write(
    f"Market Direction: **{scanner_direction}**"
)

chain_fresh = (
    STATE["chain"] is not None
    and STATE["chain_error"] is None
    and time.time() - STATE["chain_at"] <= 90
)

index_fresh = get_tick(instrument_id) is not None

if (
    market_open()
    and index_fresh
    and chain_fresh
    and spot is not None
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
                return "background-color: #087f23; color: white; font-weight: bold"

            if value == "YELLOW":
                return "background-color: #f9a825; color: black; font-weight: bold"

            return "background-color: #c62828; color: white; font-weight: bold"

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
                f"🟢 GREEN Candidate: {best['Strike']} {best['Option']} "
                f"| Score: {best['Score']}"
            )
        elif best["Signal"] == "YELLOW":
            st.warning(
                f"🟡 WAIT: {best['Strike']} {best['Option']} "
                f"| Score: {best['Score']}"
            )
        else:
            st.error("🔴 कोई मजबूत Zero Hero setup नहीं मिला।")

    else:
        st.warning("अभी कोई योग्य OTM विकल्प नहीं मिला।")

else:
    st.warning(
        "Scanner के लिए fresh live index tick, fresh Option Chain, "
        "और स्पष्ट market direction जरूरी है। अभी GREEN signal नहीं दिखाया जाएगा।"
    )

st.divider()

st.subheader("Trading Signal")

if not market_open():
    st.warning("Market बंद है। अभी कोई नया signal नहीं।")

elif not index_fresh:
    st.warning("Fresh index data नहीं है। कोई signal नहीं।")

elif (
    all(market_trends[f] == "BULLISH" for f in MAIN_FRAMES)
    and market_trends[ENTRY_FRAME] == "BULLISH"
):
    st.success("BUY CE Signal")

elif (
    all(market_trends[f] == "BEARISH" for f in MAIN_FRAMES)
    and market_trends[ENTRY_FRAME] == "BEARISH"
):
    st.error("BUY PE Signal")

else:
    st.info("NO TRADE – Setup पूरा नहीं है।")

st.caption(
    "MS AI केवल संकेत और जानकारी दिखाता है। "
    "ऑर्डर लगाने से पहले Sahi में contract, "
    "premium और जोखिम स्वयं जाँचें।"
                )
