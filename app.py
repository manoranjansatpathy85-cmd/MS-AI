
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
FRAMES = [
    ("1 घंटा", "1h"),
    ("30 मिनट", "30m"),
    ("15 मिनट", "15m"),
    ("5 मिनट", "5m")
]

st.set_page_config(
    page_title="MS AI",
    page_icon="📈",
    layout="wide"
)

st.title("🚀 MS AI – Live Trading Signal")
st.caption(
    "NIFTY 50 / SENSEX | CE / PE | "
    "केवल market data और paper signals; कोई वास्तविक order नहीं।"
)


@st.cache_resource
def get_state():
    return {
        "api": None,
        "feed": None,
        "thread": None,
        "ticks": {},
        "feed_error": None,
        "subscribed": set(),
        "candles": {},
        "candles_at": 0,
        "chain": None,
        "chain_at": 0,
        "chain_error": None,
        "lock": threading.Lock()
    }


STATE = get_state()


def paise(value):
    try:
        return float(value) / 100.0 if value is not None else None
    except (TypeError, ValueError):
        return None


def num(value, default=None):
    try:
        return float(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def on_tick(data, meta):
    event = meta.get("type")

    if event == "error":
        STATE["feed_error"] = str(data)
        return

    if event != "ltp_tick":
        return

    iid = data.get("instrument_id")
    price = paise(data.get("last_trade_price"))

    if iid is None or price is None or price <= 0:
        return

    with STATE["lock"]:
        STATE["ticks"][int(iid)] = {
            "price": price,
            "received": time.time(),
            "raw": data
        }


def consume_feed(feed):
    try:
        feed.consume()
    except Exception as exc:
        STATE["feed_error"] = str(exc)


def start_feed(api, ids):
    ids = {int(x) for x in ids if x is not None}

    if not ids:
        return

    feed = STATE["feed"]

    if feed is None:
        feed = SahiFeed(api)

        feed.subscribe_ltp(
            sorted(ids),
            on_data_received=on_tick
        )

        thread = threading.Thread(
            target=consume_feed,
            args=(feed,),
            daemon=True
        )

        STATE["feed"] = feed
        STATE["thread"] = thread
        STATE["subscribed"] = set(ids)

        thread.start()
        return

    new_ids = ids - STATE["subscribed"]

    if new_ids:
        feed.subscribe_ltp(
            sorted(new_ids),
            on_data_received=on_tick
        )

        STATE["subscribed"].update(new_ids)


def get_tick(iid):
    with STATE["lock"]:
        item = STATE["ticks"].get(int(iid))
        return dict(item) if item else None


def market_open():
    now = datetime.now(IST)

    return (
        now.weekday() < 5
        and dt_time(9, 15) <= now.time() <= dt_time(15, 30)
    )


def fetch_candles(api, iid, size):
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - 12 * 24 * 60 * 60 * 1000

    response = api.get_candles(
        int(iid),
        size,
        start_ms,
        end_ms,
        include_partial=True
    )

    rows = response.get("candles", [])

    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(
        rows,
        columns=[
            "ts",
            "open",
            "high",
            "low",
            "close",
            "volume"
        ]
    )

    for col in ["open", "high", "low", "close"]:
        df[col] = (
            pd.to_numeric(df[col], errors="coerce") / 100.0
        )

    df["volume"] = (
        pd.to_numeric(df["volume"], errors="coerce")
        .fillna(0)
    )

    df["time"] = (
        pd.to_datetime(df["ts"], unit="ms", utc=True)
        .dt.tz_convert(IST)
    )

    df = (
        df.dropna(subset=["time", "close"])
        .sort_values("time")
        .drop_duplicates("time")
        .reset_index(drop=True)
    )

    return df


def add_indicators(df):
    if df.empty:
        return df

    out = df.copy()

    out["ema9"] = out["close"].ewm(
        span=9,
        adjust=False
    ).mean()

    out["ema20"] = out["close"].ewm(
        span=20,
        adjust=False
    ).mean()

    return out


def apply_tick(df, tick):
    if (
        df.empty
        or not tick
        or time.time() - tick["received"] > 20
    ):
        return add_indicators(df)

    out = df.copy()
    price = tick["price"]
    last = out.index[-1]

    out.loc[last, "close"] = price

    out.loc[last, "high"] = max(
        float(out.loc[last, "high"]),
        price
    )

    out.loc[last, "low"] = min(
        float(out.loc[last, "low"]),
        price
    )

    return add_indicators(out)


def trend(df):
    if len(df) < 20:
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


def show_chart(df, title):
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
        height=330,
        xaxis_rangeslider_visible=False,
        margin=dict(l=10, r=10, t=40, b=10)
    )

    return fig


def field(obj, *names):
    if not isinstance(obj, dict):
        return None

    for name in names:
        value = obj.get(name)

        if value is not None:
            return value

    return None


