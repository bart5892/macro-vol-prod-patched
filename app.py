import os, json
from datetime import datetime, timezone
import requests, pandas as pd, numpy as np, streamlit as st

# ===== Config =====
ASSETS = ["BTC","ETH"]  # XRP removed
DELTA = 0.49
BASE_URL = "https://api.investdefy.com/v1/data/volatility-surface"
SKEW_LONG_TH, SKEW_SHORT_TH = 0.03, -0.03
PNL_COEFF, PNL_CLAMP = 10, 0.03
DATA_DIR = "data"
SCORECARD_CSV = f"{DATA_DIR}/trade_scorecard.csv"
ALERT_STATE_JSON = f"{DATA_DIR}/alerts_state.json"
SLACK_WEBHOOK_FILE = f"{DATA_DIR}/slack_webhook.txt"

# API key from Streamlit Secrets or env
API_KEY = st.secrets.get("INVESTDEFY_API_KEY", os.environ.get("INVESTDEFY_API_KEY",""))

st.set_page_config(page_title="Macro + Vol Platform", layout="wide")
st.title("🏦 Consolidated Macro + Volatility Trading Platform")

def read_text(p):
    try:
        with open(p,"r",encoding="utf-8") as f: return f.read().strip()
    except: return ""

def write_text(p, txt):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p,"w",encoding="utf-8") as f: f.write(txt or "")

def load_json(p, default):
    try:
        with open(p,"r",encoding="utf-8") as f: return json.load(f)
    except: return default

def save_json(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p,"w",encoding="utf-8") as f: json.dump(obj,f)

SLACK_WEBHOOK = st.secrets.get("SLACK_WEBHOOK", os.environ.get("SLACK_WEBHOOK","")) or read_text(SLACK_WEBHOOK_FILE)

def post_slack(text):
    wh = st.secrets.get("SLACK_WEBHOOK", os.environ.get("SLACK_WEBHOOK","")) or read_text(SLACK_WEBHOOK_FILE)
    if not wh: return False, "No Slack webhook set."
    try:
        r = requests.post(wh, json={"text": text}, timeout=10)
        return (r.status_code<400, f"{r.status_code}")
    except Exception as e:
        return False, str(e)

@st.cache_data(ttl=30)
def fetch_iv(symbol, tenor, delta):
    if not API_KEY:
        raise RuntimeError("Missing API key. Add INVESTDEFY_API_KEY to Streamlit Secrets.")
    url = f"{BASE_URL}?symbol={symbol}&tenor={tenor}&delta={delta}"
    r = requests.get(url, headers={"Authorization": f"Bearer {API_KEY}"}, timeout=15)
    if r.status_code != 200:
        raise RuntimeError(f"API {symbol} {tenor}: {r.status_code} - {r.text}")
    d = r.json()
    if isinstance(d,dict) and "iv" in d: return float(d["iv"])
    if isinstance(d,dict) and "dime" in d and isinstance(d["dime"],list):
        for row in d["dime"]:
            if str(row.get("tenor","")).lower()==tenor.lower() and round(float(row.get("delta",0.0)),2)==round(delta,2):
                return float(row["iv"])
    raise RuntimeError(f"Unexpected response: {d}")

def signal_from_skew(skew):
    if not isinstance(skew,(int,float)): return "Neutral",1
    if skew > SKEW_LONG_TH:  return "Long Calendar", int(np.clip(round(abs(skew)/abs(SKEW_LONG_TH)*3),1,5))
    if skew < SKEW_SHORT_TH: return "Short Calendar", int(np.clip(round(abs(skew)/abs(SKEW_SHORT_TH)*3),1,5))
    return "Neutral", 2

def load_scorecard():
    cols = ["Timestamp","Asset","Strategy","Entry_IV7","Entry_IV30","Term_Skew","Confidence","Position_Size(%)","Est_PnL(%)","NAV"]
    if os.path.exists(SCORECARD_CSV):
        try:
            df = pd.read_csv(SCORECARD_CSV)
            for c in cols:
                if c not in df.columns: df[c]=np.nan
            return df[cols]
        except: return pd.DataFrame(columns=cols)
    return pd.DataFrame(columns=cols)

