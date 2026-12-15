
import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from datetime import datetime, timedelta, time as dt_time
from zoneinfo import ZoneInfo
from sahiapi import SahiAPI

IST = ZoneInfo("Asia/Kolkata")
SL_POINTS = 10
TARGET1 = 20
TARGET2 = 30

INDEXES = {
    "NIFTY 50": {"id": 10854, "name": "nifty 50"},
    "SENSEX": {"id": 736320, "name": "sensex"},
}

TIMEFRAMES = {
    "5 मिनट": "5m",
    "15 मिनट": "15m",
    "30 मिनट": "30m",
    "1 घंटा": "1h",
}

st.set_page_config(
    page_title="MS AI Trading Dashboard",
    page_icon="📈",
    layout="wide"
)

st.title("🚀 MS AI – AI Trading Dashboard")
st.caption(
    "NIFTY 50 | SENSEX | CE / PE | "
    "केवल Market Data और Paper Signals — कोई वास्तविक BUY/SELL ऑर्डर नहीं"
)


def money(value):
    try:
        if value is None:
            return None
        return float(value) / 100
    except (TypeError, ValueError):
        return None


def safe_num(value):
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def get_api():
    key_id = st.secrets.get("SAHI_API_KEY_ID", "")
    secret = st.secrets.get("SAHI_API_SECRET", "")

    if not key_id or not secret:
        raise RuntimeError(
            "Streamlit Secrets में SAHI_API_KEY_ID "
            "और SAHI_API_SECRET नहीं मिले।"
        )

    return SahiAPI.from_credentials(
        key_id=key_id,
        secret=secret
    )


@st.cache_resource(show_spinner=False)
def cached_api():
    return get_api()


def extract_instruments(raw):
    if isinstance(raw, list):
        return raw

    if isinstance(raw, dict):
        for key in ("instruments", "data", "rows"):
            value = raw.get(key)
            if isinstance(value, list):
                return value

    return []


def resolve_index(api, market_name):
    wanted = INDEXES[market_name]
    instruments = extract_instruments(api.get_instruments())

    for item in instruments:
        if not isinstance(item, dict):
            continue

        iid = item.get("id", item.get("instrument_id"))
        company = str(
            item.get("company_name", item.get("name", ""))
        ).strip().lower()

        if (
            str(iid) == str(wanted["id"])
            and company == wanted["name"]
        ):
            return int(iid)

    # Known instrument IDs.
    # SENSEX 50 को शामिल नहीं किया गया है।
    return int(wanted["id"])


def get_quote(api, instrument_id):
    response = api.get_quotes(int(instrument_id))

    data = response.get("data", {}) if isinstance(response, dict) else {}

    if isinstance(data, dict):
        return data.get(str(instrument_id), {})

    return {}


def get_candles(api, instrument_id, interval):
    now_ms = int(datetime.now(IST).timestamp() * 1000)

    days = 12 if interval in ("30m", "1h") else 7

    response = api.get_candles(
        int(instrument_id),
        interval,
        now_ms - days * 24 * 60 * 60 * 1000,
        now_ms,
        include_partial=False
    )

    rows = response.get("candles", []) if isinstance(response, dict) else []

    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows)

    if df.shape[1] < 6:
        return pd.DataFrame()

    df = df.iloc[:, :6]
    df.columns = [
        "Timestamp", "Open", "High",
        "Low", "Close", "Volume"
    ]

    for col in [
        "Open", "High", "Low",
        "Close", "Volume", "Timestamp"
    ]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    for col in ["Open", "High", "Low", "Close"]:
        df[col] = df[col] / 100.0

    df = df.dropna(
        subset=["Timestamp", "Open", "High", "Low", "Close"]
    )

    df = df.sort_values("Timestamp").reset_index(drop=True)

    df["Time"] = pd.to_datetime(
        df["Timestamp"],
        unit="ms",
        utc=True
    ).dt.tz_convert("Asia/Kolkata")

    df["EMA 9"] = df["Close"].ewm(
        span=9,
        adjust=False
    ).mean()

    df["EMA 20"] = df["Close"].ewm(
        span=20,
        adjust=False
    ).mean()

    return df


def trend_from_df(df):
    if df.empty or len(df) < 21:
        return "DATA कम", None

    last = df.iloc[-1]

    if (
        last["EMA 9"] > last["EMA 20"]
        and last["Close"] > last["EMA 9"]
    ):
        return "BULLISH", float(last["Close"])

    if (
        last["EMA 9"] < last["EMA 20"]
        and last["Close"] < last["EMA 9"]
    ):
        return "BEARISH", float(last["Close"])

    return "SIDEWAYS", float(last["Close"])