def greek(leg, name):
    values = (
        leg.get("greeks")
        if isinstance(leg, dict)
        else None
    )

    value = field(
        values,
        name,
        name.lower(),
        name.upper()
    )

    return num(value)


def build_chain_table(chain, spot):
    total_ce = 0.0
    total_pe = 0.0
    prev_ce = 0.0
    prev_pe = 0.0

    rows = []
    choices = {
        "CE": [],
        "PE": []
    }

    strikes = (
        chain.get("strikes", [])
        if isinstance(chain, dict)
        else []
    )

    for row in strikes:
        strike_raw = num(row.get("strike"), 0)
        strike = strike_raw / 100.0

        for side, key in (("CE", "ce"), ("PE", "pe")):
            leg = row.get(key)

            if not isinstance(leg, dict):
                continue

            oi = num(
                field(leg, "open_interest", "oi"),
                0.0
            )

            prev = num(
                field(
                    leg,
                    "previous_open_interest",
                    "prev_open_interest",
                    "oi_previous"
                ),
                0.0
            )

            volume = num(
                field(leg, "volume", "volume_today"),
                0.0
            )

            premium = paise(
                field(leg, "last_trade_price", "ltp")
            )

            iv = num(
                field(leg, "implied_volatility", "iv")
            )

            delta = greek(leg, "delta")
            gamma = greek(leg, "gamma")
            theta = greek(leg, "theta")
            vega = greek(leg, "vega")

            iid = field(
                leg,
                "instrument_id",
                "id"
            )

            if side == "CE":
                total_ce += oi
                prev_ce += prev
            else:
                total_pe += oi
                prev_pe += prev

            rows.append({
                "Strike": strike,
                "Type": side,
                "Premium ₹": premium,
                "OI": oi,
                "OI Change": oi - prev if prev else None,
                "Volume": volume,
                "IV": iv,
                "Delta": delta,
                "Gamma": gamma,
                "Theta": theta,
                "Vega": vega
            })

            delta_ok = (
                delta is not None
                and (
                    0.35 <= delta <= 0.70
                    if side == "CE"
                    else -0.70 <= delta <= -0.35
                )
            )

            greeks_ok = (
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
                and volume > 0
                and oi > 0
                and greeks_ok
            ):
                choices[side].append({
                    "id": int(iid),
                    "strike": strike,
                    "premium": premium,
                    "delta": delta,
                    "gamma": gamma,
                    "theta": theta,
                    "vega": vega
                })

    pcr = (
        total_pe / total_ce
        if total_ce
        else None
    )

    ce_change = total_ce - prev_ce
    pe_change = total_pe - prev_pe

    bias = (
        "BULLISH"
        if pe_change > ce_change
        else "BEARISH"
        if ce_change > pe_change
        else "NEUTRAL"
    )

    for side in ("CE", "PE"):
        choices[side].sort(
            key=lambda x: abs(x["strike"] - spot)
        )

    return (
        pcr,
        bias,
        pd.DataFrame(rows),
        choices
    )


# Market selection
market = st.selectbox(
    "Market चुनें",
    list(INDEXES.keys())
)

index_id = INDEXES[market]

left, right = st.columns(2)

with left:
    if st.button(
        "Sahi API Connect करें",
        type="primary"
    ):
        try:
            key_id = st.secrets.get(
                "SAHI_API_KEY_ID",
                ""
            )

            secret = st.secrets.get(
                "SAHI_API_SECRET",
                ""
            )

            if not key_id or not secret:
                raise RuntimeError(
                    "Streamlit Secrets में API key और secret जाँचें।"
                )

            STATE["api"] = SahiAPI.from_credentials(
                key_id=key_id,
                secret=secret
            )

            st.success(
                "Sahi API Connected Successfully!"
            )

        except Exception as exc:
            st.error(
                f"API Connection Error: {exc}"
            )

with right:
    if st.button("डेटा Refresh करें"):
        STATE["candles_at"] = 0
        STATE["chain_at"] = 0


api = STATE["api"]

if api is None:
    st.info("पहले Sahi API Connect करें।")
    st.stop()


st_autorefresh(
    interval=1000,
    key="msai_live_refresh"
)


# Start index live tick stream
try:
    start_feed(api, [index_id])

except Exception as exc:
    st.error(f"Live Feed Error: {exc}")


tick = get_tick(index_id)

fresh = bool(
    tick
    and time.time() - tick["received"] <= 20
)

if fresh:
    st.metric(
        f"{market} Live Price",
        f"₹{tick['price']:,.2f}"
    )

else:
    st.warning(
        "Index live tick अभी नहीं मिला। "
        "Market बंद होने पर tick न आना सामान्य है।"
    )


if STATE["feed_error"]:
    st.error(
        f"Feed ने error दिया: {STATE['feed_error']}"
    )