def save_scorecard(df):
    os.makedirs(DATA_DIR, exist_ok=True)
    df.to_csv(SCORECARD_CSV, index=False)

with st.sidebar:
    st.header("⚙️ Controls")
    auto = st.checkbox("Auto-refresh", value=True)
    interval = st.number_input("Interval (seconds)", 15, 600, 60, 15)
    st.caption("Use 60–120 seconds to avoid hammering the API.")
    try:
        from streamlit_autorefresh import st_autorefresh
        if auto: st_autorefresh(interval=interval*1000, key="auto")
    except Exception:
        pass

tabs = st.tabs(["Overview","Vol Monitor","Macro Themes","Playbook","Portfolio","Backtest (toy)","Settings"])
tab_overview, tab_vol, tab_macro, tab_playbook, tab_portfolio, tab_backtest, tab_settings = tabs

with tab_vol:
    st.subheader("Vol Monitor (49Δ, 7d/30d)")
    rows=[]
    for a in ASSETS:
        try:   iv7 = fetch_iv(a,"7d",DELTA)
        except Exception as e: st.warning(f"{a} 7d IV error: {e}"); iv7=np.nan
        try:   iv30= fetch_iv(a,"30d",DELTA)
        except Exception as e: st.warning(f"{a} 30d IV error: {e}"); iv30=np.nan
        rv7 = 0.32 if (isinstance(iv7,float) and not np.isnan(iv7)) else 0.32
        iv_rv = iv7 - rv7 if (isinstance(iv7,(int,float)) and isinstance(rv7,(int,float))) else None
        skew  = iv30 - iv7 if (isinstance(iv30,(int,float)) and isinstance(iv7,(int,float))) else None
        sig,conf = signal_from_skew(skew)
        rows.append({
            "Timestamp": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "Asset": a, "IV_7d": iv7, "IV_30d": iv30, "RV_7d": rv7,
            "IV_RV": iv_rv, "Term_Skew": skew, "Signal": sig, "Confidence": conf,
            "Action": "Buy 30D, Sell 7D" if sig=="Long Calendar" else ("Sell 30D, Buy 7D" if sig=="Short Calendar" else "Hold")
        })
    sig_df = pd.DataFrame(rows)
    c1,c2 = st.columns([3,2])
    with c1: st.dataframe(sig_df[["Timestamp","Asset","IV_7d","IV_30d","RV_7d","IV_RV","Term_Skew"]], use_container_width=True)
    with c2: st.dataframe(sig_df[["Asset","Term_Skew","Signal","Confidence","Action"]], use_container_width=True)
    st.markdown("#### Term Skew"); st.bar_chart(sig_df.set_index("Asset")["Term_Skew"])

with tab_macro:
    st.subheader("Theme Scores (ranked + weights)")
    theme_df = pd.DataFrame({"Theme":["Reflation","Disinflation","Risk-Off","Stagflation","Liquidity Crunch"],
                             "Score":[4.5,3.8,4.2,2.9,3.1]})
    theme_df["Weight"]= theme_df["Score"]/theme_df["Score"].sum()
    st.dataframe(theme_df, use_container_width=True)

with tab_playbook:
    st.subheader("Macro Regime Playbook")
    st.dataframe(pd.DataFrame({
        "Macro_Regime":["Reflation","Disinflation","Stagflation","Risk-Off","Liquidity Crunch"],
        "Equities":["Long XLF","Long QQQ","Short XLE","Long Utilities","Short SPY"],
        "FX":["Short JPY","Long USD","Long CHF","Long USD","Long USD"],
        "Fixed Income":["Short TLT","Long TLT","Flat","Long Duration","Long Front-End"],
        "Hedges":["Buy VIX","Buy Gold","Buy Oil Puts","Buy TLT Calls","Buy USD Calls"]
    }), use_container_width=True)

