
import streamlit as st
import pandas as pd
import plotly.graph_objects as go
import time
from datetime import datetime, date, time as dt_time, timedelta
from zoneinfo import ZoneInfo
from sahiapi import SahiAPI
from streamlit_autorefresh import st_autorefresh

# =========================================================
# CONFIG
# =========================================================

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

# =========================================================
# SESSION STATE
# =========================================================

DEFAULTS = {
    "daily_open": {},
    "open_date": {},
    "paper_trades": [],
    "signal_history": [],
    "last_signal_key": {},
    "last_chain_data": {},
    "last_refresh": None
}

for key, value in DEFAULTS.items():
    if key not in st.session_state:
        st.session_state[key] = value

# =========================================================
# TIME
# =========================================================

def now_ist():
    return datetime.now(IST)


def market_open():
    now = now_ist()

    if now.weekday() >= 5:
        return False

    return dt_time(9, 15) <= now.time() <= dt_time(15, 30)


def today_string():
    return now_ist().date().isoformat()


# =========================================================
# SAHI CONNECTION
# =========================================================

@st.cache_resource
def connect_sahi(key_id, secret):
    return SahiAPI.from_credentials(
        key_id=key_id,
        secret=secret
    )


def get_api():
    try:
        key_id = st.secrets["SAHI_API_KEY_ID"]
        secret = st.secrets["SAHI_API_SECRET"]

        return connect_sahi(key_id, secret)

    except Exception as e:
        st.error(f"Sahi API connection error: {e}")
        return None


# =========================================================
# DATA HELPERS
# =========================================================

def number(value):
    try:
        if value is None:
            return None

        result = float(value)

        if pd.isna(result):
            return None

        return result

    except Exception:
        return None


def rupees(value):
    value = number(value)

    if value is None:
        return None

    return value / 100


def safe_div(a, b):
    if b in (None, 0):
        return None

    return a / b


def get_quote(api, instrument_id):
    try:
        response = api.get_quotes(int(instrument_id))
        return response.get("data", {}).get(str(instrument_id), {})
    except Exception:
        return {}


def get_ltp(api, instrument_id):
    try:
        response = api.get_ltp(int(instrument_id))
        item = response.get("data", {}).get(str(instrument_id))

        if not item:
            return None

        return rupees(item.get("last_trade_price"))

    except Exception:
        return None


# =========================================================
# DAILY OPEN PRICE
# =========================================================

def get_daily_open(api, name, instrument_id):
    today = today_string()

    # Opening price once captured, remains fixed for the day.
    if (
        st.session_state.open_date.get(name) == today
        and st.session_state.daily_open.get(name) is not None
    ):
        return st.session_state.daily_open[name]

    quote = get_quote(api, instrument_id)

    # Only accept explicit day-opening fields.
    opening = None

    for field in ("open_price", "day_open", "open"):
        value = rupees(quote.get(field))

        if value is not None and value > 0:
            opening = value
            break

    if opening is not None:
        st.session_state.daily_open[name] = opening
        st.session_state.open_date[name] = today

    return opening


# =========================================================
# OPTION EXPIRY AND CHAIN
# =========================================================

def get_expiries(api, instrument_id):
    response = api.get_option_expiries(
        underlying_id=int(instrument_id)
    )

    return response.get("expiries", [])


def get_option_chain(api, instrument_id, expiry):
    response = api.get_option_chain(
        underlying_id=int(instrument_id),
        expiry=expiry
    )

    return response


# =========================================================
# NORMALIZE OPTION CHAIN
# =========================================================

def normalize_leg(leg):
    if not isinstance(leg, dict):
        return None

    greeks = leg.get("greeks") or {}

    return {
        "instrument_id": leg.get("instrument_id"),

        "ltp": rupees(
            leg.get("last_trade_price")
        ),

        "previous_close": rupees(
            leg.get("prev_close_price")
        ),

        "volume": number(
            leg.get("volume_today")
        ),

        "oi": number(
            leg.get("open_interest")
        ),

        "previous_oi": number(
            leg.get("prev_open_interest")
        ),

        "iv": number(
            leg.get("implied_volatility")
        ),

        "bid": rupees(
            leg.get("top_bid_price")
        ),

        "ask": rupees(
            leg.get("top_ask_price")
        ),

        "bid_qty": number(
            leg.get("top_bid_qty")
        ),

        "ask_qty": number(
            leg.get("top_ask_qty")
        ),

        "delta": number(greeks.get("delta")),
        "gamma": number(greeks.get("gamma")),
        "theta": number(greeks.get("theta")),
        "vega": number(greeks.get("vega"))
    }


