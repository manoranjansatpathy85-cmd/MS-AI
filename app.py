
import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo
from sahiapi import SahiAPI

IST = ZoneInfo("Asia/Kolkata")
SL, T1, T2 = 10, 20, 30

INDEXES = {
    "NIFTY 50": 10854,
    "SENSEX": 736320
}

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

st.title("🚀 MS AI – Multi-Factor Trading Dashboard")
st.caption(
    "NIFTY 50 और SENSEX | CE/PE Paper Signals | "
    "कोई वास्तविक ऑर्डर नहीं"
)


def num(x):
    try:
        return float(x) if x is not None else None
    except (TypeError, ValueError):
        return None


def rupees(x):
    v = num(x)
    return v / 100 if v is not None else None


@st.cache_resource(show_spinner=False)
def connect():
    key = st.secrets.get("SAHI_API_KEY_ID", "")
    secret = st.secrets.get("SAHI_API_SECRET", "")

    if not key or not secret:
        raise RuntimeError(
            "Streamlit Secrets में SAHI_API_KEY_ID "
            "और SAHI_API_SECRET जाँचें।"
        )

    return SahiAPI.from_credentials(
        key_id=key,
        secret=secret
    )


def candles(api, iid, size):
    end = int(datetime.now(IST).timestamp() * 1000)
    start = end - 12 * 24 * 60 * 60 * 1000

    result = api.get_candles(
        int(iid),
        size,
        start,
        end,
        include_partial=False
    )

    rows = result.get("candles", []) if isinstance(result, dict) else []

    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows)

    if df.shape[1] < 6:
        return pd.DataFrame()

    df = df.iloc[:, :6].copy()

    df.columns = [
        "ts", "open", "high",
        "low", "close", "volume"
    ]

    for c in [
        "ts", "open", "high",
        "low", "close", "volume"
    ]:
        df[c] = pd.to_numeric(df[c], errors="coerce")

    df = df.dropna(
        subset=["ts", "open", "high", "low", "close"]
    )

    df = df.sort_values("ts")

    for c in ["open", "high", "low", "close"]:
        df[c] = df[c] / 100

    df["time"] = pd.to_datetime(
        df["ts"],
        unit="ms",
        utc=True
    ).dt.tz_convert("Asia/Kolkata")

    df["ema9"] = df["close"].ewm(
        span=9,
        adjust=False
    ).mean()

    df["ema20"] = df["close"].ewm(
        span=20,
        adjust=False
    ).mean()

    return df.reset_index(drop=True)


def trend(df):
    if df.empty or len(df) < 21:
        return "DATA कम"

    r = df.iloc[-1]

    if r.ema9 > r.ema20 and r.close > r.ema9:
        return "BULLISH"

    if r.ema9 < r.ema20 and r.close < r.ema9:
        return "BEARISH"

    return "SIDEWAYS"


def chart(df, title):
    if df.empty:
        st.warning(title + ": डेटा उपलब्ध नहीं")
        return

    fig = go.Figure()

    fig.add_trace(
        go.Candlestick(
            x=df.time,
            open=df.open,
            high=df.high,
            low=df.low,
            close=df.close,
            name="Price"
        )
    )

    fig.add_trace(
        go.Scatter(
            x=df.time,
            y=df.ema9,
            name="EMA 9"
        )
    )

    fig.add_trace(
        go.Scatter(
            x=df.time,
            y=df.ema20,
            name="EMA 20"
        )
    )

    fig.update_layout(
        title=title,
        height=360,
        xaxis_rangeslider_visible=False
    )

    st.plotly_chart(
        fig,
        use_container_width=True
    )


def option_metrics(chain, spot):
    strikes = chain.get("strikes", []) if isinstance(chain, dict) else []

    rows = [
        x for x in strikes
        if isinstance(x, dict)
        and num(x.get("strike")) is not None
    ]

    if not rows:
        return None, pd.DataFrame()

    call_oi = 0.0
    put_oi = 0.0
    call_change = 0.0
    put_change = 0.0

    display = []

    for r in rows:
        ce = r.get("ce") or {}
        pe = r.get("pe") or {}

        coi = num(ce.get("open_interest")) or 0
        poi = num(pe.get("open_interest")) or 0

        cprev = num(ce.get("prev_open_interest")) or 0
        pprev = num(pe.get("prev_open_interest")) or 0

        call_oi += coi
        put_oi += poi

        call_change += coi - cprev
        put_change += poi - pprev

        strike = (num(r.get("strike")) or 0) / 100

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

    if put_change > call_change:
        oi_bias = "BULLISH"
    elif call_change > put_change:
        oi_bias = "BEARISH"
    else:
        oi_bias = "NEUTRAL"

    stats = {
        "PCR": pcr,
        "Call OI": call_oi,
        "Put OI": put_oi,
        "Call OI Change": call_change,
        "Put OI Change": put_change,
        "OI Bias": oi_bias
    }

    return stats, pd.DataFrame(display)


