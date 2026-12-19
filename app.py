import streamlit as st
import pandas as pd
import plotly.graph_objects as go
import time
from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo
from sahiapi import SahiAPI
from streamlit_autorefresh import st_autorefresh

# ==========================================
# MS AI TRADING
# ==========================================

st.set_page_config(
    page_title="MS AI Trading",
    page_icon="📊",
    layout="wide"
)

IST = ZoneInfo("Asia/Kolkata")

INDEXES = {
    "NIFTY 50": 10854,
    "SENSEX": 736320
}

SL_POINTS = 10
TARGET_1 = 20
TARGET_2 = 30
REFRESH_SECONDS = 30

# ==========================================
# DASHBOARD DESIGN
# ==========================================

st.markdown("""
<style>
.block-container {
    padding-top: 1.5rem;
    padding-bottom: 2rem;
    max-width: 1250px;
}
[data-testid="stMetric"] {
    border: 1px solid rgba(128,128,128,0.25);
    border-radius: 14px;
    padding: 12px;
}
[data-testid="stExpander"] {
    border-radius: 12px;
}
.stButton button {
    border-radius: 10px;
}
.signal-box {
    padding: 20px;
    border-radius: 15px;
    text-align: center;
    font-size: 28px;
    font-weight: bold;
}
</style>
""", unsafe_allow_html=True)

# ==========================================
# SESSION STATE
# ==========================================

defaults = {
    "selected_index": "NIFTY 50",
    "paper_trades": [],
    "signal_history": [],
    "flow_history": {},
    "last_signal": {},
    "daily_open": {},
    "last_trade_key": {}
}

for k, v in defaults.items():
    if k not in st.session_state:
        st.session_state[k] = v

# ==========================================
# TIME
# ==========================================

def now():
    return datetime.now(IST)


def today():
    return now().date().isoformat()


def market_open():
    n = now()
    return (
        n.weekday() < 5
        and dt_time(9, 15) <= n.time() < dt_time(15, 30)
    )


# ==========================================
# SAHI CONNECTION
# ==========================================

@st.cache_resource
def connect_sahi(key, secret):
    return SahiAPI.from_credentials(
        key_id=key,
        secret=secret
    )


def get_api():
    try:
        return connect_sahi(
            st.secrets["SAHI_API_KEY_ID"],
            st.secrets["SAHI_API_SECRET"]
        )
    except Exception as e:
        st.error(f"Sahi connection error: {e}")
        return None


# ==========================================
# DATA HELPERS
# ==========================================

def num(x):
    try:
        v = float(x)
        if pd.isna(v):
            return None
        return v
    except Exception:
        return None


def price(x):
    v = num(x)
    return v / 100 if v is not None else None


def fmt(x, digits=2):
    if x is None:
        return "N/A"
    return f"{x:,.{digits}f}"


def get_ltp(api, instrument_id):
    try:
        r = api.get_ltp(int(instrument_id))
        item = r.get("data", {}).get(
            str(instrument_id), {}
        )
        return price(item.get("last_trade_price"))
    except Exception:
        return None


def get_open(api, instrument_id):
    key = f"{instrument_id}_{today()}"

    if key in st.session_state.daily_open:
        return st.session_state.daily_open[key]

    try:
        r = api.get_quotes(int(instrument_id))
        q = r.get("data", {}).get(
            str(instrument_id), {}
        )

        for field in ["open_price", "day_open", "open"]:
            v = price(q.get(field))

            if v is not None and v > 0:
                st.session_state.daily_open[key] = v
                return v

    except Exception:
        pass

    return None


# ==========================================
# OPTION CHAIN
# ==========================================

def normalize_leg(leg):
    if not isinstance(leg, dict):
        return None

    g = leg.get("greeks") or {}

    return {
        "id": leg.get("instrument_id"),
        "ltp": price(leg.get("last_trade_price")),
        "prev_close": price(leg.get("prev_close_price")),
        "volume": num(leg.get("volume_today")),
        "oi": num(leg.get("open_interest")),
        "prev_oi": num(leg.get("prev_open_interest")),
        "iv": num(leg.get("implied_volatility")),
        "delta": num(g.get("delta")),
        "gamma": num(g.get("gamma")),
        "theta": num(g.get("theta")),
        "vega": num(g.get("vega")),
        "bid": price(leg.get("top_bid_price")),
        "ask": price(leg.get("top_ask_price"))
    }


