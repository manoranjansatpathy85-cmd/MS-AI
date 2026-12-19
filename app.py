
import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import time
import os
from datetime import datetime, timedelta, time as dt_time
from zoneinfo import ZoneInfo
from sahiapi import SahiAPI
from streamlit_autorefresh import st_autorefresh

# =====================================================
# CONFIG
# =====================================================

IST = ZoneInfo("Asia/Kolkata")
SL_POINTS = 10
TARGET_1 = 20
TARGET_2 = 30
REFRESH_SECONDS = 30
PAPER_FILE = "ms_ai_paper_trades.csv"
OPEN_FILE = "ms_ai_daily_open.csv"

INDICES = {
    "NIFTY 50": 10854,
    "SENSEX": 736320
}

st.set_page_config(
    page_title="MS AI NSE Scanner",
    page_icon="🚀",
    layout="wide"
)

# =====================================================
# STATE
# =====================================================

def init_state():
    defaults = {
        "api": None,
        "paper_trades": [],
        "last_scan": {},
        "last_candle": {},
        "opening_prices": {},
        "signal_keys": set()
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value

init_state()

# =====================================================
# HELPERS
# =====================================================

def number(value, default=None):
    try:
        if value is None:
            return default
        value = float(value)
        if not np.isfinite(value):
            return default
        return value
    except (TypeError, ValueError):
        return default


def rupees(value):
    value = number(value)
    return value / 100 if value is not None else None


def extract_data(response):
    if isinstance(response, dict):
        return response.get("data", response)
    return response


def market_open():
    now = datetime.now(IST)
    return (
        now.weekday() < 5
        and dt_time(9, 15) <= now.time() <= dt_time(15, 30)
    )


def today_string():
    return datetime.now(IST).strftime("%Y-%m-%d")


def load_csv(path):
    try:
        if os.path.exists(path):
            return pd.read_csv(path)
    except Exception:
        pass
    return pd.DataFrame()


def save_csv(df, path):
    try:
        df.to_csv(path, index=False)
        return True
    except Exception as e:
        st.error(f"Save Error: {e}")
        return False


# =====================================================
# API
# =====================================================

def connect_api(key, secret):
    return SahiAPI.from_credentials(
        key_id=key,
        secret=secret
    )


def get_index_id(api, name):
    try:
        instruments = api.get_instruments()

        for item in instruments:
            company = str(
                item.get("company_name", "")
            ).upper().strip()

            if name == "NIFTY 50" and company == "NIFTY 50":
                return int(item["id"])

            if name == "SENSEX" and company in (
                "SENSEX", "BSE SENSEX"
            ):
                return int(item["id"])

    except Exception:
        pass

    return INDICES[name]


def get_quote(api, instrument_id):
    try:
        response = api.get_quotes(int(instrument_id))
        data = extract_data(response)

        if isinstance(data, dict):
            return data.get(
                str(instrument_id),
                data.get(instrument_id, data)
            )
    except Exception as e:
        st.warning(f"Quote Error: {e}")

    return {}


def get_spot(api, instrument_id):
    try:
        response = api.get_ltp(int(instrument_id))
        data = extract_data(response)

        item = data.get(
            str(instrument_id),
            data.get(instrument_id)
        )

        if isinstance(item, dict):
            return rupees(item.get("last_trade_price"))

        if isinstance(item, (int, float)):
            return rupees(item)

    except Exception:
        pass

    return None


# =====================================================
# DAILY OPENING PRICE
# =====================================================

def get_daily_open(api, name, instrument_id):
    date = today_string()

    saved = load_csv(OPEN_FILE)

    if not saved.empty:
        match = saved[
            (saved["Date"] == date)
            & (saved["Index"] == name)
        ]

        if not match.empty:
            return number(match.iloc[0]["Opening"])

    quote = get_quote(api, instrument_id)

    # Sahi quote opening field
    opening = None

    for key in ("open", "open_price", "day_open"):
        opening = rupees(quote.get(key))
        if opening is not None and opening > 0:
            break

    if opening is None:
        return None

    new_row = pd.DataFrame([{
        "Date": date,
        "Index": name,
        "Opening": opening
    }])

    saved = pd.concat(
        [saved, new_row],
        ignore_index=True
    )

    saved = saved.drop_duplicates(
        ["Date", "Index"],
        keep="last"
    )

    save_csv(saved, OPEN_FILE)

    return opening


# =====================================================
# OPTION EXPIRIES AND CHAIN
# =====================================================

def get_expiries(api, instrument_id):
    try:
        response = api.get_option_expiries(
            underlying_id=int(instrument_id)
        )

        return response.get("expiries", [])

    except Exception as e:
        st.error(f"Expiry Error: {e}")
        return []


def get_option_chain(api, instrument_id, expiry):
    try:
        response = api.get_option_chain(
            underlying_id=int(instrument_id),
            expiry=expiry
        )

        return response.get("strikes", [])

    except Exception as e:
        st.error(f"Option Chain Error: {e}")
        return []


# =====================================================
# OPTION LEG DATA
# =====================================================

def leg_data(leg):
    if not isinstance(leg, dict):
        leg = {}

    greeks = leg.get("greeks") or {}

    if not isinstance(greeks, dict):
        greeks = {}

    oi = number(leg.get("open_interest"), 0)
    previous_oi = number(
        leg.get("prev_open_interest"),
        oi
    )

    bid = leg.get("bid") or {}
    ask = leg.get("ask") or {}

    if not isinstance(bid, dict):
        bid = {}
    if not isinstance(ask, dict):
        ask = {}

    return {
        "LTP": rupees(leg.get("last_trade_price")),
        "Volume": number(leg.get("volume_today"), 0),
        "OI": oi,
        "Previous OI": previous_oi,
        "OI Change": oi - previous_oi,
        "IV": number(leg.get("implied_volatility")),
        "Bid": rupees(bid.get("price")),
        "Ask": rupees(ask.get("price")),
        "Bid Qty": number(bid.get("quantity")),
        "Ask Qty": number(ask.get("quantity")),
        "Delta": number(greeks.get("delta")),
        "Gamma": number(greeks.get("gamma")),
        "Theta": number(greeks.get("theta")),
        "Vega": number(greeks.get("vega"))
    }


# =====================================================
# BUILD OPTION CHAIN TABLE
# =====================================================

def build_chain(chain):
    rows = []

    for item in chain:
        strike = number(item.get("strike"))

        if strike is None:
            continue

        ce = leg_data(item.get("ce"))
        pe = leg_data(item.get("pe"))

        row = {"Strike": strike / 100}

        for key, value in ce.items():
            row["CE " + key] = value

        for key, value in pe.items():
            row["PE " + key] = value

        rows.append(row)

    return pd.DataFrame(rows)


# =====================================================
# ATM + 5 ABOVE + 5 BELOW
# =====================================================

def select_11_strikes(chain_df, opening):
    if chain_df.empty or opening is None:
        return pd.DataFrame()

    strikes = sorted(
        chain_df["Strike"].dropna().unique()
    )

    if not strikes:
        return pd.DataFrame()

    atm = min(
        strikes,
        key=lambda x: abs(x - opening)
    )

    index = strikes.index(atm)

    selected = strikes[
        max(0, index - 5):
        min(len(strikes), index + 6)
    ]

    return chain_df[
        chain_df["Strike"].isin(selected)
    ].copy().sort_values("Strike")


# =====================================================
# PCR
# =====================================================

def calculate_pcr(df):
    if df.empty:
        return None

    ce = df["CE OI"].fillna(0).sum()
    pe = df["PE OI"].fillna(0).sum()

    if ce <= 0:
        return None

    return pe / ce


def calculate_oi_bias(df):
    if df.empty:
        return "N/A"

    ce = df["CE OI Change"].fillna(0).sum()
    pe = df["PE OI Change"].fillna(0).sum()

    if pe > ce:
        return "BULLISH"

    if ce > pe:
        return "BEARISH"

    return "NEUTRAL"


# =====================================================
# OPTION CHAIN ANALYSIS
# =====================================================

def get_oi_interpretation(oi_change, premium_change):
    if oi_change is None or premium_change is None:
        return "INSUFFICIENT DATA"

    if oi_change > 0 and premium_change > 0:
        return "LONG BUILDUP"

    if oi_change > 0 and premium_change < 0:
        return "WRITING / SHORT BUILDUP"

    if oi_change < 0 and premium_change > 0:
        return "SHORT COVERING"

    if oi_change < 0 and premium_change < 0:
        return "LONG UNWINDING"

    return "NEUTRAL"


def get_support_resistance(df):
    if df.empty:
        return None, None

    ce = df[["Strike", "CE OI"]].dropna()
    pe = df[["Strike", "PE OI"]].dropna()

    resistance = (
        ce.loc[ce["CE OI"].idxmax(), "Strike"]
        if not ce.empty else None
    )

    support = (
        pe.loc[pe["PE OI"].idxmax(), "Strike"]
        if not pe.empty else None
    )

    return support, resistance


# =====================================================
# OPTION PREMIUM HISTORY
# =====================================================

def update_premium_history(index_name, df):
    key = "premium_" + index_name

    history = st.session_state.get(key, {})

    for _, row in df.iterrows():
        strike = row["Strike"]

        for side in ("CE", "PE"):
            premium = number(row.get(f"{side} LTP"))

            if premium is None:
                continue

            hkey = f"{strike}_{side}"
            old = history.get(hkey)

            if old is not None:
                history[hkey] = {
                    "old": old["current"],
                    "current": premium
                }
            else:
                history[hkey] = {
                    "old": premium,
                    "current": premium
                }

    st.session_state[key] = history

    return history


# =====================================================
# OPTION GREEKS VALIDATION
# =====================================================

def greeks_available(df):
    if df.empty:
        return False

    required = [
        "CE Delta", "PE Delta",
        "CE Gamma", "PE Gamma",
        "CE Theta", "PE Theta",
        "CE Vega", "PE Vega",
        "CE IV", "PE IV"
    ]

    return all(
        col in df.columns and df[col].notna().any()
        for col in required
    )


# =====================================================
# AI SCORING
# =====================================================

def analyze_market(
    full_chain,
    selected,
    opening,
    spot,
    index_name
):
    if full_chain.empty or selected.empty:
        return {
            "Signal": "WAIT",
            "Reason": "Option Chain unavailable",
            "CE Score": 0,
            "PE Score": 0
        }

    if opening is None or spot is None:
        return {
            "Signal": "WAIT",
            "Reason": "Opening or live spot unavailable",
            "CE Score": 0,
            "PE Score": 0
        }

    if not greeks_available(selected):
        return {
            "Signal": "WAIT",
            "Reason": "Required Greeks / IV missing",
            "CE Score": 0,
            "PE Score": 0
        }

    history = update_premium_history(
        index_name,
        selected
    )

    ce_score = 0
    pe_score = 0
    reasons = []

    pcr_full = calculate_pcr(full_chain)
    pcr_local = calculate_pcr(selected)

    support, resistance = get_support_resistance(
        full_chain
    )

    ce_change = selected["CE OI Change"].fillna(0).sum()
    pe_change = selected["PE OI Change"].fillna(0).sum()

    ce_volume = selected["CE Volume"].fillna(0).sum()
    pe_volume = selected["PE Volume"].fillna(0).sum()

    if spot > opening:
        ce_score += 1
        reasons.append("Spot above opening")
    elif spot < opening:
        pe_score += 1
        reasons.append("Spot below opening")

    if pcr_full is not None:
        if pcr_full > 1.10:
            ce_score += 1
        elif pcr_full < 0.90:
            pe_score += 1

    if pcr_local is not None:
        if pcr_local > 1.10:
            ce_score += 1
        elif pcr_local < 0.90:
            pe_score += 1

    if pe_change > ce_change:
        ce_score += 1
    elif ce_change > pe_change:
        pe_score += 1

    if ce_volume > pe_volume:
        ce_score += 1
    elif pe_volume > ce_volume:
        pe_score += 1

    if support is not None and spot > support:
        ce_score += 1

    if resistance is not None and spot < resistance:
        pe_score += 1

    # Premium movement + Greeks confirmation
    ce_greek = selected[
        ["CE Delta", "CE Gamma", "CE Vega"]
    ].mean(numeric_only=True)

    pe_greek = selected[
        ["PE Delta", "PE Gamma", "PE Vega"]
    ].mean(numeric_only=True)

    if ce_greek["CE Delta"] >= 0.45:
        ce_score += 1

    if pe_greek["PE Delta"] <= -0.45:
        pe_score += 1

    # Premium direction
    ce_moves = []
    pe_moves = []

    for _, row in selected.iterrows():
        for side, target in (
            ("CE", ce_moves),
            ("PE", pe_moves)
        ):
            key = f"{row['Strike']}_{side}"
            item = history.get(key)

            if item and item["current"] > item["old"]:
                target.append(1)
            elif item and item["current"] < item["old"]:
                target.append(-1)

    if sum(ce_moves) > 0:
        ce_score += 1

    if sum(pe_moves) > 0:
        pe_score += 1

    # Avoid weak and contradictory signals
    difference = abs(ce_score - pe_score)

    if ce_score >= 5 and difference >= 2:
        signal = "BUY CE"
    elif pe_score >= 5 and difference >= 2:
        signal = "BUY PE"
    else:
        signal = "NO TRADE"

    if signal == "BUY CE":
        reasons.append("CE side stronger")
    elif signal == "BUY PE":
        reasons.append("PE side stronger")
    else:
        reasons.append("Insufficient confirmation")

    return {
        "Signal": signal,
        "Reason": " | ".join(reasons),
        "CE Score": ce_score,
        "PE Score": pe_score,
        "PCR Full": pcr_full,
        "PCR 11": pcr_local,
        "Support": support,
        "Resistance": resistance,
        "CE OI Change": ce_change,
        "PE OI Change": pe_change,
        "CE Volume": ce_volume,
        "PE Volume": pe_volume
    }


# =====================================================
# ZERO HERO SCANNER
# =====================================================

def zero_hero_scan(df, spot, direction):
    results = []

    if df.empty or spot is None:
        return pd.DataFrame()

    side = "CE" if direction == "BUY CE" else "PE"

    for _, row in df.iterrows():

        strike = row["Strike"]

        if side == "CE" and strike <= spot:
            continue

        if side == "PE" and strike >= spot:
            continue

        premium = number(row.get(f"{side} LTP"))
        volume = number(row.get(f"{side} Volume"), 0)
        oi_change = number(row.get(f"{side} OI Change"), 0)
        delta = number(row.get(f"{side} Delta"))
        gamma = number(row.get(f"{side} Gamma"))
        theta = number(row.get(f"{side} Theta"))
        vega = number(row.get(f"{side} Vega"))
        iv = number(row.get(f"{side} IV"))

        if premium is None or premium <= 0:
            continue

        if None in (delta, gamma, theta, vega, iv):
            continue

        score = 0

        if volume >= 1000:
            score += 1

        if oi_change > 0:
            score += 1

        if iv > 0:
            score += 1

        if gamma > 0:
            score += 1

        if vega > 0:
            score += 1

        if side == "CE" and 0.10 <= delta <= 0.45:
            score += 1

        if side == "PE" and -0.45 <= delta <= -0.10:
            score += 1

        # Theta must be negative for long options
        if theta < 0:
            score += 1

        status = (
            "GREEN" if score >= 6
            else "YELLOW" if score >= 4
            else "RED"
        )

        results.append({
            "Status": status,
            "Side": side,
            "Strike": strike,
            "Premium": premium,
            "Volume": volume,
            "OI Change": oi_change,
            "IV": iv,
            "Delta": delta,
            "Gamma": gamma,
            "Theta": theta,
            "Vega": vega,
            "Score": f"{score}/7",
            "Stop Loss": max(0, premium - SL_POINTS),
            "Target 1": premium + TARGET_1,
            "Target 2": premium + TARGET_2
        })

    result = pd.DataFrame(results)

    if not result.empty:
        result["_score"] = result["Score"].str.split("/").str[0].astype(int)
        result = result.sort_values(
            ["_score", "Volume"],
            ascending=False
        ).drop(columns="_score")

    return result


# =====================================================
# PAPER TRADING
# =====================================================

def paper_open(index_name, side, strike, premium):
    trades = load_csv(PAPER_FILE)

    trade_id = (
        datetime.now(IST).strftime("%Y%m%d%H%M%S")
        + index_name.replace(" ", "")
    )

    new = {
        "ID": trade_id,
        "Date": today_string(),
        "Time": datetime.now(IST).strftime("%H:%M:%S"),
        "Index": index_name,
        "Side": side,
        "Strike": strike,
        "Entry": premium,
        "SL": max(0, premium - SL_POINTS),
        "Target 1": premium + TARGET_1,
        "Target 2": premium + TARGET_2,
        "Exit": None,
        "Result": "OPEN",
        "Points": 0
    }

    trades = pd.concat(
        [trades, pd.DataFrame([new])],
        ignore_index=True
    )

    save_csv(trades, PAPER_FILE)


def update_paper_trades():
    trades = load_csv(PAPER_FILE)

    if trades.empty:
        return trades

    for idx, trade in trades.iterrows():

        if trade["Result"] != "OPEN":
            continue

        # Actual option instrument LTP must be available
        # for accurate automatic exit tracking.
        # Do not use underlying spot as option premium.
        pass

    return trades


# =====================================================
# CHARTS - VISUAL ONLY
# =====================================================

def get_candles(api, instrument_id, frame):
    try:
        now_ms = int(time.time() * 1000)
        from_ms = now_ms - 8 * 24 * 60 * 60 * 1000

        candles = api.get_candle_history(
            int(instrument_id),
            frame,
            from_ms,
            now_ms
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
            df[col] = pd.to_numeric(df[col], errors="coerce") / 100

        df["timestamp"] = pd.to_datetime(
            df["timestamp"],
            unit="ms",
            utc=True
        ).dt.tz_convert(IST)

        return df.dropna()

    except Exception:
        return pd.DataFrame()


def show_chart(api, instrument_id, frame):
    df = get_candles(api, instrument_id, frame)

    if df.empty:
        st.info("Chart data unavailable")
        return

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
        title=f"{frame} Candlestick Chart",
        height=450,
        dragmode="pan",
        xaxis_rangeslider_visible=False,
        uirevision=f"msai-{frame}",
        margin=dict(l=5, r=5, t=40, b=5)
    )

    fig.update_xaxes(fixedrange=False)
    fig.update_yaxes(fixedrange=False)

    st.plotly_chart(
        fig,
        use_container_width=True,
        config={
            "scrollZoom": True,
            "displayModeBar": True,
            "displaylogo": False,
            "doubleClick": "reset",
            "modeBarButtonsToAdd": [
                "zoom2d", "pan2d",
                "zoomIn2d", "zoomOut2d",
                "autoScale2d", "resetScale2d",
                "drawline", "drawrect",
                "drawtext", "eraseshape"
            ]
        },
        key=f"chart_{frame}"
    )


# =====================================================
# MAIN DASHBOARD
# =====================================================

st.title("🚀 MS AI – NSE Option Chain Scanner")

st.caption(
    "NIFTY 50 + SENSEX | Opening Spot | "
    "OI + PCR + Greeks | Paper Trading Only"
)

st_autorefresh(
    interval=REFRESH_SECONDS * 1000,
    key="ms_ai_refresh"
)

# =====================================================
# SIDEBAR
# =====================================================

st.sidebar.header("Sahi API Connection")

key = st.sidebar.text_input(
    "API Key ID",
    type="password"
)

secret = st.sidebar.text_input(
    "API Secret",
    type="password"
)

if st.sidebar.button("Connect API"):
    try:
        st.session_state.api = connect_api(key, secret)
        st.sidebar.success("Sahi API Connected")
    except Exception as e:
        st.session_state.api = None
        st.sidebar.error(str(e))

if st.session_state.api is None:
    st.warning("पहले Sahi API Connect करें।")
    st.stop()

api = st.session_state.api

# =====================================================
# INDEX SELECT
# =====================================================

selected_indices = st.multiselect(
    "Select Indices",
    ["NIFTY 50", "SENSEX"],
    default=["NIFTY 50", "SENSEX"]
)

if not selected_indices:
    st.warning("कम से कम एक Index चुनें।")
    st.stop()

# =====================================================
# ANALYSIS LOOP
# =====================================================

for index_name in selected_indices:

    st.divider()
    st.header(f"📊 {index_name}")

    try:
        instrument_id = get_index_id(api, index_name)

        spot = get_spot(api, instrument_id)

        if spot is None:
            st.error("Live Spot unavailable")
            continue

        opening = get_daily_open(
            api,
            index_name,
            instrument_id
        )

        st.subheader("Opening & Live Spot")

        c1, c2, c3 = st.columns(3)

        c1.metric(
            "Opening Spot",
            f"₹{opening:,.2f}" if opening else "N/A"
        )

        c2.metric(
            "Live Spot",
            f"₹{spot:,.2f}"
        )

        c3.metric(
            "Change from Open",
            f"{spot-opening:+,.2f}" if opening else "N/A"
        )

        if opening is None:
            st.warning(
                "आज का official opening price उपलब्ध नहीं है। "
                "Scanner सिग्नल नहीं देगा।"
            )
            continue

        # Expiry
        expiries = get_expiries(api, instrument_id)

        if not expiries:
            st.error("Expiry unavailable")
            continue

        expiry = st.selectbox(
            f"{index_name} Expiry",
            expiries,
            key=f"expiry_{index_name}"
        )

        chain = get_option_chain(
            api,
            instrument_id,
            expiry
        )

        full_df = build_chain(chain)

        if full_df.empty:
            st.warning("Option Chain unavailable")
            continue

        selected_df = select_11_strikes(
            full_df,
            opening
        )

        if selected_df.empty:
            st.warning("ATM strikes unavailable")
            continue

        # PCR
        pcr_full = calculate_pcr(full_df)
        pcr_local = calculate_pcr(selected_df)

        support, resistance = get_support_resistance(full_df)

        st.subheader("Option Chain Market Analysis")

        a, b, c, d = st.columns(4)

        a.metric(
            "Full PCR",
            f"{pcr_full:.2f}" if pcr_full is not None else "N/A"
        )

        b.metric(
            "11 Strike PCR",
            f"{pcr_local:.2f}" if pcr_local is not None else "N/A"
        )

        c.metric(
            "Support",
            f"{support:,.0f}" if support else "N/A"
        )

        d.metric(
            "Resistance",
            f"{resistance:,.0f}" if resistance else "N/A"
        )

        st.caption(
            f"Expiry: {expiry} | "
            f"Selected strikes: {len(selected_df)}"
        )

        # Full chain and selected chain
        with st.expander("Full NSE Option Chain"):
            st.dataframe(
                full_df,
                use_container_width=True,
                hide_index=True
            )

        st.subheader("Opening Spot Based 11 Strikes")

        st.dataframe(
            selected_df,
            use_container_width=True,
            hide_index=True
        )

        # OI interpretation
        st.subheader("OI Analysis")

        ce_change = selected_df["CE OI Change"].sum()
        pe_change = selected_df["PE OI Change"].sum()

        col1, col2, col3 = st.columns(3)

        col1.metric("CE OI Change", f"{ce_change:,.0f}")
        col2.metric("PE OI Change", f"{pe_change:,.0f}")
        col3.metric("OI Bias", calculate_oi_bias(selected_df))

        # AI Analysis
        analysis = analyze_market(
            full_df,
            selected_df,
            opening,
            spot,
            index_name
        )

        st.subheader("🤖 MS AI Decision")

        signal = analysis["Signal"]

        if signal == "BUY CE":
            st.success("BUY CE")

        elif signal == "BUY PE":
            st.error("BUY PE")

        else:
            st.warning("NO TRADE")

        st.write("**Analysis:**", analysis["Reason"])

        x, y = st.columns(2)

        x.metric("CE Score", f"{analysis['CE Score']}")
        y.metric("PE Score", f"{analysis['PE Score']}")

        st.caption(
            "यह शुरुआती rule-based scoring engine है, "
            "अभी प्रमाणित predictive AI नहीं।"
        )

        # Zero Hero
        st.subheader("Zero Hero OTM Scanner")

        if signal in ("BUY CE", "BUY PE"):
            candidates = zero_hero_scan(
                selected_df,
                spot,
                signal
            )

            if not candidates.empty:
                st.dataframe(
                    candidates,
                    use_container_width=True,
                    hide_index=True
                )
            else:
                st.info("योग्य OTM उम्मीदवार नहीं मिला।")
        else:
            st.info("NO TRADE – Zero Hero scan नहीं चलेगा।")

        # Paper Trade
        st.subheader("Paper Trading")

        if signal in ("BUY CE", "BUY PE"):
            side = "CE" if signal == "BUY CE" else "PE"

            candidates = selected_df[
                selected_df["Strike"] > spot
                if side == "CE"
                else selected_df["Strike"] < spot
            ]

            if not candidates.empty:
                candidates = candidates.copy()

                candidates["Premium"] = candidates[
                    f"{side} LTP"
                ]

                candidates = candidates.dropna(
                    subset=["Premium"]
                )

                if not candidates.empty:
                    choice = st.selectbox(
                        "Paper Trade Strike",
                        candidates["Strike"].tolist(),
                        key=f"paper_strike_{index_name}"
                    )

                    premium = number(
                        candidates[
                            candidates["Strike"] == choice
                        ].iloc[0]["Premium"]
                    )

                    if premium and st.button(
                        f"Record Paper {side}",
                        key=f"paper_{index_name}"
                    ):
                        paper_open(
                            index_name,
                            side,
                            choice,
                            premium
                        )

                        st.success(
                            f"Paper {side} recorded: {choice}"
                        )

        # Visual Charts
        with st.expander(
            f"{index_name} Candlestick Charts"
        ):
            tabs = st.tabs([
                "30m", "15m", "5m", "3m"
            ])

            for tab, frame in zip(
                tabs,
                ["30m", "15m", "5m", "3m"]
            ):
                with tab:
                    show_chart(
                        api,
                        instrument_id,
                        frame
                    )

    except Exception as e:
        st.error(f"{index_name} Error: {e}")


# =====================================================
# PAPER TRADING RECORD
# =====================================================

st.divider()
st.header("📒 Paper Trading Records")

trades = load_csv(PAPER_FILE)

if trades.empty:
    st.info("अभी कोई Paper Trade रिकॉर्ड नहीं है।")
else:
    st.dataframe(
        trades,
        use_container_width=True,
        hide_index=True
    )

    st.metric(
        "Total Paper Trades",
        len(trades)
    )

    csv = trades.to_csv(index=False).encode("utf-8")

    st.download_button(
        "Download Paper Trading CSV",
        csv,
        file_name="MS_AI_Paper_Trades.csv",
        mime="text/csv"
    )

# =====================================================
# FOOTER
# =====================================================

st.divider()

st.caption(
    "🟢 Market OPEN"
    if market_open()
    else "🔴 Market CLOSED"
)

st.caption(
    "MS AI | NSE Option Chain Analysis | "
    "Paper Trading Only | No Automatic Orders"
)

st.caption(
    "Last Refresh: "
    + datetime.now(IST).strftime(
        "%d-%m-%Y %I:%M:%S %p"
    )
)