def market_open():
    now = datetime.now(IST)

    return (
        now.weekday() < 5
        and dt_time(9, 15) <= now.time() <= dt_time(15, 30)
    )


def option_leg_for_signal(chain, spot, side):
    strikes = chain.get("strikes", [])
    candidates = []

    for row in strikes:
        leg = row.get("ce" if side == "CE" else "pe")

        if not isinstance(leg, dict):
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
            strike, premium, delta,
            gamma, theta, vega, iv
        )

        if any(v is None for v in values):
            continue

        if side == "CE":
            delta_ok = 0.35 <= delta <= 0.70
        else:
            delta_ok = -0.70 <= delta <= -0.35

        greeks_ok = (
            gamma > 0
            and theta < 0
            and vega > 0
        )

        if (
            premium > 10
            and volume > 0
            and oi is not None
            and delta_ok
            and greeks_ok
        ):
            distance = abs(strike / 100 - spot)

            candidates.append(
                (distance, row, leg)
            )

    if not candidates:
        return None

    candidates.sort(key=lambda x: x[0])

    return candidates[0][1], candidates[0][2]


with st.sidebar:
    market = st.selectbox(
        "Market चुनें",
        list(INDEXES.keys())
    )

    st.markdown("**Paper Risk Rules**")
    st.write(f"SL: {SL} option premium points")
    st.write(f"Target 1: +{T1}")
    st.write(f"Target 2: +{T2}")

    st.caption("कोई वास्तविक ऑर्डर नहीं लगेगा।")


try:
    api = connect()
    st.success("Sahi API Connected Successfully!")

except Exception as e:
    st.error(f"API connection error: {e}")
    st.stop()


iid = INDEXES[market]

try:
    q = api.get_quotes(iid)

    qdata = q.get("data", {}) if isinstance(q, dict) else {}

    quote = (
        qdata.get(str(iid), {})
        if isinstance(qdata, dict)
        else {}
    )

    spot = rupees(quote.get("last_trade_price"))

    if spot is None:
        st.error("Index price नहीं मिला।")
        st.stop()

except Exception as e:
    st.error(f"Quote error: {e}")
    st.stop()


st.subheader(
    f"{market} | Index LTP ₹{spot:,.2f} | ID {iid}"
)


st.divider()
st.subheader("1. Multi-Timeframe Trend")

frame_data = {}
trends = {}

cols = st.columns(4)

for i, (label, size) in enumerate(FRAMES):

    try:
        frame_data[size] = candles(api, iid, size)
        trends[size] = trend(frame_data[size])

    except Exception:
        frame_data[size] = pd.DataFrame()
        trends[size] = "DATA ERROR"

    with cols[i]:
        st.metric(label, trends[size])


with st.expander("चारों Timeframe Charts", expanded=False):

    for label, size in FRAMES:
        chart(
            frame_data[size],
            f"{market} – {label}"
        )


st.divider()
st.subheader("2. Option Chain, PCR और Greeks")

chain = None
expiry = None