def normalize_chain(chain_response):
    rows = []

    for item in chain_response.get("strikes", []):
        strike = rupees(item.get("strike"))

        if strike is None:
            continue

        ce = normalize_leg(item.get("ce"))
        pe = normalize_leg(item.get("pe"))

        rows.append({
            "Strike": strike,
            "CE": ce,
            "PE": pe
        })

    return rows


# =========================================================
# SELECT 11 STRIKES
# 5 ABOVE ATM + ATM + 5 BELOW ATM
# =========================================================

def select_11_strikes(chain_rows, spot):
    if not chain_rows or spot is None:
        return []

    sorted_rows = sorted(
        chain_rows,
        key=lambda x: x["Strike"]
    )

    atm_index = min(
        range(len(sorted_rows)),
        key=lambda i: abs(
            sorted_rows[i]["Strike"] - spot
        )
    )

    start = max(0, atm_index - 5)
    end = min(len(sorted_rows), atm_index + 6)

    selected = sorted_rows[start:end]

    # Require all 11 strikes; don't silently create a smaller window.
    if len(selected) != 11:
        return []

    return selected


# =========================================================
# PCR
# =========================================================

def calculate_pcr(rows):
    ce_oi = 0
    pe_oi = 0

    for row in rows:
        ce = row["CE"]
        pe = row["PE"]

        if ce and ce["oi"] is not None:
            ce_oi += ce["oi"]

        if pe and pe["oi"] is not None:
            pe_oi += pe["oi"]

    return safe_div(pe_oi, ce_oi)


# =========================================================
# OPTION CHAIN TABLE
# =========================================================

def chain_table(rows):
    data = []

    for row in rows:
        ce = row["CE"] or {}
        pe = row["PE"] or {}

        data.append({
            "CE OI": ce.get("oi"),
            "CE OI Change": (
                ce.get("oi") - ce.get("previous_oi")
                if ce.get("oi") is not None
                and ce.get("previous_oi") is not None
                else None
            ),
            "CE Volume": ce.get("volume"),
            "CE LTP": ce.get("ltp"),
            "CE IV": ce.get("iv"),
            "CE Delta": ce.get("delta"),
            "CE Gamma": ce.get("gamma"),
            "CE Theta": ce.get("theta"),
            "CE Vega": ce.get("vega"),
            "CE Bid": ce.get("bid"),
            "CE Ask": ce.get("ask"),

            "STRIKE": row["Strike"],

            "PE Bid": pe.get("bid"),
            "PE Ask": pe.get("ask"),
            "PE Vega": pe.get("vega"),
            "PE Theta": pe.get("theta"),
            "PE Gamma": pe.get("gamma"),
            "PE Delta": pe.get("delta"),
            "PE IV": pe.get("iv"),
            "PE LTP": pe.get("ltp"),
            "PE Volume": pe.get("volume"),
            "PE OI Change": (
                pe.get("oi") - pe.get("previous_oi")
                if pe.get("oi") is not None
                and pe.get("previous_oi") is not None
                else None
            ),
            "PE OI": pe.get("oi")
        })

    return pd.DataFrame(data)


# =========================================================
# OPTION CHAIN ANALYSIS
# =========================================================

