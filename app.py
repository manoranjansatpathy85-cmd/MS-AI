
import streamlit as st
import pandas as pd
import plotly.graph_objects as go
import threading
import time
from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo
from sahiapi import SahiAPI, SahiFeed
from streamlit_autorefresh import st_autorefresh

IST = ZoneInfo("Asia/Kolkata")
SL, T1, T2 = 10.0, 20.0, 30.0
INDEXES = {"NIFTY 50": 10854, "SENSEX": 736320}
FRAMES = [("1 घंटा", "1h"), ("30 मिनट", "30m"), ("15 मिनट", "15m"), ("5 मिनट", "5m")]


@st.cache_resource
def shared_state():
    return {
        "lock": threading.Lock(),
        "ticks": {},
        "feed": None,
        "thread": None,
        "ids": set(),
        "error": None
    }


st.set_page_config(page_title="MS AI", page_icon="📈", layout="wide")
STATE = shared_state()

st.title("🚀 MS AI – Live Trading Signal")
st.caption("NIFTY 50 / SENSEX | CE / PE | केवल market data और paper signals — कोई वास्तविक order नहीं।")


def money(value):
    try:
        return float(value) / 100.0
    except (TypeError, ValueError):
        return None


def number(value, default=0.0):
    try:
        return float(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def get_api():
    key = st.secrets.get("SAHI_API_KEY_ID", "")
    secret = st.secrets.get("SAHI_API_SECRET", "")
    if not key or not secret:
        raise RuntimeError(
            "Streamlit Secrets में SAHI_API_KEY_ID और SAHI_API_SECRET डालें।"
        )
    return SahiAPI.from_credentials(key_id=key, secret=secret)


def on_tick(data, meta):
    if meta.get("type") != "ltp_tick":
        if meta.get("type") == "error":
            STATE["error"] = str(data)
        return

    iid = data.get("instrument_id")
    price = money(data.get("last_trade_price"))

    if iid is None or price is None or price <= 0:
        return

    with STATE["lock"]:
        STATE["ticks"][int(iid)] = {
            "price": price,
            "received": time.time(),
            "trade_time": data.get("last_trade_time")
        }


def ensure_feed(api, ids):
    wanted = {int(x) for x in ids if x is not None}

    if not wanted:
        return

    current = STATE["feed"]

    if current is not None:
        new_ids = wanted - STATE["ids"]

        if new_ids:
            current.subscribe_ltp(
                sorted(new_ids),
                on_data_received=on_tick
            )
            STATE["ids"].update(new_ids)

        return

    STATE["error"] = None

    feed = SahiFeed(api)
    feed.subscribe_ltp(
        sorted(wanted),
        on_data_received=on_tick
    )

    thread = threading.Thread(
        target=feed.consume,
        daemon=True
    )

    STATE.update({
        "feed": feed,
        "thread": thread,
        "ids": set(wanted)
    })

    thread.start()


def latest_tick(iid):
    with STATE["lock"]:
        item = STATE["ticks"].get(int(iid))
        return dict(item) if item else None


def get_candles(api, iid, size):
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - 12 * 24 * 60 * 60 * 1000

    result = api.get_candles(
        int(iid),
        size,
        start_ms,
        end_ms,
        include_partial=True
    )

    rows = result.get("candles", [])

    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(
        rows,
        columns=["ts", "open", "high", "low", "close", "volume"]
    )

    for col in ["open", "high", "low", "close"]:
        df[col] = df[col].astype(float) / 100.0

    df["volume"] = pd.to_numeric(
        df["volume"],
        errors="coerce"
    ).fillna(0)

    df["time"] = (
        pd.to_datetime(df["ts"], unit="ms", utc=True)
        .dt.tz_convert(IST)
    )

    df = (
        df.sort_values("time")
        .drop_duplicates("time")
        .reset_index(drop=True)
    )

    df["ema9"] = df["close"].ewm(
        span=9,
        adjust=False
    ).mean()

    df["ema20"] = df["close"].ewm(
        span=20,
        adjust=False
    ).mean()

    return df


def apply_live_tick(df, tick, size):
    if df.empty or not tick:
        return df

    if time.time() - tick["received"] > 15:
        return df

    out = df.copy()
    price = tick["price"]

    out.loc[out.index[-1], "close"] = price

    out.loc[out.index[-1], "high"] = max(
        number(out.iloc[-1]["high"]),
        price
    )

    out.loc[out.index[-1], "low"] = min(
        number(out.iloc[-1]["low"]),
        price
    )

    out["ema9"] = out["close"].ewm(
        span=9,
        adjust=False
    ).mean()

    out["ema20"] = out["close"].ewm(
        span=20,
        adjust=False
    ).mean()

    return out


def get_trend(df):
    if len(df) < 21:
        return "DATA कम"

    last = df.iloc[-1]

    if (
        last["ema9"] > last["ema20"]
        and last["close"] > last["ema9"]
    ):
        return "BULLISH"

    if (
        last["ema9"] < last["ema20"]
        and last["close"] < last["ema9"]
    ):
        return "BEARISH"

    return "SIDEWAYS"


def draw_chart(df, title):
    fig = go.Figure()

    if not df.empty:
        fig.add_trace(
            go.Candlestick(
                x=df["time"],
                open=df["open"],
                high=df["high"],
                low=df["low"],
                close=df["close"],
                name="Price"
            )
        )

        fig.add_trace(
            go.Scatter(
                x=df["time"],
                y=df["ema9"],
                name="EMA 9"
            )
        )

        fig.add_trace(
            go.Scatter(
                x=df["time"],
                y=df["ema20"],
                name="EMA 20"
            )
        )

    fig.update_layout(
        title=title,
        height=340,
        xaxis_rangeslider_visible=False,
        margin=dict(l=10, r=10, t=40, b=10)
    )

    return fig


def chain_payload(raw):
    if (
        isinstance(raw, dict)
        and isinstance(raw.get("data"), dict)
    ):
        return raw["data"]

    return raw if isinstance(raw, dict) else {}


def leg_value(leg, *keys):
    for key in keys:
        if (
            isinstance(leg, dict)
            and leg.get(key) is not None
        ):
            return leg.get(key)

    return None


def greek_value(leg, name):
    greeks = (
        leg.get("greeks")
        if isinstance(leg, dict)
        else None
    )

    if isinstance(greeks, dict):
        for key in (name, name.lower(), name.upper()):
            if greeks.get(key) is not None:
                return number(greeks[key])

    return None


def analyze_chain(chain, spot):
    strikes = (
        chain.get("strikes", [])
        if isinstance(chain, dict)
        else []
    )

    ce_oi = 0.0
    pe_oi = 0.0
    ce_prev = 0.0
    pe_prev = 0.0

    rows = []
    candidates = {"CE": [], "PE": []}

    for row in strikes:
        strike_raw = number(row.get("strike"))

        if strike_raw > 100000:
            strike = strike_raw / 100.0
        else:
            strike = strike_raw

        for side in ("CE", "PE"):
            leg = row.get(side.lower())

            if not isinstance(leg, dict):
                continue

            oi = number(
                leg_value(leg, "open_interest", "oi")
            )

            prev = number(
                leg_value(
                    leg,
                    "previous_open_interest",
                    "prev_open_interest",
                    "oi_previous"
                )
            )

            vol = number(
                leg_value(leg, "volume", "volume_today")
            )

            premium = money(
                leg_value(
                    leg,
                    "last_trade_price",
                    "ltp",
                    "premium"
                )
            )

            delta = greek_value(leg, "delta")
            gamma = greek_value(leg, "gamma")
            theta = greek_value(leg, "theta")
            vega = greek_value(leg, "vega")

            iv = number(
                leg_value(
                    leg,
                    "implied_volatility",
                    "iv"
                ),
                None
            )

            iid = leg_value(
                leg,
                "instrument_id",
                "id"
            )

            if side == "CE":
                ce_oi += oi
                ce_prev += prev
            else:
                pe_oi += oi
                pe_prev += prev

            rows.append({
                "Strike": strike,
                "Type": side,
                "Premium": premium,
                "OI": oi,
                "OI Change": oi - prev if prev else None,
                "Volume": vol,
                "IV": iv,
                "Delta": delta,
                "Gamma": gamma,
                "Theta": theta,
                "Vega": vega
            })

            delta_ok = (
                delta is not None
                and (
                    (0.35 <= delta <= 0.70)
                    if side == "CE"
                    else (-0.70 <= delta <= -0.35)
                )
            )

            greek_ok = (
                delta_ok
                and gamma is not None
                and gamma > 0
                and theta is not None
                and theta < 0
                and vega is not None
                and vega > 0
            )

            if (
                iid is not None
                and premium is not None
                and premium > 10
                and vol > 0
                and oi > 0
                and greek_ok
            ):
                candidates[side].append({
                    "id": int(iid),
                    "strike": strike,
                    "premium": premium,
                    "delta": delta,
                    "gamma": gamma,
                    "theta": theta,
                    "vega": vega,
                    "volume": vol,
                    "oi": oi
                })

    pcr = pe_oi / ce_oi if ce_oi > 0 else None

    ce_change = ce_oi - ce_prev
    pe_change = pe_oi - pe_prev

    oi_bias = (
        "BULLISH"
        if pe_change > ce_change
        else "BEARISH"
        if ce_change > pe_change
        else "NEUTRAL"
    )

    for side in candidates:
        candidates[side].sort(
            key=lambda x: abs(
                (x["strike"] or spot) - spot
            )
        )

    return (
        pcr,
        oi_bias,
        pd.DataFrame(rows),
        candidates
    )


def market_open():
    now = datetime.now(IST)

    return (
        now.weekday() < 5
        and dt_time(9, 15) <= now.time() <= dt_time(15, 30)
    )


if "api" not in st.session_state:
    st.session_state.api = None

if "chain" not in st.session_state:
    st.session_state.chain = None

if "chain_time" not in st.session_state:
    st.session_state.chain_time = 0

if "selected_option" not in st.session_state:
    st.session_state.selected_option = None

if "frames_cache" not in st.session_state:
    st.session_state.frames_cache = {}

if "frames_time" not in st.session_state:
    st.session_state.frames_time = 0.0


market = st.selectbox(
    "Market चुनें",
    list(INDEXES.keys())
)

index_id = INDEXES[market]

connect_col, refresh_col = st.columns([1, 1])

with connect_col:
    if st.button(
        "Sahi API Connect करें",
        type="primary"
    ):
        try:
            st.session_state.api = get_api()
            st.success("Sahi API Connected Successfully!")

        except Exception as exc:
            st.error(f"Connection error: {exc}")


with refresh_col:
    if st.button("Option Chain Refresh"):
        st.session_state.chain_time = 0


api = st.session_state.api

if api is None:
    st.info("पहले Sahi API Connect करें।")
    st.stop()


try:
    ensure_feed(api, [index_id])

except Exception as exc:
    st.error(f"Live feed शुरू नहीं हुआ: {exc}")
    st.stop()


st_autorefresh(
    interval=1000,
    key="msai_refresh"
)

tick = latest_tick(index_id)

fresh = (
    tick is not None
    and time.time() - tick["received"] <= 15
)

if fresh:
    st.metric(
        f"{market} Live Price",
        f"₹{tick['price']:,.2f}"
    )

else:
    st.warning(
        "Index का नया live tick अभी नहीं मिला। Signal बंद रहेगा।"
    )

    try:
        q = api.get_ltp(index_id)["data"].get(str(index_id))

        if q:
            st.metric(
                f"{market} Last Price (REST)",
                f"₹{money(q.get('last_trade_price')):,.2f}"
            )

    except Exception:
        pass


if STATE["error"]:
    st.warning(f"Feed संदेश: {STATE['error']}")


if (
    time.time() - st.session_state.frames_time > 30
    or st.session_state.frames_cache.get("market") != market
):
    refreshed = {}

    for label, size in FRAMES:
        try:
            refreshed[size] = get_candles(
                api,
                index_id,
                size
            )

        except Exception as exc:
            refreshed[size] = pd.DataFrame()
            st.warning(f"{label} candle error: {exc}")

    st.session_state.frames_cache = {
        "market": market,
        "data": refreshed
    }

    st.session_state.frames_time = time.time()


frames = {}
trends = {}

for label, size in FRAMES:
    df = (
        st.session_state.frames_cache
        .get("data", {})
        .get(size, pd.DataFrame())
    )

    df = apply_live_tick(df, tick, size)

    frames[size] = df
    trends[size] = get_trend(df)


st.subheader("Live Market Charts")

for label, size in FRAMES:
    st.markdown(
        f"**{label} — {trends.get(size, 'N/A')}**"
    )

    st.plotly_chart(
        draw_chart(
            frames.get(size, pd.DataFrame()),
            f"{market} {label}"
        ),
        use_container_width=True,
        key=f"chart_{size}"
    )


try:
    if (
        time.time() - st.session_state.chain_time > 30
        or st.session_state.chain is None
    ):
        st.session_state.chain = chain_payload(
            api.get_option_chain(index_id)
        )

        st.session_state.chain_time = time.time()

except Exception as exc:
    st.error(f"Option Chain error: {exc}")


chain = st.session_state.chain

if not chain or not chain.get("strikes"):
    st.warning("Option Chain उपलब्ध नहीं है।")
    st.stop()


spot = (
    tick["price"]
    if fresh
    else number(chain.get("last_price")) / 100.0
)

pcr, oi_bias, option_table, candidates = analyze_chain(
    chain,
    spot
)


c1, c2, c3 = st.columns(3)

c1.metric(
    "PCR",
    f"{pcr:.2f}" if pcr is not None else "N/A"
)

c2.metric("OI Bias", oi_bias)

c3.metric(
    "Expiry",
    str(chain.get("expiry", "N/A"))
)


st.subheader("Option Greeks / OI")

if not option_table.empty:
    st.dataframe(
        option_table,
        use_container_width=True,
        hide_index=True
    )

else:
    st.info("Option metrics उपलब्ध नहीं हैं।")


eligible_ids = [
    x["id"]
    for side in ("CE", "PE")
    for x in candidates[side][:3]
]

if eligible_ids:
    try:
        ensure_feed(
            api,
            [index_id] + eligible_ids
        )

    except Exception as exc:
        st.warning(f"Option live feed error: {exc}")


selected = None
side = None

if candidates["CE"]:
    selected = candidates["CE"][0]
    side = "CE"

if (
    candidates["PE"]
    and (
        selected is None
        or abs(candidates["PE"][0]["strike"] - spot)
        < abs(selected["strike"] - spot)
    )
):
    selected = candidates["PE"][0]
    side = "PE"


st.subheader("MS AI Signal")

all_bull = all(
    trends.get(size) == "BULLISH"
    for _, size in FRAMES
)

all_bear = all(
    trends.get(size) == "BEARISH"
    for _, size in FRAMES
)

pcr_ce = pcr is not None and pcr >= 1.0
pcr_pe = pcr is not None and pcr <= 1.0

reasons = []
signal = "NO TRADE"

if not market_open():
    reasons.append("Market समय के बाहर")

elif not fresh:
    reasons.append("Live index tick ताज़ा नहीं है")

elif (
    all_bull
    and pcr_ce
    and oi_bias == "BULLISH"
    and candidates["CE"]
):
    signal = "BUY CE"
    side = "CE"
    selected = candidates["CE"][0]

elif (
    all_bear
    and pcr_pe
    and oi_bias == "BEARISH"
    and candidates["PE"]
):
    signal = "BUY PE"
    side = "PE"
    selected = candidates["PE"][0]

else:
    reasons.append(
        "चारों timeframe, PCR, OI Bias और Greeks filters एक साथ align नहीं हैं"
    )


if signal != "NO TRADE" and selected:
    option_tick = latest_tick(selected["id"])

    if (
        option_tick is None
        or time.time() - option_tick["received"] > 15
    ):
        signal = "NO TRADE"
        reasons.append(
            "चुने गए CE/PE option का fresh live tick नहीं मिला"
        )

    else:
        selected["premium"] = option_tick["price"]


if signal == "NO TRADE":
    st.error("NO TRADE")

    for reason in reasons:
        st.write("•", reason)

else:
    premium = selected["premium"]

    st.success(signal)

    st.write(
        f"Strike: {selected['strike']} | "
        f"Live Option Premium: ₹{premium:.2f}"
    )

    st.write(
        f"Stop Loss: ₹{premium - SL:.2f} | "
        f"Target 1: ₹{premium + T1:.2f} | "
        f"Target 2: ₹{premium + T2:.2f}"
    )

    st.caption(
        "यह paper signal है। कोई order place नहीं होगा।"
    )


st.caption(
    "Live tick आते ही dashboard लगभग 1 सेकंड में refresh होता है। "
    "Chart candles Sahi historical candle API से आती हैं और "
    "आखिरी candle पर live tick लगाया जाता है।"
)