# Historical candles: calls spaced to respect rate limit
if (
    time.time() - STATE["candles_at"] > 60
    or not STATE["candles"]
):
    new_frames = {}

    for label, size in FRAMES:
        try:
            new_frames[size] = fetch_candles(
                api,
                index_id,
                size
            )

        except Exception as exc:
            new_frames[size] = pd.DataFrame()

            st.error(
                f"{label} Candle Error: {exc}"
            )

        time.sleep(0.6)

    STATE["candles"] = new_frames
    STATE["candles_at"] = time.time()


# Display charts
frames = {}
trends = {}

st.subheader("📊 Live Market Charts")

for label, size in FRAMES:
    base = STATE["candles"].get(
        size,
        pd.DataFrame()
    )

    current = apply_tick(base, tick)

    frames[size] = current
    trends[size] = trend(current)

    st.markdown(
        f"**{label}: {trends[size]}**"
    )

    st.plotly_chart(
        show_chart(
            current,
            f"{market} – {label}"
        ),
        use_container_width=True,
        key=f"msai_chart_{size}"
    )


# Option chain: refresh once per 60 seconds
if (
    time.time() - STATE["chain_at"] > 60
    or STATE["chain"] is None
):
    try:
        STATE["chain"] = api.get_option_chain(
            index_id
        )

        STATE["chain_error"] = None

    except Exception as exc:
        STATE["chain_error"] = str(exc)

    STATE["chain_at"] = time.time()


chain = STATE["chain"]

st.subheader("📋 Option Chain / Greeks")

if STATE["chain_error"]:
    st.error(
        f"Option Chain Error: {STATE['chain_error']}"
    )

if (
    not isinstance(chain, dict)
    or not chain.get("strikes")
):
    st.warning(
        "Option Chain अभी उपलब्ध नहीं है। "
        "ऊपर दिख रहा error देखें।"
    )
    st.stop()


spot = (
    tick["price"]
    if fresh
    else paise(chain.get("last_price"))
)

if spot is None:
    spot = 0.0


pcr, oi_bias, option_df, choices = build_chain_table(
    chain,
    spot
)

a, b, c = st.columns(3)

a.metric(
    "PCR",
    f"{pcr:.2f}" if pcr is not None else "N/A"
)

b.metric(
    "OI Bias",
    oi_bias
)

c.metric(
    "Expiry",
    str(chain.get("expiry", "N/A"))
)


if not option_df.empty:
    st.dataframe(
        option_df,
        use_container_width=True,
        hide_index=True
    )

else:
    st.info(
        "Option Greeks / OI fields इस response में उपलब्ध नहीं हैं।"
    )


# Subscribe to selected option instruments
option_ids = [
    item["id"]
    for side in ("CE", "PE")
    for item in choices[side][:3]
]

if option_ids:
    try:
        start_feed(
            api,
            [index_id] + option_ids
        )

    except Exception as exc:
        st.error(
            f"Option live subscription Error: {exc}"
        )


# Signal engine
st.subheader("🤖 MS AI Signal")

all_bull = all(
    trends.get(size) == "BULLISH"
    for _, size in FRAMES
)

all_bear = all(
    trends.get(size) == "BEARISH"
    for _, size in FRAMES
)

signal = "NO TRADE"
chosen = None
side = None
reasons = []


if not market_open():
    reasons.append(
        "Market समय के बाहर है।"
    )

elif not fresh:
    reasons.append(
        "Index का fresh live tick नहीं मिला।"
    )

elif (
    all_bull
    and pcr is not None
    and pcr >= 1
    and oi_bias == "BULLISH"
    and choices["CE"]
):
    signal = "BUY CE"
    side = "CE"
    chosen = choices["CE"][0]

elif (
    all_bear
    and pcr is not None
    and pcr <= 1
    and oi_bias == "BEARISH"
    and choices["PE"]
):
    signal = "BUY PE"
    side = "PE"
    chosen = choices["PE"][0]

else:
    reasons.append(
        "चारों timeframe, PCR, OI और Greeks filters "
        "एक दिशा में नहीं हैं।"
    )


# Require a fresh live option premium
if chosen:
    option_tick = get_tick(chosen["id"])

    if (
        not option_tick
        or time.time() - option_tick["received"] > 20
    ):
        signal = "NO TRADE"

        reasons.append(
            "चुने गए option का live premium tick अभी नहीं मिला।"
        )

    else:
        chosen["premium"] = option_tick["price"]


if signal == "NO TRADE":
    st.error("NO TRADE")

    for reason in reasons:
        st.write("• " + reason)

else:
    premium = chosen["premium"]

    st.success(signal)

    st.write(
        f"Strike: {chosen['strike']:.2f} | "
        f"Live Premium: ₹{premium:.2f}"
    )

    st.write(
        f"Stop Loss: ₹{premium - SL:.2f} | "
        f"Target 1: ₹{premium + T1:.2f} | "
        f"Target 2: ₹{premium + T2:.2f}"
    )


st.caption(
    "Paper signals only. कोई वास्तविक order नहीं लगेगा। "
    "Live tick उपलब्धता और API response market तथा account पर निर्भर हैं।"
)