def get_chain(api, instrument_id):
    r = api.get_option_chain(
        underlying_id=int(instrument_id),
        expiry=None
    )

    rows = []

    for item in r.get("strikes", []):
        strike = price(item.get("strike"))

        if strike is None:
            continue

        rows.append({
            "strike": strike,
            "CE": normalize_leg(item.get("ce")),
            "PE": normalize_leg(item.get("pe"))
        })

    spot = price(r.get("last_price"))

    if spot is None:
        spot = get_ltp(api, instrument_id)

    return rows, spot


def select_11(rows, spot):
    if not rows or spot is None:
        return []

    rows = sorted(rows, key=lambda r: r["strike"])

    i = min(
        range(len(rows)),
        key=lambda j: abs(rows[j]["strike"] - spot)
    )

    if i < 5 or i + 5 >= len(rows):
        return []

    return rows[i-5:i+6]


def oi_change(leg):
    if not leg:
        return None

    a = leg.get("oi")
    b = leg.get("prev_oi")

    if a is None or b is None:
        return None

    return a - b


def calculate_pcr(rows):
    ce = 0
    pe = 0
    count = 0

    for row in rows:
        c = row["CE"] or {}
        p = row["PE"] or {}

        if c.get("oi") is None or p.get("oi") is None:
            continue

        ce += c["oi"]
        pe += p["oi"]
        count += 1

    if count == 0 or ce == 0:
        return None

    return pe / ce


# ==========================================
# CANDLE DATA
# ==========================================

def get_candles(api, instrument_id, frame):
    try:
        end = int(time.time() * 1000)
        start = end - 12 * 86400000

        candles = api.get_candle_history(
            int(instrument_id),
            frame,
            start,
            end
        )

        if not candles:
            return pd.DataFrame()

        df = pd.DataFrame(
            candles,
            columns=[
                "timestamp", "open", "high",
                "low", "close", "volume"
            ]
        )

        for col in ["open", "high", "low", "close"]:
            df[col] = pd.to_numeric(
                df[col], errors="coerce"
            ) / 100

        df["volume"] = pd.to_numeric(
            df["volume"], errors="coerce"
        )

        df["timestamp"] = pd.to_datetime(
            df["timestamp"],
            unit="ms",
            utc=True
        ).dt.tz_convert(IST)

        return (
            df.dropna(subset=["open", "close"])
            .sort_values("timestamp")
            .drop_duplicates("timestamp")
            .reset_index(drop=True)
        )

    except Exception:
        return pd.DataFrame()


def completed(df, minutes):
    if df.empty:
        return df

    return df[
        df["timestamp"] + pd.Timedelta(minutes=minutes)
        <= pd.Timestamp(now())
    ].copy()


def direction(df):
    if len(df) < 2:
        return "UNKNOWN"

    a = df.iloc[-1]
    b = df.iloc[-2]

    if a["close"] > a["open"] and a["close"] > b["close"]:
        return "BULLISH"

    if a["close"] < a["open"] and a["close"] < b["close"]:
        return "BEARISH"

    return "NEUTRAL"


def make_4h(df):
    if df.empty:
        return df

    out = []
    d = df.copy()

    d["day"] = d["timestamp"].dt.date
    d["minute"] = (
        d["timestamp"].dt.hour * 60
        + d["timestamp"].dt.minute
    )

    d = d[d["minute"] >= 555].copy()
    d["block"] = (d["minute"] - 555) // 240

    for (day, block), g in d.groupby(["day", "block"]):
        g = g.sort_values("timestamp")

        start = pd.Timestamp(
            datetime.combine(day, dt_time(9, 15)),
            tz=IST
        ) + pd.Timedelta(minutes=int(block) * 240)

        if start + pd.Timedelta(hours=4) > pd.Timestamp(now()):
            continue

        if len(g) < 4:
            continue

        out.append({
            "timestamp": start,
            "open": g.iloc[0]["open"],
            "high": g["high"].max(),
            "low": g["low"].min(),
            "close": g.iloc[-1]["close"],
            "volume": g["volume"].sum()
        })

    return pd.DataFrame(out)