def analyze_chain(rows, spot, opening):
    result = {
        "signal": "WAIT",
        "reason": [],
        "ce_score": 0,
        "pe_score": 0,
        "bias": "NEUTRAL",
        "confidence": 0
    }

    if not rows:
        result["reason"].append(
            "11 strikes ka complete data available nahi hai."
        )
        return result

    if spot is None or opening is None:
        result["reason"].append(
            "Live spot ya official opening price missing hai."
        )
        return result

    # Opening direction must not be ignored.
    spot_change = spot - opening

    if spot_change > 0:
        result["ce_score"] += 2
    elif spot_change < 0:
        result["pe_score"] += 2
    else:
        result["reason"].append(
            "Spot opening price ke barabar hai."
        )

    ce_oi_change = 0
    pe_oi_change = 0
    ce_volume = 0
    pe_volume = 0

    ce_premium_change = 0
    pe_premium_change = 0

    ce_delta_values = []
    pe_delta_values = []

    missing_greeks = False
    valid_legs = 0

    for row in rows:
        ce = row["CE"]
        pe = row["PE"]

        for leg, side in ((ce, "CE"), (pe, "PE")):
            if not leg:
                continue

            if leg["oi"] is not None and leg["previous_oi"] is not None:
                change = leg["oi"] - leg["previous_oi"]

                if side == "CE":
                    ce_oi_change += change
                else:
                    pe_oi_change += change

            if leg["volume"] is not None:
                if side == "CE":
                    ce_volume += leg["volume"]
                else:
                    pe_volume += leg["volume"]

            if (
                leg["ltp"] is not None
                and leg["previous_close"] is not None
            ):
                change = leg["ltp"] - leg["previous_close"]

                if side == "CE":
                    ce_premium_change += change
                else:
                    pe_premium_change += change

            if leg["delta"] is None:
                missing_greeks = True
            else:
                valid_legs += 1

                if side == "CE":
                    ce_delta_values.append(leg["delta"])
                else:
                    pe_delta_values.append(leg["delta"])

    # OI and premium confirmation.
    if ce_oi_change > 0 and ce_premium_change > 0:
        result["ce_score"] += 2

    if pe_oi_change > 0 and pe_premium_change > 0:
        result["pe_score"] += 2

    # Relative volume participation.
    if ce_volume > pe_volume * 1.15:
        result["ce_score"] += 1

    elif pe_volume > ce_volume * 1.15:
        result["pe_score"] += 1

    # Delta confirmation.
    if ce_delta_values and sum(ce_delta_values) / len(ce_delta_values) > 0:
        result["ce_score"] += 1

    if pe_delta_values and sum(pe_delta_values) / len(pe_delta_values) < 0:
        result["pe_score"] += 1

    # OI bias.
    if pe_oi_change > ce_oi_change:
        result["bias"] = "BULLISH OI BIAS"

    elif ce_oi_change > pe_oi_change:
        result["bias"] = "BEARISH OI BIAS"

    else:
        result["bias"] = "NEUTRAL OI BIAS"

    result["oi_change_ce"] = ce_oi_change
    result["oi_change_pe"] = pe_oi_change
    result["volume_ce"] = ce_volume
    result["volume_pe"] = pe_volume
    result["premium_change_ce"] = ce_premium_change
    result["premium_change_pe"] = pe_premium_change
    result["missing_greeks"] = missing_greeks

    # Fail-safe: no signal if required data is missing.
    if missing_greeks:
        result["reason"].append(
            "Kuch contracts ke Delta missing hain. Signal WAIT."
        )
        return result

    if valid_legs < 10:
        result["reason"].append(
            "Greeks data bahut kam hai. Signal WAIT."
        )
        return result

    # Contradictory spot and option-chain direction.
    if spot_change > 0 and result["pe_score"] > result["ce_score"]:
        result["reason"].append(
            "Spot opening ke upar hai, lekin option data bearish hai."
        )
        return result

    if spot_change < 0 and result["ce_score"] > result["pe_score"]:
        result["reason"].append(
            "Spot opening ke neeche hai, lekin option data bullish hai."
        )
        return result

    difference = abs(
        result["ce_score"] - result["pe_score"]
    )

    if difference < 3:
        result["reason"].append(
            "CE aur PE score mein clear difference nahi hai."
        )
        return result

    if result["ce_score"] >= 5 and result["ce_score"] > result["pe_score"]:
        result["signal"] = "BUY CE"

    elif result["pe_score"] >= 5 and result["pe_score"] > result["ce_score"]:
        result["signal"] = "BUY PE"

    result["confidence"] = max(
        result["ce_score"],
        result["pe_score"]
    )

    if result["signal"] == "WAIT":
        result["reason"].append(
            "Setup clear nahi hai. Trade avoid karein."
        )

    return result


