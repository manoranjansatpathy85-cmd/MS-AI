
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

INDEXES = {
    "NIFTY 50": 10854,
    "SENSEX": 736320
}

# केवल चार टाइमफ्रेम
FRAMES = [
    ("30 मिनट", "30m"),
    ("15 मिनट", "15m"),
    ("5 मिनट", "5m"),
    ("3 मिनट Entry Confirmation", "3m")
]

MAIN_FRAMES = ["30m", "15m", "5m"]
ENTRY_FRAME = "3m"

st.set_page_config(
    page_title="MS AI",
    page_icon="📈",
    layout="wide"
)

st.title("🚀 MS AI – Live Trading Signal")
st.caption(
    "NIFTY 50 / SENSEX | CE / PE | "
    "सिर्फ सिग्नल। कोई वास्तविक ऑर्डर अपने-आप नहीं लगेगा।"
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


def field(obj, *names):
    if not isinstance(obj, dict):
        return None

    for name in names:
        value = obj.get(name)
        if value is not None:
            return value

    return None


def unwrap_response(response):
    if not isinstance(response, dict):
        return response

    candidate = response

    for _ in range(3):
        if "strikes" in candidate:
            return candidate

        nested = candidate.get("data")

        if isinstance(nested, dict):
            candidate = nested
        else:
            break

    return candidate


def on_tick(data, meta):
    if not isinstance(data, dict) or not isinstance(meta, dict):
        return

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

    if not isinstance(response, dict):
        return pd.DataFrame()

    rows = response.get("candles")

    if rows is None and isinstance(response.get("data"), dict):
        rows = response["data"].get("candles")

    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(
        rows,
        columns=[
            "ts", "open", "high",
            "low", "close", "volume"
        ]
    )

    for col in ["open", "high", "low", "close"]:
        df[col] = pd.to_numeric(
            df[col],
            errors="coerce"
        ) / 100.0

    df["volume"] = pd.to_numeric(
        df["volume"],
        errors="coerce"
    ).fillna(0)

    df["time"] = (
        pd.to_datetime(
            df["ts"],
            unit="ms",
            utc=True
        ).dt.tz_convert(IST)
    )

    return (
        df.dropna(subset=["time", "close"])
        .sort_values("time")
        .drop_duplicates("time")
        .reset_index(drop=True)
    )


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
        fig.add_trace(go.Candlestick(
            x=df["time"],
            open=df["open"],
            high=df["high"],
            low=df["low"],
            close=df["close"],
            name="Price"
        ))

        fig.add_trace(go.Scatter(
            x=df["time"],
            y=df["ema9"],
            name="EMA 9"
        ))

        fig.add_trace(go.Scatter(
            x=df["time"],
            y=df["ema20"],
            name="EMA 20"
        ))

    fig.update_layout(
        title=title,
        height=330,
        xaxis_rangeslider_visible=False,
        margin=dict(l=10, r=10, t=40, b=10)
    )

    return fig


def greek(leg, name):
    values = leg.get("greeks") if isinstance(leg, dict) else None

    if not isinstance(values, dict):
        return None

    return num(
        field(values, name, name.lower(), name.upper())
    )


def build_chain_table(chain, spot):
    total_ce = 0.0
    total_pe = 0.0
    prev_ce = 0.0
    prev_pe = 0.0

    ce_oi_found = False
    pe_oi_found = False
    ce_prev_found = False
    pe_prev_found = False

    rows = []
    choices = {"CE": [], "PE": []}

    chain = unwrap_response(chain)

    strikes = (
        chain.get("strikes", [])
        if isinstance(chain, dict)
        else []
    )

    for row in strikes:
        if not isinstance(row, dict):
            continue

        strike_raw = num(row.get("strike"))

        strike = (
            strike_raw / 100.0
            if strike_raw is not None
            else None
        )

        for side, key in (("CE", "ce"), ("PE", "pe")):
            leg = row.get(key)

            if not isinstance(leg, dict):
                continue

            oi = num(
                field(leg, "open_interest", "oi")
            )

            prev = num(field(
                leg,
                "prev_open_interest",
                "previous_open_interest",
                "oi_previous"
            ))

            volume = num(
                field(leg, "volume_today", "volume")
            )

            premium_raw = num(
                field(leg, "last_trade_price", "ltp")
            )

            premium = (
                premium_raw / 100.0
                if premium_raw is not None
                else None
            )

            iv = num(
                field(leg, "implied_volatility", "iv")
            )

            delta = greek(leg, "delta")
            gamma = greek(leg, "gamma")
            theta = greek(leg, "theta")
            vega = greek(leg, "vega")

            iid = field(leg, "instrument_id", "id")

            if side == "CE":
                if oi is not None:
                    total_ce += oi
                    ce_oi_found = True

                if prev is not None:
                    prev_ce += prev
                    ce_prev_found = True

            else:
                if oi is not None:
                    total_pe += oi
                    pe_oi_found = True

                if prev is not None:
                    prev_pe += prev
                    pe_prev_found = True

            rows.append({
                "Strike": strike,
                "Type": side,
                "Premium ₹": premium,
                "OI": oi,
                "OI Change": (
                    oi - prev
                    if oi is not None and prev is not None
                    else None
                ),
                "Volume": volume,
                "IV": iv,
                "Delta": delta,
                "Gamma": gamma,
                "Theta": theta,
                "Vega": vega
            })

            # Greeks, OI और Volume signal filters नहीं हैं।
            if iid is not None and strike is not None:
                choices[side].append({
                    "id": int(iid),
                    "strike": strike,
                    "premium": premium
                })

    pcr = (
        total_pe / total_ce
        if ce_oi_found and pe_oi_found and total_ce > 0
        else None
    )

    if (
        ce_oi_found
        and pe_oi_found
        and ce_prev_found
        and pe_prev_found
    ):
        ce_change = total_ce - prev_ce
        pe_change = total_pe - prev_pe

        bias = (
            "BULLISH" if pe_change > ce_change
            else "BEARISH" if ce_change > pe_change
            else "NEUTRAL"
        )
    else:
        bias = "N/A"

    for side in ("CE", "PE"):
        choices[side].sort(
            key=lambda item: abs(item["strike"] - spot)
        )

    return pcr, bias, pd.DataFrame(rows), choices


# MARKET SELECTION

market = st.selectbox(
    "Market चुनें",
    list(INDEXES.keys())
)

index_id = INDEXES[market]

left, right = st.columns(2)

with left:
    if st.button("Sahi API Connect करें", type="primary"):
        try:
            key_id = st.secrets.get(
                "SAHI_API_KEY_ID", ""
            )

            secret = st.secrets.get(
                "SAHI_API_SECRET", ""
            )

            if not key_id or not secret:
                raise RuntimeError(
                    "Streamlit Secrets में API key और secret जाँचें।"
                )

            STATE["api"] = SahiAPI.from_credentials(
                key_id=key_id,
                secret=secret
            )

            st.success("Sahi API Connected Successfully!")

        except Exception as exc:
            st.error(f"API Connection Error: {exc}")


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

try:
    start_feed(api, [index_id])
except Exception as exc:
    st.error(f"Live Feed Error: {exc}")


tick = get_tick(index_id)

fresh = bool(
    tick and time.time() - tick["received"] <= 20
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


# HISTORICAL CANDLES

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
            st.error(f"{label} Candle Error: {exc}")

        time.sleep(0.6)

    STATE["candles"] = new_frames
    STATE["candles_at"] = time.time()


# DISPLAY CHARTS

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


# OPTION CHAIN

if (
    time.time() - STATE["chain_at"] > 60
    or STATE["chain"] is None
):
    try:
        STATE["chain"] = api.get_option_chain(index_id)
        STATE["chain_error"] = None

    except Exception as exc:
        STATE["chain_error"] = str(exc)

    STATE["chain_at"] = time.time()


chain = unwrap_response(STATE["chain"])

st.subheader("📋 Option Chain / Greeks")

if STATE["chain_error"]:
    st.error(
        f"Option Chain Error: {STATE['chain_error']}"
    )


with st.expander("🔎 Option Chain API जाँच"):
    st.write(
        "Response type:",
        type(STATE["chain"]).__name__
    )

    if isinstance(STATE["chain"], dict):
        st.write(
            "Original response keys:",
            list(STATE["chain"].keys())
        )

    if isinstance(chain, dict):
        st.write(
            "Parsed response keys:",
            list(chain.keys())
        )

        raw_strikes = chain.get("strikes", [])

        st.write(
            "Total strikes:",
            len(raw_strikes)
        )

        sample = next(
            (
                item for item in raw_strikes
                if isinstance(item, dict)
                and (
                    isinstance(item.get("ce"), dict)
                    or isinstance(item.get("pe"), dict)
                )
            ),
            None
        )

        if sample:
            st.write(
                "Sample strike:",
                sample.get("strike")
            )

            st.write(
                "CE raw fields:",
                list(sample["ce"].keys())
                if isinstance(sample.get("ce"), dict)
                else "Not present"
            )

            st.write(
                "PE raw fields:",
                list(sample["pe"].keys())
                if isinstance(sample.get("pe"), dict)
                else "Not present"
            )

            st.write(
                "Sample CE data:",
                sample.get("ce")
            )

            st.write(
                "Sample PE data:",
                sample.get("pe")
            )

        else:
            st.warning(
                "Response में कोई CE/PE sample leg नहीं मिला।"
            )

    else:
        st.write(
            "API response:",
            str(STATE["chain"])[:3000]
        )


pcr = None
oi_bias = "N/A"
option_df = pd.DataFrame()
choices = {"CE": [], "PE": []}

spot = tick["price"] if fresh else None

if isinstance(chain, dict) and chain.get("strikes"):

    if spot is None:
        spot = paise(chain.get("last_price"))

    if spot is not None:
        pcr, oi_bias, option_df, choices = build_chain_table(
            chain,
            spot
        )

    a, b, c = st.columns(3)

    a.metric(
        "PCR",
        f"{pcr:.2f}" if pcr is not None else "N/A"
    )

    b.metric("OI Bias", oi_bias)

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
            "Option Chain में CE/PE data उपलब्ध नहीं है।"
        )

else:
    st.warning(
        "Option Chain उपलब्ध नहीं है। "
        "Trend signal फिर भी अलग से calculate होगा।"
    )


# OPTION LIVE SUBSCRIPTION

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


# NEW SIGNAL ENGINE

st.subheader("🤖 MS AI Signal")

main_trends = [
    trends.get(size, "DATA कम")
    for size in MAIN_FRAMES
]

entry_trend = trends.get(
    ENTRY_FRAME,
    "DATA कम"
)

all_bull = all(
    value == "BULLISH"
    for value in main_trends
)

all_bear = all(
    value == "BEARISH"
    for value in main_trends
)

signal = "NO TRADE"
direction = None
reasons = []

if not market_open():
    reasons.append("Market समय के बाहर है।")

elif not fresh:
    reasons.append("Index का fresh live tick नहीं मिला।")

elif all_bull and entry_trend == "BULLISH":
    signal = "BUY CE"
    direction = "CE"

elif all_bear and entry_trend == "BEARISH":
    signal = "BUY PE"
    direction = "PE"

else:
    if not all_bull and not all_bear:
        reasons.append(
            "30, 15 और 5 मिनट के तीनों ट्रेंड एक दिशा में नहीं हैं।"
        )

    if entry_trend == "SIDEWAYS":
        reasons.append(
            "3 मिनट Entry Confirmation अभी नहीं मिला।"
        )

    elif entry_trend == "DATA कम":
        reasons.append(
            "3 मिनट का पर्याप्त डेटा उपलब्ध नहीं है।"
        )


if signal == "NO TRADE":

    st.error("⛔ NO TRADE")

    for reason in reasons:
        st.write("• " + reason)

else:

    st.success(f"🚀 {signal}")

    st.write(
        "30 मिनट:",
        trends.get("30m")
    )

    st.write(
        "15 मिनट:",
        trends.get("15m")
    )

    st.write(
        "5 मिनट:",
        trends.get("5m")
    )

    st.write(
        "3 मिनट Entry Confirmation:",
        entry_trend
    )

    selected = (
        choices[direction][0]
        if choices[direction]
        else None
    )

    if selected:

        st.write(
            f"निकटतम Strike: {selected['strike']:.2f}"
        )

        option_tick = get_tick(selected["id"])

        if (
            option_tick
            and time.time() - option_tick["received"] <= 20
        ):

            premium = option_tick["price"]

            st.write(
                f"Option Live Premium: ₹{premium:.2f}"
            )

            st.write(
                f"Stop Loss: ₹{max(0, premium - SL):.2f}"
            )

            st.write(
                f"Target 1: ₹{premium + T1:.2f}"
            )

            st.write(
                f"Target 2: ₹{premium + T2:.2f}"
            )

        elif selected["premium"] is not None:

            st.write(
                f"Option Chain Premium: ₹{selected['premium']:.2f}"
            )

            st.info(
                "Option का fresh live tick अभी नहीं मिला। "
                "यह premium live execution price नहीं है।"
            )

        else:

            st.info(
                "Option premium उपलब्ध नहीं है। "
                "BUY करने से पहले अपने broker में premium जाँचें।"
            )

    else:

        st.info(
            "Option contract की जानकारी उपलब्ध नहीं है। कृपया Sahi Option Chain में उपलब्ध contract जाँचें।"