# ==========================================
# ESTIMATED ATM FLOW
# ==========================================

def update_flow(name, atm):
    ts = now().timestamp()
    key = f"{name}_{today()}"

    history = st.session_state.flow_history.get(key, [])

    sample = {"time": ts}

    for side in ["CE", "PE"]:
        leg = atm.get(side) or {}

        sample[side] = {
            "id": leg.get("id"),
            "ltp": leg.get("ltp"),
            "volume": leg.get("volume"),
            "oi": leg.get("oi")
        }

    history.append(sample)

    history = [
        x for x in history
        if ts - x["time"] <= 1100
    ]

    st.session_state.flow_history[key] = history

    result = {}

    for minutes in [5, 15]:
        old = [
            x for x in history
            if ts - x["time"] >= minutes * 60
        ]

        if not old:
            result[minutes] = "COLLECTING"
            continue

        base = old[-1]
        changes = {}

        for side in ["CE", "PE"]:
            a = base[side]
            b = sample[side]

            if (
                not a.get("id")
                or a.get("id") != b.get("id")
                or a.get("ltp") is None
                or b.get("ltp") is None
                or a.get("volume") is None
                or b.get("volume") is None
            ):
                continue

            volume_change = b["volume"] - a["volume"]

            if volume_change <= 0:
                continue

            changes[side] = b["ltp"] - a["ltp"]

        if len(changes) != 2:
            result[minutes] = "UNCONFIRMED"

        elif changes["CE"] > 0 and changes["PE"] < 0:
            result[minutes] = "BULLISH"

        elif changes["PE"] > 0 and changes["CE"] < 0:
            result[minutes] = "BEARISH"

        else:
            result[minutes] = "NEUTRAL"

    return result


# ==========================================
# GREEKS AND CHAIN ANALYSIS
# ==========================================

def analyze(rows, atm, trend5, trend15, flow):
    result = {
        "signal": "WAIT",
        "reason": "Confirmation pending"
    }

    ce = atm.get("CE") or {}
    pe = atm.get("PE") or {}

    required = ["delta", "gamma", "theta", "vega", "iv"]

    for leg in [ce, pe]:
        if any(leg.get(k) is None for k in required):
            result["reason"] = "Greeks data incomplete"
            return result

    if not rows or len(rows) != 11:
        result["reason"] = "11-strike data incomplete"
        return result

    if not (
        ce["delta"] > 0
        and pe["delta"] < 0
        and ce["gamma"] > 0
        and pe["gamma"] > 0
        and ce["iv"] > 0
        and pe["iv"] > 0
    ):
        result["reason"] = "Greeks validation failed"
        return result

    if not market_open():
        result["reason"] = "Market closed"
        return result

    if (
        trend5 == "BULLISH"
        and trend15 == "BULLISH"
        and flow.get(5) == "BULLISH"
        and flow.get(15) == "BULLISH"
    ):
        result["signal"] = "BUY CE"
        result["reason"] = "5m and 15m bullish; estimated flow aligned"

    elif (
        trend5 == "BEARISH"
        and trend15 == "BEARISH"
        and flow.get(5) == "BEARISH"
        and flow.get(15) == "BEARISH"
    ):
        result["signal"] = "BUY PE"
        result["reason"] = "5m and 15m bearish; estimated flow aligned"

    else:
        result["reason"] = "Trend and estimated flow not aligned"

    return result


# ==========================================
# OPTION CHAIN TABLE
# ==========================================