# =========================================================
# PAPER TRADE
# =========================================================

def create_paper_trade(name, signal, atm_row):
    side = "CE" if signal == "BUY CE" else "PE"

    leg = atm_row.get(side)

    if not leg:
        return

    instrument_id = leg.get("instrument_id")
    entry = leg.get("ltp")

    if not instrument_id or entry is None or entry <= 0:
        return

    trade_key = (
        name,
        signal,
        int(instrument_id),
        today_string()
    )

    if any(
        t.get("trade_key") == trade_key
        for t in st.session_state.paper_trades
    ):
        return

    st.session_state.paper_trades.append({
        "trade_key": trade_key,
        "index": name,
        "signal": signal,
        "instrument_id": int(instrument_id),
        "entry": entry,
        "ltp": entry,
        "sl": entry - SL_POINTS,
        "target1": entry + TARGET_1,
        "target2": entry + TARGET_2,
        "status": "OPEN",
        "exit": None,
        "pnl": 0,
        "time": now_ist().strftime("%Y-%m-%d %H:%M:%S")
    })


def update_paper_trades(api):
    active = [
        t for t in st.session_state.paper_trades
        if t["status"] == "OPEN"
    ]

    if not active:
        return

    instrument_ids = list({
        t["instrument_id"] for t in active
    })

    try:
        response = api.get_ltp(instrument_ids)
        market_data = response.get("data", {})
    except Exception:
        return

    for trade in active:
        item = market_data.get(str(trade["instrument_id"]))

        if not item:
            continue

        ltp = rupees(item.get("last_trade_price"))

        if ltp is None:
            continue

        trade["ltp"] = ltp

        if ltp <= trade["sl"]:
            trade["status"] = "STOP LOSS"
            trade["exit"] = ltp

        elif ltp >= trade["target2"]:
            trade["status"] = "TARGET 2"
            trade["exit"] = ltp

        elif ltp >= trade["target1"]:
            trade["status"] = "TARGET 1"
            trade["exit"] = ltp

        if trade["status"] != "OPEN":
            trade["pnl"] = round(
                trade["exit"] - trade["entry"], 2
            )


# =========================================================
# CHARTS - VISUAL ONLY
# =========================================================

def build_chart(api, name, instrument_id, frame):
    try:
        now_ms = int(time.time() * 1000)
        from_ms = now_ms - (8 * 24 * 60 * 60 * 1000)

        candles = api.get_candle_history(
            int(instrument_id),
            frame,
            from_ms,
            now_ms
        )

        if not candles:
            st.info(f"{name} {frame}: Candle data unavailable.")
            return

        df = pd.DataFrame(
            candles,
            columns=[
                "timestamp",
                "open",
                "high",
                "low",
                "close",
                "volume"
            ]
        )

        for col in ["open", "high", "low", "close"]:
            df[col] = df[col] / 100

        df["timestamp"] = pd.to_datetime(
            df["timestamp"],
            unit="ms",
            utc=True
        ).dt.tz_convert(IST)

        fig = go.Figure()

        fig.add_trace(go.Candlestick(
            x=df["timestamp"],
            open=df["open"],
            high=df["high"],
            low=df["low"],
            close=df["close"],
            name="Candles"
        ))

        fig.update_layout(
            title=f"{name} - {frame} Chart",
            height=480,
            dragmode="pan",
            hovermode="x unified",
            xaxis_rangeslider_visible=False,
            uirevision=f"{name}_{frame}",
            margin=dict(l=10, r=10, t=45, b=10)
        )

        st.plotly_chart(
            fig,
            use_container_width=True,
            key=f"chart_{name}_{frame}"
        )

    except Exception as e:
        st.warning(
            f"{name} {frame} chart error: {e}"
        )


# =========================================================
# MAIN DASHBOARD
# =========================================================

st.title("🚀 MS AI – AI Trading Dashboard")

st.caption(
    "Option Chain AI Scanner | Manual Trading Only | No Auto Orders"
)

st.warning(
    "MS AI sirf analysis aur paper tracking karta hai. "
    "Koi real order automatically place nahi hota."
)