with tab_portfolio:
    st.subheader("Dynamic Allocation & Scorecard")
    pos_df = sig_df.copy()
    pos_df["Position_Size(%)"] = pos_df["Confidence"].apply(lambda c: min(10, max(2, int(c)*2)))
    sc = load_scorecard()
    last_skew = {a: None for a in ASSETS}
    last_nav  = {a: 100.0 for a in ASSETS}
    if not sc.empty:
        for a in ASSETS:
            r = sc[sc["Asset"]==a]
            if not r.empty and pd.notnull(r["Term_Skew"].iloc[-1]): last_skew[a]=float(r["Term_Skew"].iloc[-1])
            if not r.empty and pd.notnull(r["NAV"].iloc[-1]):       last_nav[a]=float(r["NAV"].iloc[-1])
    new=[]
    for _,r in pos_df.iterrows():
        a=r["Asset"]; skew=r["Term_Skew"]; sig=r["Signal"]; conf=int(r["Confidence"])
        dskew= 0.0 if last_skew[a] is None or not pd.notnull(skew) else float(skew)-float(last_skew[a])
        est = float(np.clip(dskew*PNL_COEFF, -PNL_CLAMP, PNL_CLAMP))
        if sig=="Long Calendar" and dskew<0: est*=0.5
        if sig=="Short Calendar" and dskew>0: est*=-0.5
        nav = last_nav[a]*(1+est)
        last_nav[a]=nav; last_skew[a]=skew
        new.append({"Timestamp":r["Timestamp"],"Asset":a,"Strategy":sig,"Entry_IV7":r["IV_7d"],"Entry_IV30":r["IV_30d"],
                    "Term_Skew":skew,"Confidence":conf,"Position_Size(%)":min(10,max(2,conf*2)),
                    "Est_PnL(%)":round(est*100,3),"NAV":round(nav,3)})
    if new:
        sc = pd.concat([sc,pd.DataFrame(new)], ignore_index=True)
        save_scorecard(sc)
    st.dataframe(sc.tail(30), use_container_width=True)
    st.markdown("#### NAV")
    if not sc.empty:
        nav = sc.pivot_table(index="Timestamp", columns="Asset", values="NAV").fillna(method="ffill")
        st.line_chart(nav)

with tab_backtest:
    st.subheader("Backtest (Toy)")
    lookback = st.slider("Simulated lookback days", 30, 365, 90, 15)
    np.random.seed(42)
    dates = pd.date_range(end=pd.Timestamp.utcnow(), periods=lookback)
    rows=[]
    for d in dates:
        for a in ASSETS:
            iv7=np.random.uniform(0.25,0.45); iv30=iv7+np.random.uniform(-0.02,0.05)
            skew=iv30-iv7; sig,_=signal_from_skew(skew)
            pnl=np.random.normal(0.001,0.005) if sig=="Long Calendar" else (np.random.normal(-0.001,0.005) if sig=="Short Calendar" else np.random.normal(0.000,0.002))
            rows.append({"Date":d,"Asset":a,"Skew":skew,"Signal":sig,"PnL":pnl})
    bt=pd.DataFrame(rows); bt["NAV"]=100+bt.groupby("Asset")["PnL"].cumsum()*100
    st.line_chart(bt.pivot_table(index="Date",columns="Asset",values="NAV"))

with tab_settings:
    st.subheader("Settings")
    st.write("• Assets: BTC, ETH • Delta: 0.49 • Auto-refresh in sidebar.")
    st.markdown("#### Slack Alerts")
    current = st.text_input("Slack webhook URL", value=(st.secrets.get('SLACK_WEBHOOK','') or read_text(SLACK_WEBHOOK_FILE)))
    if st.button("Save Slack webhook (fallback)"):
        write_text(SLACK_WEBHOOK_FILE, current.strip())
        st.success("Saved locally (fallback). In cloud, prefer using Secrets.")