def show_chart(df, title):
    if df.empty:
        st.warning(f"{title}: Candle data उपलब्ध नहीं है।")
        return

    fig = go.Figure()

    fig.add_trace(
        go.Candlestick(
            x=df["Time"],
            open=df["Open"],
            high=df["High"],
            low=df["Low"],
            close=df["Close"],
            name="Price"
        )
    )

    fig.add_trace(
        go.Scatter(
            x=df["Time"],
            y=df["EMA 9"],
            name="EMA 9",
            line=dict(width=1.5)
        )
    )

    fig.add_trace(
        go.Scatter(
            x=df["Time"],
            y=df["EMA 20"],
            name="EMA 20",
            line=dict(width=1.5)
        )
    )

    fig.update_layout(
        title=title,
        height=420,
        xaxis_rangeslider_visible=False,
        margin=dict(l=10, r=10, t=40, b=10)
    )

    st.plotly_chart(fig, use_container_width=True)


def market_is_open():
    now = datetime.now(IST)

    return (
        now.weekday() < 5
        and dt_time(9, 15) <= now.time() <= dt_time(15, 30)
    )


def leg_greeks(leg):
    if not isinstance(leg, dict):
        return {
            "Premium": None,
            "IV %": None,
            "Delta": None,
            "Gamma": None,
            "Theta": None,
            "Vega": None
        }

    greeks = leg.get("greeks") or {}

    return {
        "Premium": money(leg.get("last_trade_price")),
        "IV %": safe_num(leg.get("implied_volatility")),
        "Delta": safe_num(greeks.get("delta")),
        "Gamma": safe_num(greeks.get("gamma")),
        "Theta": safe_num(greeks.get("theta")),
        "Vega": safe_num(greeks.get("vega"))
    }


def option_table(chain, spot):
    strikes = chain.get("strikes", []) if isinstance(chain, dict) else []

    valid = [
        x for x in strikes
        if isinstance(x, dict)
        and safe_num(x.get("strike")) is not None
    ]

    if not valid:
        return pd.DataFrame(), 0, 0

    valid.sort(
        key=lambda x: abs(float(x["strike"]) / 100 - spot)
    )

    selected = valid[:11]

    rows = []
    greek_available = 0
    greek_total = 0

    for item in selected:
        row = {
            "Strike": float(item["strike"]) / 100
        }

        for side in ("ce", "pe"):
            leg = item.get(side)
            prefix = side.upper()

            if isinstance(leg, dict):
                vals = leg_greeks(leg)

                row[f"{prefix} Premium"] = vals["Premium"]
                row[f"{prefix} OI"] = leg.get("open_interest")
                row[f"{prefix} Volume"] = leg.get("volume_today")

                for field in (
                    "IV %", "Delta", "Gamma", "Theta", "Vega"
                ):
                    row[f"{prefix} {field}"] = vals[field]

                    greek_total += 1

                    if vals[field] is not None:
                        greek_available += 1

            else:
                for field in (
                    "Premium", "OI", "Volume",
                    "IV %", "Delta", "Gamma", "Theta", "Vega"
                ):
                    row[f"{prefix} {field}"] = None

        rows.append(row)

    return pd.DataFrame(rows), greek_available, greek_total


if "signal_log" not in st.session_state:
    st.session_state.signal_log = []


with st.sidebar:
    st.header("MS AI Settings")

    market_name = st.selectbox(
        "Market चुनें",
        list(INDEXES.keys())
    )

    st.markdown("**Trading Rules**")
    st.write(f"Stop Loss: {SL_POINTS} points")
    st.write(f"Target 1: +{TARGET1} points")
    st.write(f"Target 2: +{TARGET2} points")

    st.caption("केवल पेपर सिग्नल। कोई ऑर्डर नहीं लगेगा।")


try:
    with st.spinner("Sahi API से कनेक्ट हो रहा है..."):
        api = cached_api()

    st.success("Sahi API Connected Successfully!")

except Exception as exc:
    st.error(f"Sahi API connection error: {exc}")
    st.stop()


try:
    index_id = resolve_index(api, market_name)
    quote = get_quote(api, index_id)

    spot = money(quote.get("last_trade_price"))

    if spot is None:
        st.error("Index का live/last price नहीं मिला। Sahi API response जाँचें।")
        st.stop()

    st.subheader(f"{market_name} — ₹{spot:,.2f}")

    st.caption(
        f"Instrument ID: {index_id} | "
        f"Price समय: {quote.get('last_trade_time', 'N/A')}"
    )

except Exception as exc:
    st.error(f"Index data error: {exc}")
    st.stop()


st.divider()
st.subheader("1. Multi-Timeframe Trend Analysis")

frames = {}
trend_rows = []