api = get_api()

if api is None:
    st.stop()

# Refresh every 30 seconds.
st_autorefresh(
    interval=REFRESH_SECONDS * 1000,
    key="ms_ai_refresh"
)

st.caption(
    f"Last refresh: {now_ist().strftime('%d-%m-%Y %H:%M:%S')} IST"
)

if market_open():
    st.success("Market is OPEN")
else:
    st.info("Market is CLOSED — live trading signals disabled.")

# Update existing paper positions using actual option LTP.
update_paper_trades(api)

# =========================================================
# BOTH INDEX SCANNERS
# =========================================================

for name, instrument_id in INDEXES.items():

    st.divider()
    st.header(f"📊 {name} Scanner")

    opening = get_daily_open(
        api,
        name,
        instrument_id
    )

    try:
        chain_response = get_option_chain(
            api,
            instrument_id,
            None
        )

        rows = normalize_chain(chain_response)

        spot = rupees(
            chain_response.get("last_price")
        )

        if spot is None:
            spot = get_ltp(api, instrument_id)

    except Exception as e:
        st.error(f"{name} Option Chain error: {e}")
        continue

    if not rows:
        st.warning("Option Chain data unavailable.")
        continue

    # Full-chain PCR.
    full_pcr = calculate_pcr(rows)

    selected = select_11_strikes(
        rows,
        spot
    )

    if not selected:
        st.warning(
            "ATM ke aas-paas complete 11 strikes available nahi hain."
        )
        continue

    selected_pcr = calculate_pcr(selected)

    atm_row = min(
        selected,
        key=lambda x: abs(x["Strike"] - spot)
    )

    spot_change = (
        spot - opening
        if opening is not None
        else None
    )

    c1, c2, c3, c4 = st.columns(4)

    c1.metric(
        "Opening Spot",
        f"{opening:.2f}" if opening is not None else "Unavailable"
    )

    c2.metric(
        "Live Spot",
        f"{spot:.2f}" if spot is not None else "Unavailable"
    )

    c3.metric(
        "Change from Open",
        f"{spot_change:+.2f}" if spot_change is not None else "Unavailable"
    )

    c4.metric(
        "Full Chain PCR",
        f"{full_pcr:.2f}" if full_pcr is not None else "Unavailable"
    )

    st.write(
        f"**11 Strike PCR:** "
        f"{selected_pcr:.2f}"
        if selected_pcr is not None
        else "**11 Strike PCR:** Unavailable"
    )

    # Scanner only during market hours.
    analysis = analyze_chain(
        selected,
        spot,
        opening
    )

    if not market_open():
        signal = "WAIT"
        reason = "Market closed. Live BUY signal disabled."

    else:
        signal = analysis["signal"]
        reason = " ".join(analysis["reason"])

    if signal == "BUY CE":
        st.success("🟢 BUY CE")

    elif signal == "BUY PE":
        st.error("🔴 BUY PE")

    else:
        st.warning("🟡 WAIT / NO TRADE")

    st.write(f"**Reason:** {reason}")

    st.write(
        f"CE Score: {analysis['ce_score']} | "
        f"PE Score: {analysis['pe_score']} | "
        f"OI Bias: {analysis['bias']}"
    )

    # Store signal history and prevent repeated paper entries.
    signal_key = (
        name,
        signal,
        int(atm_row["CE"]["instrument_id"])
        if atm_row.get("CE") and atm_row["CE"].get("instrument_id")
        else 0,
        int(atm_row["PE"]["instrument_id"])
        if atm_row.get("PE") and atm_row["PE"].get("instrument_id")
        else 0,
        today_string()
    )

    if signal in ("BUY CE", "BUY PE") and market_open():

        if st.session_state.last_signal_key.get(name) != signal_key:

            create_paper_trade(
                name,
                signal,
                atm_row
            )

            st.session_state.last_signal_key[name] = signal_key

            st.session_state.signal_history.append({
                "Time": now_ist().strftime("%H:%M:%S"),
                "Index": name,
                "Signal": signal,
                "Spot": spot,
                "Opening": opening,
                "CE Score": analysis["ce_score"],
                "PE Score": analysis["pe_score"]
            })

    # Option chain table.
    st.subheader("11 Strike Option Chain")

    st.caption(
        "5 strikes above ATM + ATM + 5 strikes below ATM. "
        "Har strike par CE aur PE dono."
    )

    df = chain_table(selected)

    st.dataframe(
        df,
        use_container_width=True,
        hide_index=True
    )

    # Zero Hero / OTM scanner.
    st.subheader("Zero Hero Scanner")

    zero_rows = []

    for row in selected:
        for side in ("CE", "PE"):
            leg = row[side]

            if not leg:
                continue

            delta = leg["delta"]
            theta = leg["theta"]
            gamma = leg["gamma"]
            iv = leg["iv"]
            volume = leg["volume"]
            oi = leg["oi"]
            ltp = leg["ltp"]

            if any(
                x is None
                for x in [delta, theta, gamma, iv, volume, oi, ltp]
            ):
                continue

            # OTM condition relative to current spot.
            is_otm = (
                row["Strike"] > spot
                if side == "CE"
                else row["Strike"] < spot
            )

            if not is_otm:
                continue

            # Scanner highlights candidates only, not BUY signals.
            score = 0

            if volume > 0:
                score += 1

            if oi > 0:
                score += 1

            if gamma > 0:
                score += 1

            if iv > 0:
                score += 1

            if abs(delta) < 0.35:
                score += 1

            if abs(theta) < 0.25:
                score += 1

            if score >= 5:
                zero_rows.append({
                    "Strike": row["Strike"],
                    "Option": side,
                    "LTP": ltp,
                    "Delta": delta,
                    "Gamma": gamma,
                    "Theta": theta,
                    "IV": iv,
                    "Volume": volume,
                    "OI": oi,
                    "Scanner Score": score
                })

    if zero_rows:
        st.dataframe(
            pd.DataFrame(zero_rows),
            use_container_width=True,
            hide_index=True
        )
    else:
        st.info(
            "Abhi Zero Hero scanner mein strong candidate nahi mila."
        )

    # Charts are visual only; they do not affect signals.
    with st.expander(f"{name} Candlestick Charts"):
        for frame in ["30m", "15m", "5m", "3m"]:
            build_chart(
                api,
                name,
                instrument_id,
                frame
            )