def chain_table(rows):
    data = []

    for row in rows:
        c = row["CE"] or {}
        p = row["PE"] or {}

        data.append({
            "CE OI": c.get("oi"),
            "CE OI Chg": oi_change(c),
            "CE Vol": c.get("volume"),
            "CE LTP": c.get("ltp"),
            "CE IV": c.get("iv"),
            "CE Delta": c.get("delta"),
            "CE Gamma": c.get("gamma"),
            "CE Theta": c.get("theta"),
            "CE Vega": c.get("vega"),
            "STRIKE": row["strike"],
            "PE Delta": p.get("delta"),
            "PE Gamma": p.get("gamma"),
            "PE Theta": p.get("theta"),
            "PE Vega": p.get("vega"),
            "PE IV": p.get("iv"),
            "PE LTP": p.get("ltp"),
            "PE Vol": p.get("volume"),
            "PE OI Chg": oi_change(p),
            "PE OI": p.get("oi")
        })

    return pd.DataFrame(data)


# ==========================================
# CHART
# ==========================================

def show_chart(name, frame, df):
    if df.empty:
        st.info(f"{frame} chart unavailable.")
        return

    fig = go.Figure()

    fig.add_trace(go.Candlestick(
        x=df["timestamp"],
        open=df["open"],
        high=df["high"],
        low=df["low"],
        close=df["close"],
        increasing_line_color="#16a085",
        decreasing_line_color="#e74c3c",
        name="Candles"
    ))

    fig.update_layout(
        title=f"{name} | {frame}",
        height=460,
        dragmode="pan",
        hovermode="x unified",
        xaxis_rangeslider_visible=False,
        uirevision=f"{name}_{frame}",
        margin=dict(l=5, r=5, t=40, b=5)
    )

    st.plotly_chart(
        fig,
        use_container_width=True,
        key=f"chart_{name}_{frame}",
        config={
            "scrollZoom": True,
            "displayModeBar": True
        }
    )


# ==========================================
# ZERO HERO SCANNER
# ==========================================

def zero_hero(rows, spot):
    output = []

    for row in rows:
        for side in ["CE", "PE"]:
            leg = row[side] or {}

            otm = (
                row["strike"] > spot
                if side == "CE"
                else row["strike"] < spot
            )

            if not otm:
                continue

            fields = [
                "delta", "gamma", "theta",
                "vega", "iv", "ltp", "volume", "oi"
            ]

            if any(leg.get(k) is None for k in fields):
                continue

            score = 0

            if leg["volume"] > 0:
                score += 1
            if leg["oi"] > 0:
                score += 1
            if leg["gamma"] > 0:
                score += 1
            if leg["iv"] > 0:
                score += 1
            if abs(leg["delta"]) < 0.35:
                score += 1
            if abs(leg["theta"]) < 0.25:
                score += 1

            if score >= 5:
                output.append({
                    "Strike": row["strike"],
                    "Side": side,
                    "LTP": leg["ltp"],
                    "Delta": leg["delta"],
                    "Gamma": leg["gamma"],
                    "Theta": leg["theta"],
                    "Vega": leg["vega"],
                    "IV": leg["iv"],
                    "Volume": leg["volume"],
                    "OI": leg["oi"],
                    "Score": score
                })

    return pd.DataFrame(output)


# ==========================================
# PAPER TRADING
# ==========================================

def create_paper_trade(name, signal, atm):
    side = "CE" if signal == "BUY CE" else "PE"
    leg = atm.get(side) or {}

    instrument_id = leg.get("id")
    entry = leg.get("ltp")

    if not instrument_id or entry is None or entry <= SL_POINTS:
        return

    key = (name, signal, instrument_id, today())

    if st.session_state.last_trade_key.get(name) == key:
        return

    st.session_state.paper_trades.append({
        "Index": name,
        "Signal": signal,
        "Instrument": int(instrument_id),
        "Entry": entry,
        "LTP": entry,
        "SL": entry - SL_POINTS,
        "Target 1": entry + TARGET_1,
        "Target 2": entry + TARGET_2,
        "Status": "OPEN",
        "Exit": None,
        "PnL points": 0,
        "Time": now().strftime("%d-%m-%Y %H:%M:%S")
    })

    st.session_state.last_trade_key[name] = key


