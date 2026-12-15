
import threading
import time
from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from sahiapi import SahiAPI, SahiFeed
from streamlit_autorefresh import st_autorefresh

IST = ZoneInfo("Asia/Kolkata")
SL, T1, T2 = 10, 20, 30
INDEXES = {"NIFTY 50": 10854, "SENSEX": 736320}
FRAMES = [("1 घंटा", "1h"), ("30 मिनट", "30m"), ("15 मिनट", "15m"), ("5 मिनट", "5m")]
FRAME_SECONDS = {"5m": 300, "15m": 900, "30m": 1800, "1h": 3600}

st.set_page_config(page_title="MS AI", page_icon="📈", layout="wide")
st.title("🚀 MS AI – Live Multi-Factor Dashboard")
st.caption("NIFTY 50 और SENSEX | CE/PE Paper Signals | कोई वास्तविक ऑर्डर नहीं")


def num(value):
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def rupees(value):
    value = num(value)
    return value / 100 if value is not None else None


@st.cache_resource(show_spinner=False)
def connect_api():
    key = st.secrets.get("SAHI_API_KEY_ID", "")
    secret = st.secrets.get("SAHI_API_SECRET", "")
    if not key or not secret:
        raise RuntimeError("Streamlit Secrets में SAHI_API_KEY_ID और SAHI_API_SECRET जाँचें।")
    return SahiAPI.from_credentials(key_id=key, secret=secret)


def market_open():
    now = datetime.now(IST)
    return now.weekday() < 5 and dt_time(9, 15) <= now.time() <= dt_time(15, 30)


def tick_is_fresh(tick, max_age=15):
    if not isinstance(tick, dict):
        return False
    stamp = num(tick.get("last_trade_time"))
    if stamp is None:
        return False
    try:
        tick_dt = datetime.fromtimestamp(stamp / 1000, IST)
        age = (datetime.now(IST) - tick_dt).total_seconds()
        return -2 <= age <= max_age
    except (ValueError, OSError, OverflowError):
        return False


def fetch_candles(api, instrument_id, interval):
    end_ms = int(datetime.now(IST).timestamp() * 1000)
    start_ms = end_ms - 12 * 24 * 60 * 60 * 1000
    result = api.get_candles(
        int(instrument_id), interval, start_ms, end_ms,
        include_partial=True
    )
    rows = result.get("candles", []) if isinstance(result, dict) else []
    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows)
    if df.shape[1] < 6:
        return pd.DataFrame()

    df = df.iloc[:, :6].copy()
    df.columns = ["ts", "open", "high", "low", "close", "volume"]

    for col in ["ts", "open", "high", "low", "close", "volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(
        subset=["ts", "open", "high", "low", "close"]
    ).sort_values("ts")

    for col in ["open", "high", "low", "close"]:
        df[col] = df[col] / 100.0

    df["time"] = pd.to_datetime(
        df["ts"], unit="ms", utc=True
    ).dt.tz_convert("Asia/Kolkata")

    df["ema9"] = df["close"].ewm(
        span=9, adjust=False
    ).mean()

    df["ema20"] = df["close"].ewm(
        span=20, adjust=False
    ).mean()

    return df.reset_index(drop=True)