for label, interval in TIMEFRAMES.items():
    try:
        df = get_candles(api, index_id, interval)

        frames[interval] = df

        trend, close = trend_from_df(df)

        trend_rows.append({
            "Timeframe": label,
            "Trend": trend,
            "Last Close": close
        })

    except Exception as exc:
        frames[interval] = pd.DataFrame()

        trend_rows.append({
            "Timeframe": label,
            "Trend": f"Error: {exc}",
            "Last Close": None
        })


st.dataframe(
    pd.DataFrame(trend_rows),
    use_container_width=True,
    hide_index=True
)


with st.expander("Charts देखें", expanded=True):
    for label, interval in TIMEFRAMES.items():
        show_chart(
            frames.get(interval, pd.DataFrame()),
            f"{market_name} — {label}"
        )


st.divider()
st.subheader("2. Option Chain + Greeks Availability Test")

try:
    expiries_response = api.get_option_expiries(index_id)

    expiries = (
        expiries_response.get("expiries", [])
        if isinstance(expiries_response, dict)
        else []
    )

    if not expiries:
        st.warning("इस Index के लिए expiry list नहीं मिली।")
        st.stop()

    expiry = st.selectbox("Expiry चुनें", expiries)

    if st.button("Load Option Chain + Greeks Test", type="primary"):
        with st.spinner("Option Chain लोड हो रही है..."):
            st.session_state["msai_chain"] = api.get_option_chain(
                index_id,
                expiry
            )

            st.session_state["msai_chain_expiry"] = expiry

    chain = st.session_state.get("msai_chain")

    if chain and st.session_state.get("msai_chain_expiry") == expiry:
        chain_df, greek_count, greek_total = option_table(
            chain,
            spot
        )

        if not chain_df.empty:
            st.dataframe(
                chain_df,
                use_container_width=True,
                hide_index=True
            )

            st.info(
                f"Greeks/IV fields उपलब्ध: "
                f"{greek_count} / {greek_total}. "
                "खाली/null fields का मतलब है कि Sahi analytics "
                "उस chain/leg के लिए उपलब्ध नहीं हो सकता।"
            )

            st.caption(
                "Premium रुपये में है। IV प्रतिशत में है। "
                "Greeks Sahi API से जैसे मिले हैं वैसे दिखाए गए हैं।"
            )

        else:
            st.warning("Option Chain में strike data नहीं मिला।")

    else:
        st.info(
            "पहले ऊपर का बटन दबाकर Option Chain और Greeks जाँचें।"
        )

except Exception as exc:
    st.error(f"Option Chain error: {exc}")


st.divider()
st.subheader("3. Paper Signal Engine")

st.warning(
    "यह शुरुआती multi-timeframe filter है। "
    "Greeks अभी केवल जाँच/डिस्प्ले के लिए हैं; "
    "Signal में शामिल नहीं हैं। पहले live market में data verify करना जरूरी है।"
)


if not market_is_open():
    st.info("Market बंद है। अगले trading session में live जाँच करें।")

else:
    trends = [
        trend_from_df(frames.get(tf, pd.DataFrame()))[0]
        for tf in ("1h", "30m", "15m", "5m")
    ]

    if all(x == "BULLISH" for x in trends):
        decision = "BUY CE"

    elif all(x == "BEARISH" for x in trends):
        decision = "BUY PE"

    else:
        decision = "NO TRADE"

    if decision == "NO TRADE":
        st.error(
            "NO TRADE — चारों timeframe एक दिशा में "
            "सहमत नहीं हैं या data कम है।"
        )

    else:
        st.success(f"Paper Signal: {decision}")

        st.write(f"Reference Index Price: ₹{spot:,.2f}")

        st.write(
            f"Option Premium पर SL: Entry − ₹{SL_POINTS}"
        )

        st.write(
            f"Target 1: Entry + ₹{TARGET1} | "
            f"Target 2: Entry + ₹{TARGET2}"
        )

        st.caption(
            "यह केवल index trend आधारित प्रारंभिक signal है, "
            "option premium entry नहीं। वास्तविक trade निर्णय न लें।"
        )

    if st.button("Save Paper Signal"):
        st.session_state.signal_log.append({
            "Time": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"),
            "Market": market_name,
            "Signal": decision,
            "Index Price": spot,
            "5m": trends[3],
            "15m": trends[2],
            "30m": trends[1],
            "1h": trends[0]
        })


if st.session_state.signal_log:
    st.divider()
    st.subheader("Paper Signal History")

    history = pd.DataFrame(st.session_state.signal_log)

    st.dataframe(
        history,
        use_container_width=True,
        hide_index=True
    )

    st.download_button(
        "Download CSV",
        history.to_csv(index=False).encode("utf-8"),
        "ms_ai_paper_signals.csv",
        "text/csv"
    )


st.caption(
    "MS AI | Market data only | No real orders | Educational testing dashboard"
)