def update_paper_trades(api):
    for trade in st.session_state.paper_trades:
        if trade["Status"] != "OPEN":
            continue

        ltp = get_ltp(api, trade["Instrument"])

        if ltp is None:
            continue

        trade["LTP"] = ltp

        if ltp <= trade["SL"]:
            trade["Status"] = "STOP LOSS"

        elif ltp >= trade["Target 2"]:
            trade["Status"] = "TARGET 2"

        elif ltp >= trade["Target 1"]:
            trade["Status"] = "TARGET 1"

        if trade["Status"] != "OPEN":
            trade["Exit"] = ltp
            trade["PnL points"] = round(
                ltp - trade["Entry"], 2
            )


# ==========================================
# MAIN DASHBOARD
# ==========================================

st.title("📊 MS AI Trading")
st.caption("Smart Options Scanner | Manual Trading Only")

name = st.radio(
    "Select Index",
    ["NIFTY 50", "SENSEX"],
    horizontal=True,
    key="selected_index"
)

instrument_id = INDEXES[name]

if market_open():
    st.success("🟢 Market Session Open")
else:
    st.info("Market Closed — BUY signals disabled")

st.caption(
    f"Updated: {now().strftime('%d-%m-%Y %H:%M:%S')} IST"
)

api = get_api()

if api is None:
    st.stop()

st_autorefresh(
    interval=REFRESH_SECONDS * 1000,
    key="ms_ai_refresh"
)

update_paper_trades(api)

# ==========================================
# SELECTED INDEX DATA
# ==========================================

try:
    rows, spot = get_chain(api, instrument_id)
except Exception as e:
    st.error(f"Option chain error: {e}")
    st.stop()

if spot is None or not rows:
    st.warning("Market data unavailable.")
    st.stop()

selected = select_11(rows, spot)

if not selected:
    st.warning("Complete 11-strike data unavailable.")
    st.stop()

atm = min(
    selected,
    key=lambda r: abs(r["strike"] - spot)
)

opening = get_open(api, instrument_id)

change = (
    spot - opening
    if opening is not None
    else None
)

pcr = calculate_pcr(selected)

st.subheader(f"{name} Overview")

a, b, c = st.columns(3)

a.metric("Live Spot", fmt(spot))
b.metric("Change from Open", fmt(change))
c.metric("11 Strike PCR", fmt(pcr))

# ==========================================
# TIMEFRAME ANALYSIS
# ==========================================

df5 = get_candles(api, instrument_id, "5m")
time.sleep(0.55)

df15 = get_candles(api, instrument_id, "15m")
time.sleep(0.55)

df1h = get_candles(api, instrument_id, "1h")

df4h = make_4h(df1h)

trend5 = direction(completed(df5, 5))
trend15 = direction(completed(df15, 15))
trend1h = direction(completed(df1h, 60))
trend4h = direction(df4h)

flow = update_flow(name, atm)

# ==========================================
# MAIN SIGNAL
# ==========================================

analysis = analyze(
    selected,
    atm,
    trend5,
    trend15,
    flow
)

signal = analysis["signal"]

st.divider()
st.subheader("🎯 Current Signal")

if signal == "BUY CE":
    st.success("🟢 BUY CE — Paper setup")
elif signal == "BUY PE":
    st.error("🔴 BUY PE — Paper setup")
else:
    st.warning("🟡 WAIT / NO TRADE")

st.caption(analysis["reason"])

a, b = st.columns(2)

a.metric("5m Entry", trend5)
b.metric("15m Confirmation", trend15)

a, b = st.columns(2)

a.metric("1h Trend", trend1h)
b.metric("4h Trend", trend4h)

st.caption("1h and 4h are supplementary trend indicators.")

if signal == "BUY CE" and (
    trend1h == "BEARISH" or trend4h == "BEARISH"
):
    st.warning("Higher timeframe bearish warning.")

if signal == "BUY PE" and (
    trend1h == "BULLISH" or trend4h == "BULLISH"
):
    st.warning("Higher timeframe bullish warning.")

# ==========================================
# ATM FLOW
# ==========================================