try:
    expiry_response = api.get_option_expiries(iid)

    expiries = expiry_response.get("expiries", [])

    if not expiries:
        st.warning("Expiry उपलब्ध नहीं है।")
        st.stop()

    expiry = st.selectbox(
        "Expiry",
        expiries
    )

    if st.button(
        "Load Option Chain + Analysis",
        type="primary"
    ):
        st.session_state["msai_chain"] = (
            api.get_option_chain(iid, expiry)
        )

        st.session_state["msai_expiry"] = expiry

    chain = st.session_state.get("msai_chain")

    if (
        chain
        and st.session_state.get("msai_expiry") == expiry
    ):

        stats, opt_df = option_metrics(chain, spot)

        if stats:

            a, b, c = st.columns(3)

            a.metric(
                "PCR (OI)",
                f"{stats['PCR']:.2f}"
                if stats["PCR"] is not None
                else "N/A"
            )

            b.metric(
                "OI Bias",
                stats["OI Bias"]
            )

            c.metric(
                "Put OI / Call OI",
                f"{stats['Put OI']:,.0f} / {stats['Call OI']:,.0f}"
            )

            st.write(
                f"Call OI Change: {stats['Call OI Change']:,.0f} "
                f"| Put OI Change: {stats['Put OI Change']:,.0f}"
            )

            st.dataframe(
                opt_df,
                use_container_width=True,
                hide_index=True
            )

            st.caption(
                "OI Change = Current OI minus Previous-day OI. "
                "यह intraday OI Change नहीं है। PCR पूरे returned "
                "Option Chain के OI से निकाला गया है।"
            )

        else:
            st.warning("Option Chain strikes उपलब्ध नहीं।")

    else:
        st.info("पहले Load Option Chain + Analysis दबाएँ।")

except Exception as e:
    st.error(f"Option Chain error: {e}")


st.divider()
st.subheader("3. MS AI – Filtered Paper Signal")

st.caption(
    "चारों timeframe, PCR, OI, Greeks और option premium "
    "की जाँच के बाद ही संभावित signal दिखेगा।"
)


if not market_open():

    st.info(
        "Market बंद है। अगले Trading Session में जाँचें।"
    )

elif not (
    chain
    and st.session_state.get("msai_expiry") == expiry
):

    st.info("पहले Option Chain लोड करें।")

else:

    direction = None

    if all(
        trends.get(x) == "BULLISH"
        for x in ["1h", "30m", "15m", "5m"]
    ):
        direction = "CE"

    elif all(
        trends.get(x) == "BEARISH"
        for x in ["1h", "30m", "15m", "5m"]
    ):
        direction = "PE"

    if direction is None:

        st.error(
            "NO TRADE — चारों timeframe एक दिशा में सहमत नहीं हैं।"
        )

    else:

        stats, _ = option_metrics(chain, spot)

        pcr = stats.get("PCR") if stats else None
        oi_bias = stats.get("OI Bias") if stats else "NEUTRAL"

        if direction == "CE":
            pcr_ok = pcr is not None and pcr >= 1.0
            oi_ok = oi_bias == "BULLISH"
        else:
            pcr_ok = pcr is not None and pcr <= 1.0
            oi_ok = oi_bias == "BEARISH"

        chosen = option_leg_for_signal(
            chain,
            spot,
            direction
        )

        if not pcr_ok or not oi_ok or chosen is None:

            st.error(
                "NO TRADE — PCR/OI या option Greeks/premium "
                "filters सहमत नहीं हैं।"
            )

        else:

            row, leg = chosen

            option_id = num(leg.get("instrument_id"))

            if option_id is None:
                option_df = pd.DataFrame()
            else:
                option_df = candles(
                    api,
                    int(option_id),
                    "5m"
                )

            option_trend = trend(option_df)

            expected = (
                "BULLISH"
                if direction == "CE"
                else "BEARISH"
            )

            if option_trend != expected:

                st.error(
                    "NO TRADE — चुने गए option की 5m पुष्टि नहीं मिली।"
                )

            else:

                premium = rupees(
                    leg.get("last_trade_price")
                )

                greeks = leg.get("greeks") or {}

                delta = num(greeks.get("delta"))
                gamma = num(greeks.get("gamma"))
                theta = num(greeks.get("theta"))
                vega = num(greeks.get("vega"))
                iv = num(leg.get("implied_volatility"))

                st.success(
                    f"PAPER SIGNAL: BUY {direction}"
                )

                st.write(
                    f"Strike: {num(row.get('strike'))/100:.2f} "
                    f"| Option Premium: ₹{premium:.2f}"
                )

                st.write(
                    f"SL: ₹{premium-SL:.2f} "
                    f"| Target 1: ₹{premium+T1:.2f} "
                    f"| Target 2: ₹{premium+T2:.2f}"
                )

                st.write(
                    f"Delta: {delta} | Gamma: {gamma} "
                    f"| Theta: {theta} | Vega: {vega} "
                    f"| IV: {iv}%"
                )

                st.warning(
                    "यह research/paper signal है। "
                    "Profit या accuracy की गारंटी नहीं है।"
                )


st.caption(
    "MS AI | Market Data Only | Paper Signals Only | "
    "No Automatic or Real Orders"
)