# =========================================================
# PAPER TRADE HISTORY
# =========================================================

st.divider()
st.header("🧾 Paper Trading History")

trades = st.session_state.paper_trades

if trades:

    trade_df = pd.DataFrame(trades)

    st.dataframe(
        trade_df.drop(columns=["trade_key"], errors="ignore"),
        use_container_width=True,
        hide_index=True
    )

    closed = [
        t for t in trades
        if t["status"] != "OPEN"
    ]

    open_trades = [
        t for t in trades
        if t["status"] == "OPEN"
    ]

    total_pnl = sum(
        t["pnl"] for t in closed
    )

    wins = sum(
        1 for t in closed
        if t["pnl"] > 0
    )

    losses = sum(
        1 for t in closed
        if t["pnl"] <= 0
    )

    a, b, c, d = st.columns(4)

    a.metric("Total Trades", len(trades))
    b.metric("Open Trades", len(open_trades))
    c.metric("Winning Trades", wins)
    d.metric("Closed P&L", f"₹{total_pnl:.2f}")

    csv = trade_df.drop(
        columns=["trade_key"],
        errors="ignore"
    ).to_csv(index=False)

    st.download_button(
        "Download Paper Trade CSV",
        csv,
        file_name="ms_ai_paper_trades.csv",
        mime="text/csv"
    )

else:
    st.info("Abhi koi paper trade record nahi hai.")


# =========================================================
# SIGNAL HISTORY
# =========================================================

st.divider()
st.header("📈 Signal History")

if st.session_state.signal_history:

    st.dataframe(
        pd.DataFrame(st.session_state.signal_history),
        use_container_width=True,
        hide_index=True
    )

else:
    st.info("Abhi koi BUY signal history nahi hai.")


st.caption(
    "MS AI is an analysis dashboard, not a guaranteed prediction system. "
    "Always verify liquidity, option premium and risk before manual trading."
)