with st.expander("📈 ATM Estimated Flow", expanded=True):
    a, b = st.columns(2)

    a.metric("5m Flow", flow.get(5, "WAIT"))
    b.metric("15m Flow", flow.get(15, "WAIT"))

    st.caption(
        "Estimated from sampled premium and volume changes. "
        "Not actual buy/sell order flow. "
        "Initial 15 minutes require data collection."
    )

# ==========================================
# GREEKS
# ==========================================

with st.expander("🧮 ATM Greeks Analysis", expanded=True):
    ce = atm.get("CE") or {}
    pe = atm.get("PE") or {}

    st.write(f"**ATM Strike: {atm['strike']}**")

    greek_df = pd.DataFrame([
        {
            "Greek": g.upper(),
            "CE": ce.get(g),
            "PE": pe.get(g)
        }
        for g in ["delta", "gamma", "theta", "vega", "iv"]
    ])

    st.dataframe(
        greek_df,
        hide_index=True,
        use_container_width=True
    )

    a, b = st.columns(2)

    a.metric("CE Premium", fmt(ce.get("ltp")))
    b.metric("PE Premium", fmt(pe.get("ltp")))

# ==========================================
# PAPER SIGNAL RECORD
# ==========================================

if signal in ["BUY CE", "BUY PE"] and market_open():
    key = (
        signal,
        atm["strike"],
        today()
    )

    if st.session_state.last_signal.get(name) != key:
        create_paper_trade(name, signal, atm)

        st.session_state.last_signal[name] = key

        st.session_state.signal_history.append({
            "Time": now().strftime("%H:%M:%S"),
            "Index": name,
            "Signal": signal,
            "Spot": spot,
            "ATM": atm["strike"],
            "5m": trend5,
            "15m": trend15
        })

# ==========================================
# OPTION CHAIN
# ==========================================

with st.expander("📋 11 Strike Option Chain"):
    st.caption("5 Above ATM + ATM + 5 Below ATM")

    st.dataframe(
        chain_table(selected),
        hide_index=True,
        use_container_width=True
    )

# ==========================================
# ZERO HERO
# ==========================================

with st.expander("⚡ Zero Hero Scanner"):
    z = zero_hero(selected, spot)

    if z.empty:
        st.info("No qualifying candidates.")
    else:
        st.dataframe(
            z,
            hide_index=True,
            use_container_width=True
        )

    st.caption(
        "High-risk OTM candidates only. "
        "Scanner score is not a probability of profit."
    )

# ==========================================
# CHARTS
# ==========================================

with st.expander("📊 Candlestick Charts"):
    frame = st.radio(
        "Chart Timeframe",
        ["5m", "15m", "1h", "4h"],
        horizontal=True,
        key=f"frame_{name}"
    )

    chart_data = {
        "5m": df5,
        "15m": df15,
        "1h": df1h,
        "4h": df4h
    }

    show_chart(name, frame, chart_data[frame])

# ==========================================
# PAPER TRADE HISTORY
# ==========================================

st.divider()
st.subheader("🧾 Paper Trading")

trades = st.session_state.paper_trades

if trades:
    df = pd.DataFrame(trades)

    st.dataframe(
        df,
        hide_index=True,
        use_container_width=True
    )

    closed = [
        t for t in trades
        if t["Status"] != "OPEN"
    ]

    pnl = sum(t["PnL points"] for t in closed)

    a, b, c = st.columns(3)

    a.metric("Total Trades", len(trades))
    b.metric("Open", sum(
        t["Status"] == "OPEN" for t in trades
    ))
    c.metric("Closed P&L Points", fmt(pnl))

    st.download_button(
        "Download Paper History",
        df.to_csv(index=False),
        file_name="ms_ai_paper.csv",
        mime="text/csv"
    )

else:
    st.info("No paper trades yet.")

with st.expander("📜 Signal History"):
    if st.session_state.signal_history:
        st.dataframe(
            pd.DataFrame(st.session_state.signal_history),
            hide_index=True,
            use_container_width=True
        )
    else:
        st.info("No signals recorded.")

st.caption(
    "MS AI | Analysis and paper tracking only. "
    "No automatic real orders. "
    "Signals are experimental and not guaranteed."
)