def update_with_tick(df, tick, interval):
    if df.empty or not tick or not tick_is_fresh(tick):
        return df

    price = rupees(tick.get("last_trade_price"))
    stamp = num(tick.get("last_trade_time"))

    if price is None or stamp is None:
        return df

    tick_time = pd.to_datetime(
        stamp, unit="ms", utc=True
    ).tz_convert("Asia/Kolkata")

    seconds = FRAME_SECONDS[interval]
    bucket = (int(tick_time.timestamp()) // seconds) * seconds

    bucket_time = pd.Timestamp(
        bucket, unit="s", tz="UTC"
    ).tz_convert("Asia/Kolkata")

    out = df.copy()
    last_time = out.iloc[-1]["time"]

    if last_time == bucket_time:
        idx = out.index[-1]
        out.at[idx, "high"] = max(
            float(out.at[idx, "high"]), price
        )
        out.at[idx, "low"] = min(
            float(out.at[idx, "low"]), price
        )
        out.at[idx, "close"] = price

    elif bucket_time > last_time:
        new_row = pd.DataFrame([{
            "ts": bucket * 1000,
            "open": price,
            "high": price,
            "low": price,
            "close": price,
            "volume": 0,
            "time": bucket_time
        }])
        out = pd.concat([out, new_row], ignore_index=True)

    out["ema9"] = out["close"].ewm(
        span=9, adjust=False
    ).mean()

    out["ema20"] = out["close"].ewm(
        span=20, adjust=False
    ).mean()

    return out


def get_trend(df):
    if df.empty or len(df) < 21:
        return "DATA कम"

    last = df.iloc[-1]

    if last.ema9 > last.ema20 and last.close > last.ema9:
        return "BULLISH"

    if last.ema9 < last.ema20 and last.close < last.ema9:
        return "BEARISH"

    return "SIDEWAYS"


def show_chart(df, title):
    if df.empty:
        st.warning(title + ": डेटा उपलब्ध नहीं")
        return

    fig = go.Figure()

    fig.add_trace(go.Candlestick(
        x=df.time,
        open=df.open,
        high=df.high,
        low=df.low,
        close=df.close,
        name="Price"
    ))

    fig.add_trace(go.Scatter(
        x=df.time, y=df.ema9, name="EMA 9"
    ))

    fig.add_trace(go.Scatter(
        x=df.time, y=df.ema20, name="EMA 20"
    ))

    fig.update_layout(
        title=title,
        height=330,
        xaxis_rangeslider_visible=False,
        margin=dict(l=10, r=10, t=40, b=10)
    )

    st.plotly_chart(fig, use_container_width=True)


def option_metrics(chain, spot):
    strikes = chain.get("strikes", []) if isinstance(chain, dict) else []

    rows = [
        r for r in strikes
        if isinstance(r, dict)
        and num(r.get("strike")) is not None
    ]

    if not rows:
        return None, pd.DataFrame()

    call_oi = put_oi = 0.0
    call_change = put_change = 0.0
    display = []

    for row in rows:
        ce = row.get("ce") or {}
        pe = row.get("pe") or {}

        coi = num(ce.get("open_interest")) or 0
        poi = num(pe.get("open_interest")) or 0

        cprev = num(ce.get("prev_open_interest")) or 0
        pprev = num(pe.get("prev_open_interest")) or 0

        call_oi += coi
        put_oi += poi
        call_change += coi - cprev
        put_change += poi - pprev

        strike = (num(row.get("strike")) or 0) / 100

        if abs(strike - spot) <= max(500, spot * 0.01):
            cg = ce.get("greeks") or {}
            pg = pe.get("greeks") or {}

            display.append({
                "Strike": strike,
                "CE Premium": rupees(ce.get("last_trade_price")),
                "CE OI": coi,
                "CE OI Change": coi - cprev,
                "CE Volume": ce.get("volume_today"),
                "CE IV": num(ce.get("implied_volatility")),
                "CE Delta": num(cg.get("delta")),
                "CE Gamma": num(cg.get("gamma")),
                "CE Theta": num(cg.get("theta")),
                "CE Vega": num(cg.get("vega")),
                "PE Premium": rupees(pe.get("last_trade_price")),
                "PE OI": poi,
                "PE OI Change": poi - pprev,
                "PE Volume": pe.get("volume_today"),
                "PE IV": num(pe.get("implied_volatility")),
                "PE Delta": num(pg.get("delta")),
                "PE Gamma": num(pg.get("gamma")),
                "PE Theta": num(pg.get("theta")),
                "PE Vega": num(pg.get("vega"))
            })

    pcr = put_oi / call_oi if call_oi > 0 else None

    oi_bias = (
        "BULLISH" if put_change > call_change
        else "BEARISH" if call_change > put_change
        else "NEUTRAL"
    )

    return {
        "PCR": pcr,
        "Call OI": call_oi,
        "Put OI": put_oi,
        "Call OI Change": call_change,
        "Put OI Change": put_change,
        "OI Bias": oi_bias
    }, pd.DataFrame(display)


def nearest_option_ids(chain, spot, max_strikes=20):
    rows = [
        r for r in chain.get("strikes", [])
        if isinstance(r, dict)
        and num(r.get("strike")) is not None
    ]

    rows.sort(
        key=lambda r: abs(
            (num(r.get("strike")) or 0) / 100 - spot
        )
    )

    ids = []

    for row in rows[:max_strikes]:
        for side in ("ce", "pe"):
            option_id = num(
                (row.get(side) or {}).get("instrument_id")
            )
            if option_id is not None:
                ids.append(int(option_id))

    return sorted(set(ids))


def option_leg_for_signal(chain, spot, side, allowed_ids):
    candidates = []

    for row in chain.get("strikes", []):
        leg = row.get("ce" if side == "CE" else "pe") or {}

        option_id = num(leg.get("instrument_id"))

        if option_id is None or int(option_id) not in allowed_ids:
            continue

        strike = num(row.get("strike"))
        premium = rupees(leg.get("last_trade_price"))

        greeks = leg.get("greeks") or {}

        delta = num(greeks.get("delta"))
        gamma = num(greeks.get("gamma"))
        theta = num(greeks.get("theta"))
        vega = num(greeks.get("vega"))

        iv = num(leg.get("implied_volatility"))
        volume = num(leg.get("volume_today")) or 0
        oi = num(leg.get("open_interest"))

        values = (
            strike, premium, delta, gamma,
            theta, vega, iv, oi
        )

        if any(v is None for v in values):
            continue

        delta_ok = (
            0.35 <= delta <= 0.70
            if side == "CE"
            else -0.70 <= delta <= -0.35
        )

        if (
            premium > 10
            and volume > 0
            and gamma > 0
            and theta < 0
            and vega > 0
            and delta_ok
        ):
            candidates.append((
                abs(strike / 100 - spot),
                row,
                leg
            ))

    if not candidates:
        return None

    candidates.sort(key=lambda x: x[0])
    return candidates[0][1], candidates[0][2]


def start_feed(api, instrument_ids):
    feed = SahiFeed(api)
    state = {"error": None}
    lock = threading.Lock()

    def on_data(data, meta):
        if meta.get("type") == "error":
            with lock:
                state["error"] = str(data)

    feed.subscribe_ltp(
        instrument_ids,
        on_data_received=on_data
    )

    def run():
        try:
            feed.consume()
        except Exception as exc:
            with lock:
                state["error"] = str(exc)

    thread = threading.Thread(
        target=run,
        daemon=True,
        name="msai-sahi-feed"
    )
    thread.start()

    return feed, state, lock


with st.sidebar:
    market = st.selectbox(
        "Market चुनें",
        list(INDEXES.keys())
    )

    st.markdown("**Paper Risk Rules**")
    st.write(f"Stop Loss: {SL} points")
    st.write(f"Target 1: +{T1} points")
    st.write(f"Target 2: +{T2} points")
    st.caption("कोई वास्तविक ऑर्डर नहीं लगेगा।")

    st.toggle(
        "Live auto refresh (1 sec)",
        value=True,
        key="auto_refresh"
    )


if st.session_state.get("auto_refresh", True):
    st_autorefresh(interval=1000, key="msai_refresh")


try:
    api = connect_api()
except Exception as exc:
    st.error(f"Sahi API connection error: {exc}")
    st.stop()


iid = INDEXES[market]

try:
    quote_data = api.get_quotes(iid).get("data", {}).get(str(iid), {})
    rest_spot = rupees(quote_data.get("last_trade_price"))
except Exception as exc:
    st.error(f"Index quote error: {exc}")
    st.stop()


if rest_spot is None:
    st.error("Index का शुरुआती भाव नहीं मिला।")
    st.stop()


if (
    st.session_state.get("expiry_market") != market
    or "expiries" not in st.session_state
):
    try:
        st.session_state["expiries"] = (
            api.get_option_expiries(iid).get("expiries", [])
        )
        st.session_state["expiry_market"] = market
        st.session_state.pop("selected_expiry", None)
    except Exception as exc:
        st.error(f"Expiry error: {exc}")
        st.stop()


expiries = st.session_state.get("expiries", [])

if not expiries:
    st.warning("इस index की expiry उपलब्ध नहीं है।")
    st.stop()


expiry = st.selectbox(
    "Option Expiry",
    expiries,
    key="selected_expiry"
)

chain_key = f"{market}_{expiry}"

if st.session_state.get("chain_key") != chain_key:
    st.session_state.pop("msai_chain", None)
    st.session_state["chain_key"] = chain_key
    st.session_state["chain_loaded_at"] = 0


if (
    "msai_chain" not in st.session_state
    or time.time() - st.session_state.get("chain_loaded_at", 0) >= 30
):
    try:
        st.session_state["msai_chain"] = api.get_option_chain(iid, expiry)
        st.session_state["chain_loaded_at"] = time.time()
    except Exception as exc:
        st.error(f"Option Chain error: {exc}")
        st.stop()


chain = st.session_state.get("msai_chain")

if not chain:
    st.warning("Option Chain उपलब्ध नहीं है।")
    st.stop()


option_ids = nearest_option_ids(
    chain, rest_spot, max_strikes=20
)

all_subscriptions = sorted(set([iid] + option_ids))
feed_key = (market, expiry, tuple(all_subscriptions))


if st.session_state.get("feed_key") != feed_key:
    old_feed = st.session_state.get("feed_obj")

    if old_feed is not None:
        try:
            old_feed.stop()
        except Exception:
            pass

    try:
        feed_obj, feed_state, feed_lock = start_feed(
            api, all_subscriptions
        )

        st.session_state["feed_obj"] = feed_obj
        st.session_state["feed_state"] = feed_state
        st.session_state["feed_lock"] = feed_lock
        st.session_state["feed_key"] = feed_key

    except Exception as exc:
        st.error(f"Live feed start error: {exc}")
        st.stop()


feed = st.session_state["feed_obj"]
feed_state = st.session_state["feed_state"]
feed_lock = st.session_state["feed_lock"]

with feed_lock:
    feed_error = feed_state["error"]

if feed_error:
    st.error("Live Feed Error: " + feed_error)


try:
    index_tick = feed.last_ltp(iid)
except Exception as exc:
    index_tick = None
    st.error(f"Index live tick error: {exc}")


spot = (
    rupees(index_tick.get("last_trade_price"))
    if index_tick
    else rest_spot
)

index_fresh = tick_is_fresh(index_tick)

st.subheader(
    f"{market} | {'LIVE' if index_fresh else 'STALE / REST'} "
    f"Price ₹{spot:,.2f} | ID {iid}"
)

if index_fresh:
    st.caption(
        "लाइव टिक प्राप्त हुआ। चार्ट और सिग्नल इसी इंडेक्स टिक के आधार पर अपडेट होते हैं।"
    )
else:
    st.warning(
        "अभी ताज़ा लाइव Index tick नहीं मिला। कीमत REST से दिखाई जा रही है; BUY signal नहीं दिया जाएगा।"
    )


st.divider()
st.subheader("1. Multi-Timeframe Trend")

frame_data = {}
trends = {}
cols = st.columns(4)

for index, (label, interval) in enumerate(FRAMES):
    cache_key = f"candles_{market}_{interval}"

    if (
        cache_key not in st.session_state
        or time.time() - st.session_state.get(cache_key + "_time", 0) >= 60
    ):
        try:
            st.session_state[cache_key] = fetch_candles(
                api, iid, interval
            )
            st.session_state[cache_key + "_time"] = time.time()
        except Exception as exc:
            st.session_state[cache_key + "_error"] = str(exc)

    base_df = st.session_state.get(
        cache_key, pd.DataFrame()
    )

    live_df = (
        update_with_tick(base_df, index_tick, interval)
        if index_fresh
        else base_df
    )

    frame_data[interval] = live_df
    trends[interval] = get_trend(live_df)

    with cols[index]:
        st.metric(label, trends[interval])


with st.expander("चारों Live Charts", expanded=True):
    for label, interval in FRAMES:
        show_chart(
            frame_data[interval],
            f"{market} – {label}"
        )


st.divider()
st.subheader("2. Option Chain, PCR और Greeks")

stats, option_table = option_metrics(chain, spot)

if stats:
    a, b, c = st.columns(3)

    a.metric(
        "PCR (OI)",
        f"{stats['PCR']:.2f}"
        if stats["PCR"] is not None
        else "N/A"
    )

    b.metric("OI Bias", stats["OI Bias"])

    c.metric(
        "Put OI / Call OI",
        f"{stats['Put OI']:,.0f} / {stats['Call OI']:,.0f}"
    )

    st.write(
        f"Call OI Change: {stats['Call OI Change']:,.0f} "
        f"| Put OI Change: {stats['Put OI Change']:,.0f}"
    )

    st.dataframe(
        option_table,
        use_container_width=True,
        hide_index=True
    )

    st.caption(
        "OI Change = Current OI minus Previous-day OI; "
        "यह intraday OI Change नहीं है। PCR पूरे returned Option Chain से निकाला गया है।"
    )

st.caption("Option Chain / Greeks लगभग हर 30 सेकंड में refresh होते हैं।")


st.divider()
st.subheader("3. MS AI – Filtered Paper Signal")


if not market_open():
    st.info("Market बंद है। अगले Trading Session में जाँचें।")

elif not index_fresh:
    st.error("NO TRADE — ताज़ा live Index tick उपलब्ध नहीं है।")

elif not stats:
    st.error("NO TRADE — Option Chain metrics उपलब्ध नहीं हैं।")

else:
    direction = None

    if all(
        trends.get(x) == "BULLISH"
        for x in ("1h", "30m", "15m", "5m")
    ):
        direction = "CE"

    elif all(
        trends.get(x) == "BEARISH"
        for x in ("1h", "30m", "15m", "5m")
    ):
        direction = "PE"


    if direction is None:
        st.error(
            "NO TRADE — चारों timeframe एक दिशा में सहमत नहीं हैं।"
        )

    else:
        pcr = stats.get("PCR")

        pcr_ok = (
            pcr is not None
            and (
                pcr >= 1.0
                if direction == "CE"
                else pcr <= 1.0
            )
        )

        expected_bias = (
            "BULLISH" if direction == "CE" else "BEARISH"
        )

        chosen = option_leg_for_signal(
            chain, spot, direction, set(option_ids)
        )

        if (
            not pcr_ok
            or stats.get("OI Bias") != expected_bias
            or chosen is None
        ):
            st.error(
                "NO TRADE — PCR/OI या Option Greeks/Premium filters सहमत नहीं हैं।"
            )

        else:
            row, leg = chosen
            option_id = int(num(leg.get("instrument_id")))

            try:
                option_tick = feed.last_ltp(option_id)
            except Exception:
                option_tick = None

            live_premium = (
                rupees(option_tick.get("last_trade_price"))
                if option_tick
                else None
            )

            if (
                live_premium is None
                or not tick_is_fresh(option_tick)
            ):
                st.error(
                    "NO TRADE — चुने गए CE/PE का ताज़ा live premium tick उपलब्ध नहीं है।"
                )

            else:
                option_cache_key = f"option_candles_{option_id}"

                if (
                    option_cache_key not in st.session_state
                    or time.time() - st.session_state.get(
                        option_cache_key + "_time", 0
                    ) >= 60
                ):
                    try:
                        st.session_state[option_cache_key] = fetch_candles(
                            api, option_id, "5m"
                        )
                        st.session_state[option_cache_key + "_time"] = time.time()
                    except Exception as exc:
                        st.session_state[option_cache_key + "_error"] = str(exc)

                option_df = st.session_state.get(
                    option_cache_key, pd.DataFrame()
                )

                option_df = (
                    update_with_tick(option_df, option_tick, "5m")
                    if tick_is_fresh(option_tick)
                    else option_df
                )

                expected_trend = (
                    "BULLISH" if direction == "CE" else "BEARISH"
                )

                if get_trend(option_df) != expected_trend:
                    st.error(
                        "NO TRADE — चुने 
