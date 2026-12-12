"""
India Market Radar - automated data job (v3).

What it does
1. Downloads the NSE equity list and Nifty 500 sector/peer table.
2. Reads 5 public financial RSS feeds over the last LOOKBACK_DAYS days and
   records live per-feed telemetry (headline counts and latency).
3. Matches headlines to companies, filters out non-business noise and roundups,
   and ranks them by "heat" (plus scans for low-heat "Hidden Gems").
4. Downloads 1y daily prices for Nifty 50 (^NSEI) and matched stocks to compute:
   - Market-adjusted excess return (Alpha vs. Nifty 50) & Priced-In %
   - Pre-News Leakage (5-trading-day pre-news drift & volume anomaly)
   - Trading Signal ("Quiet Accumulation" vs. "Retail Spike")
   - 20-day OHLCV candles, RSI, 50/200 DMA, and 52-week high gap
5. Fetches and caches (30d) Yahoo Finance annual statements to compute Business
   Quality vs. own 3-year history and Nifty 500 industry peers.
6. Deduplicates and grades history.csv at +5 and +15 trading days to power the
   Track Record simulator and auto-calibrate USUAL_MOVE once 10+ events mature.
7. Writes data.json, fundamentals_cache.json, and history.csv.

Install:  pip install feedparser pandas requests yfinance
Run:      python radar_data.py
"""
import csv
import io
import json
import math
import os
import re
import statistics
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

import feedparser
import pandas as pd
import requests

# ---- Settings you can edit -------------------------------------------------
LOOKBACK_DAYS = 3
TOP_N = 15
SILENT_MAX = 8
SILENT_CANDIDATES = 20
UA = {"User-Agent": "Mozilla/5.0 (compatible; IndiaMarketRadar/3.0)"}
EQUITY_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
NIFTY500_URL = "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv"

CACHE_FILE = "fundamentals_cache.json"
HISTORY_FILE = "history.csv"
CACHE_DAYS = 30
PEERS = 4

LOWER_IS_BETTER = {"Debt to equity"}
UNITS = {"Debt to equity": "\u00d7", "Cash flow \u00f7 profit": "\u00d7"}

FEEDS = {
    "Economic Times": "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms",
    "Moneycontrol": "https://www.moneycontrol.com/rss/marketreports.xml",
    "Zerodha Pulse": "https://pulse.zerodha.com/feed.xml",
    "Business Standard": "https://www.business-standard.com/rss/markets-106.rss",
    "Mint": "https://www.livemint.com/rss/markets",
}

ALIASES = {
    "L&T": "LT", "Larsen": "LT", "HAL": "HAL", "Airtel": "BHARTIARTL",
    "Sun Pharma": "SUNPHARMA", "SBI": "SBIN", "HDFC Bank": "HDFCBANK",
    "ICICI Bank": "ICICIBANK", "Infosys": "INFY", "TCS": "TCS",
    "Reliance": "RELIANCE", "Tata Motors": "TATAMOTORS", "M&M": "M&M",
    "SBI Life": "SBILIFE", "Marathon Nextgen": "MARATHON", "BEL": "BEL",
    "Bharat Electronics": "BEL", "Eternal": "ETERNAL", "Zomato": "ETERNAL",
    "Dixon": "DIXON", "Trent": "TRENT", "KPIT": "KPITTECH",
}

GENERIC = {
    "india", "indian", "bank", "power", "steel", "global", "national",
    "united", "bharat", "general", "new", "first", "tata", "adani",
    "birla", "reliance", "state", "central", "industries", "finance",
}

NOISE_TITLES = re.compile(
    r"(share price highlights|stock price history|share price today|"
    r"stock price today|live updates|live blog|horoscope)", re.I,
)

MATERIAL = re.compile(
    r"\b(shares?|stocks?|equity|share price|stock price|order|orders|contract|wins?|bags?|secures?|"
    r"profit|loss|results|earnings|revenue|sales|margins?|dividend|bonus|split|buyback|stake|deal|"
    r"acquires?|acquisition|merger|demerger|takeover|ipo|qip|raises?|fund ?raise|debt|loan|rating|"
    r"upgrade|downgrade|target|brokerage|buy|sell|accumulate|rally|rallies|surge|surges|jumps?|slump|"
    r"slumps|plunge|plunges|falls?|gains?|tumbles?|soars?|record date|sebi|rbi|regulator|usfda|"
    r"approval|approves|probe|penalty|tariff|capex|guidance|outlook|growth|nifty|sensex|market cap|"
    r"valuation|promoter|block deal|bulk deal|pledge|nclt|insolvency|lawsuit|fraud|investment|"
    r"expansion|plant|capacity|launch|launches|production|exports?|mou|partnership|ceo|md|chairman|"
    r"resigns|appoints|auditor|q[1-4]|fy\d+|quarter|quarterly|annual|52-week|bse|nse|analysts?)\b",
    re.I,
)

ROUNDUP = re.compile(
    r"(stocks? to (watch|buy|bet)|\bamong \d+|\b\d+ (small|micro|mid|large)?-?\s?cap stocks|"
    r"\b\d+ stocks|best \d|top \d|top stocks|stocks that|stocks with gains|stocks hitting|"
    r"gainers|losers|stocks in focus|stock picks|corporate actions this week)",
    re.I,
)
INCLUDE_ROUNDUP_ONLY = False

COMMON = {
    "share", "shares", "stock", "stocks", "silver", "gold", "dollar", "investment",
    "invest", "asset", "future", "capital", "energy", "digital", "premier", "prime",
    "nation", "market", "markets", "trade", "trading", "world", "universal", "modern",
    "marathon", "royal", "super", "smart", "great", "sector", "city", "fund", "funds", "money",
    "bengal", "kerala", "punjab", "gujarat", "rajasthan", "mumbai", "delhi", "kolkata",
    "chennai", "hyderabad", "bangalore", "karnataka", "andhra", "assam", "tamil",
    "himachal", "haryana", "odisha", "bihar", "mysore", "madras", "bombay", "deccan",
}

OTHER_CO_WORDS = {
    "finance", "bank", "industries", "motors", "steel", "power", "energy", "pharma",
    "technologies", "textiles", "foods", "cement", "chemicals", "capital", "securities",
    "insurance", "housing", "infra", "infrastructure", "ventures", "enterprises",
    "holdings", "logistics", "metals", "paper", "sugar", "fertilisers", "tubes",
}

NOT_FOLLOWED = r"(?!\s+(?:life|cards?|general|mutual|funds?|amc))"

# Default expected reaction per event type (%). Automatically replaced once
# >= 10 matured historical observations accumulate in history.csv.
DEFAULT_USUAL_MOVE = {
    "Order win": 6.0, "Results": 6.0, "Regulatory": 5.0, "Block deal": 3.0,
    "Capital action": 3.0, "Fundraise": 3.0, "M&A or stake": 4.0,
    "Analyst view": 2.5, "Policy or tariff": 3.5, "Management": 4.0,
    "Expansion": 3.0, "Price move": None,
}

EVENT_WORDS = [
    ("Order win", r"\b(order|orders|contract|bags|wins|secures|bagged)\b"),
    ("Results", r"\b(q[1-4]|quarterly|profit|earnings|revenue|financial results)\b|results.*(beat|miss|estimates|expectations)|(beat|misses?).*estimates"),
    ("Block deal", r"\b(block deal|bulk deal|stake sale|stake buy)\b"),
    ("Capital action", r"\b(dividend|bonus|stock split|buyback|rights issue|record date)\b"),
    ("Fundraise", r"\b(qip|ipo|fund ?raise|fundraise|ncd|preferential)\b"),
    ("M&A or stake", r"\b(acquires?|acquisition|merger|demerger|takeover|stake)\b"),
    ("Regulatory", r"\b(approval|approves|usfda|sebi|regulator|probe|penalty|fraud|nclt|insolvency|court|lawsuit)\b"),
    ("Analyst view", r"\b(upgrade|downgrade|target price|price target|initiates|brokerage|buy rating|sell rating|overweight|underweight|upside|downside)\b"),
    ("Policy or tariff", r"\b(tariff|policy|duty|subsidy|gst)\b"),
    ("Management", r"\b(ceo|md|chairman|resigns|appoints|auditor)\b"),
    ("Expansion", r"\b(plant|capacity|capex|expansion|launch|launches|commissions)\b"),
    ("Price move", r"\b(surges?|jumps?|rall(?:y|ies)|plunges?|slumps?|tumbles?|soars?|52-week)\b"),
]

HISTORY_FIELDS = [
    "run_at", "symbol", "event", "first_news_utc", "price", "move_since_news",
    "alpha_since_news", "priced_in", "quality_score", "timing_score",
    "leaky", "conviction", "ret_5d", "alpha_5d", "ret_15d", "alpha_15d",
]


# ---- Helpers ---------------------------------------------------------------
def _json_safe(obj):
    """Recursively replace NaN/Infinity with None so the output is valid JSON."""
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    return obj


def _clean_num(val, digits=2):
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return round(f, digits)
    except Exception:
        return None


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _norm_dates(df):
    return pd.to_datetime(df.index).tz_localize(None).normalize()


# ---- Matching --------------------------------------------------------------
def norm(text):
    text = text.lower().replace("&", " and ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", text)).strip()


def clean_name(name):
    n = norm(re.sub(r"\(india\)", "", name, flags=re.I))
    n = re.sub(r"\b(limited|ltd|corporation|corp|company|co|inc|pvt|private)\b", " ", n)
    return re.sub(r"\s+", " ", n).strip()


def build_index(universe):
    """Return (full-name index, compiled regex, single-word index)."""
    index, first_words, first_index = {}, Counter(), {}
    names = {}
    for sym, name in zip(universe["SYMBOL"], universe["NAME OF COMPANY"]):
        c = clean_name(str(name))
        names[sym] = c
        first_words[c.split(" ")[0]] += 1
    for sym, c in names.items():
        if len(c) >= 5 and c not in GENERIC:
            index[c] = sym
        first = c.split(" ")[0]
        if first_words[first] == 1 and len(first) >= 5 and first not in GENERIC | COMMON:
            first_index[first] = (sym, c.split(" ")[1] if " " in c else "")
    valid = set(names)
    for alias, sym in ALIASES.items():
        if sym in valid:
            index[norm(alias)] = sym
    pattern = r"\b(?:" + "|".join(re.escape(k) for k in sorted(index, key=len, reverse=True)) + r")\b" + NOT_FOLLOWED
    return index, re.compile(pattern), first_index


def strip_noise(text):
    """Remove trailing source or author names, e.g. '- Motilal Oswal', 'by Jane Doe'."""
    parts = re.split(r"\s+[-\u2013|]\s+", text.strip())
    text = parts[0] if len(parts[0]) >= 25 else text.strip()
    return re.sub(r"\s+by\s+[A-Z][a-z]+(?:\s[A-Z][a-z]+){1,2}$", "", text)


def match_symbols(text, index, regex, first_index=None):
    text = strip_noise(text)
    found = {index[m] for m in (mm.group(0) for mm in regex.finditer(norm(text)))}
    for m in re.finditer(r"\b([A-Z][a-zA-Z]{4,})\b(?:\s+([A-Za-z]+))?", text):
        hit = (first_index or {}).get(m.group(1).lower())
        if not hit:
            continue
        nxt = (m.group(2) or "").lower()
        if nxt in OTHER_CO_WORDS and nxt != hit[1]:
            continue
        found.add(hit[0])
    return found


def classify(text):
    t = text.lower()
    for label, pat in EVENT_WORDS:
        if re.search(pat, t):
            return label
    return "Other"


# ---- News & Telemetry ------------------------------------------------------
def fetch_articles():
    cutoff = datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)
    seen, out, telemetry = set(), [], []
    for source, url in FEEDS.items():
        t0 = time.monotonic()
        kept = 0
        ok = False
        try:
            feed = feedparser.parse(url, request_headers=UA)
            entries = getattr(feed, "entries", []) or []
            ok = len(entries) > 0
            if not entries:
                print(f"  warning: no entries from {source} ({url})")
            for e in entries:
                ts = e.get("published_parsed") or e.get("updated_parsed")
                if not ts:
                    continue
                when = datetime(*ts[:6], tzinfo=timezone.utc)
                title = e.get("title", "").strip()
                if when < cutoff or not title or title.lower() in seen or NOISE_TITLES.search(title):
                    continue
                seen.add(title.lower())
                kept += 1
                out.append({
                    "title": title, "summary": e.get("summary", ""),
                    "link": e.get("link", ""), "source": source, "published": when,
                })
        except Exception as exc:
            print(f"  warning: failed to fetch {source} - {exc}")
        ms = round((time.monotonic() - t0) * 1000)
        telemetry.append({
            "name": source, "status": "ok" if ok else "warn",
            "count": kept, "latency_ms": ms, "detail": f"{kept} headlines",
        })
    return out, telemetry


def rank_companies(articles, index, regex, first_index):
    """Return full sorted list of matched companies [(sym, record), ...]."""
    agg, dropped = {}, 0
    for a in articles:
        if not MATERIAL.search(a["title"]):
            dropped += 1
            continue
        in_title = match_symbols(a["title"], index, regex, first_index)
        in_body = match_symbols(a["summary"][:300], index, regex, first_index) - in_title
        roundup = bool(ROUNDUP.search(a["title"])) or len(in_title) >= 3
        a = {**a, "roundup": roundup}
        for syms, weight in ((in_title, 0.3 if roundup else 1.0), (in_body, 0.2)):
            for s in syms:
                r = agg.setdefault(s, {
                    "mentions": 0.0, "sources": set(), "first": a["published"],
                    "events": Counter(), "headlines": [], "specific": 0,
                })
                r["mentions"] += weight / len(syms) ** 0.5
                r["sources"].add(a["source"])
                if syms is in_title:
                    r["first"] = min(r["first"], a["published"])
                    r["headlines"].append(a)
                    if not roundup:
                        r["specific"] += 1
                        r["events"][classify(a["title"])] += 1
    print(f"  dropped {dropped} headlines with no business content (sports, lifestyle and so on)")
    agg = {k: v for k, v in agg.items() if v["headlines"]}
    skipped = [k for k, v in agg.items() if v["specific"] == 0]
    if not INCLUDE_ROUNDUP_ONLY:
        agg = {k: v for k, v in agg.items() if v["specific"] > 0}
        print(f"  skipped {len(skipped)} companies that only appear in market roundups")
    for r in agg.values():
        r["heat"] = round(r["mentions"] * 1.2 + len(r["sources"]) * 4)
        events = {k: v for k, v in r["events"].items() if k != "Other"} or r["events"] or {"Other": 1}
        r["event"] = max(events, key=events.get)
    return sorted(agg.items(), key=lambda kv: -kv[1]["heat"])


# ---- Prices, Alpha, Leakage & Conviction -----------------------------------
_HIST_MEMO = {}


def get_history(symbol, period="1y"):
    key = (symbol, period)
    if key in _HIST_MEMO:
        return _HIST_MEMO[key]
    try:
        import yfinance as yf
        ticker = symbol if symbol.startswith("^") else f"{symbol}.NS"
        h = yf.Ticker(ticker).history(period=period, interval="1d", auto_adjust=False)
        if h is not None:
            # Yahoo sometimes returns a latest-day placeholder row with NaN OHLC.
            # Drop it, otherwise NaN leaks into data.json (invalid JSON) and the
            # site silently falls back to demo data.
            h = h.dropna(subset=["Open", "High", "Low", "Close"])
        res = h if h is not None and len(h) > 25 else None
    except Exception as exc:
        print(f"  no price history for {symbol} - {exc}")
        res = None
    _HIST_MEMO[key] = res
    return res


def get_index_snapshots(nifty_hist):
    """Return verified latest index values, daily changes and recent closes."""
    index_tickers = {
        "nifty_50": ("NIFTY 50", "^NSEI"),
        "sensex": ("SENSEX", "^BSESN"),
        "nifty_bank": ("NIFTY BANK", "^NSEBANK"),
        "nifty_it": ("NIFTY IT", "^CNXIT"),
    }
    snapshots = {}
    for key, (label, ticker) in index_tickers.items():
        try:
            hist = nifty_hist if ticker == "^NSEI" else get_history(ticker, period="1y")
            if hist is None or len(hist) < 2:
                snapshots[key] = {"name": label, "value": None, "change_pct": None, "as_of": None, "series": []}
                continue
            close = pd.to_numeric(hist["Close"], errors="coerce").dropna()
            if len(close) < 2:
                snapshots[key] = {"name": label, "value": None, "change_pct": None, "as_of": None, "series": []}
                continue
            latest, previous = float(close.iloc[-1]), float(close.iloc[-2])
            change = ((latest / previous) - 1) * 100 if previous else None
            snapshots[key] = {
                "name": label,
                "value": _clean_num(latest, 2),
                "change_pct": _clean_num(change, 2),
                "as_of": pd.Timestamp(close.index[-1]).strftime("%Y-%m-%d"),
                "series": [_clean_num(v, 2) for v in close.tail(30).tolist()],
            }
        except Exception as exc:
            print(f"  warning: index data unavailable for {label} ({ticker}) - {exc}")
            snapshots[key] = {"name": label, "value": None, "change_pct": None, "as_of": None, "series": []}
    return snapshots


def get_market_regime(nifty_hist):
    """Compute live Nifty 50 5-day move and India VIX for UI regime context."""
    nifty_5d = None
    if nifty_hist is not None and len(nifty_hist) >= 6:
        c = nifty_hist["Close"]
        nifty_5d = _clean_num((float(c.iloc[-1]) / float(c.iloc[-6]) - 1) * 100, 2)
    vix = None
    try:
        vh = get_history("^INDIAVIX", period="1mo")
        if vh is not None and len(vh) >= 1:
            vix = _clean_num(float(vh["Close"].iloc[-1]), 2)
    except Exception:
        vix = None
    if vix is not None and vix >= 18.0:
        regime = "volatile"
    elif nifty_5d is not None and nifty_5d >= 1.5:
        regime = "rally"
    else:
        regime = "calm"
    return {"regime": regime, "nifty_5d": nifty_5d, "vix": vix}


def rsi(close, n=14):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, float("nan"))
    val = (100 - 100 / (1 + rs)).iloc[-1]
    return _clean_num(val, 1) if _clean_num(val, 1) is not None else 50.0


def _window_return(hist, news_ts):
    """Return % move from the last trading close strictly before news_ts to latest close."""
    if hist is None or len(hist) < 2:
        return 0.0
    close = hist["Close"]
    dates = _norm_dates(hist)
    before = close[dates < news_ts]
    base = float(before.iloc[-1]) if len(before) else float(close.iloc[0])
    last = float(close.iloc[-1])
    if base <= 0:
        return 0.0
    return round((last / base - 1) * 100, 1)


def indicators(hist, news_date, nifty_hist=None):
    close, vol = hist["Close"], hist["Volume"]
    high, low = hist["High"], hist["Low"]
    last = float(close.iloc[-1])
    dates = _norm_dates(hist)
    news_ts = pd.Timestamp(news_date.date())

    # Move since news & market-adjusted alpha
    move_since = _window_return(hist, news_ts)
    nifty_move = _window_return(nifty_hist, news_ts) if nifty_hist is not None else 0.0
    alpha_since = round(move_since - nifty_move, 1)

    # Pre-news leakage: 5 trading sessions immediately preceding news_ts
    pre_mask = dates < news_ts
    pre_df = hist[pre_mask]
    if len(pre_df) >= 6:
        pre_close = pre_df["Close"]
        pre_mv = round((float(pre_close.iloc[-1]) / float(pre_close.iloc[-6]) - 1) * 100, 1)
    elif len(pre_df) >= 2:
        pre_close = pre_df["Close"]
        pre_mv = round((float(pre_close.iloc[-1]) / float(pre_close.iloc[0]) - 1) * 100, 1)
    else:
        pre_mv = 0.0

    if len(pre_df) >= 10:
        pre_vol_5 = float(pre_df["Volume"].tail(5).mean())
        base_vol_60 = float(pre_df["Volume"].tail(65).iloc[:-5].mean()) if len(pre_df) > 10 else float(pre_df["Volume"].mean())
        pre_vol_x = round(pre_vol_5 / base_vol_60, 2) if base_vol_60 and base_vol_60 > 0 else 1.0
    else:
        pre_vol_x = 1.0

    leaky = bool(
        pre_mv >= 5.0
        or (pre_mv <= -5.0 and move_since < 0)
        or (pre_mv >= 3.0 and pre_vol_x >= 1.8)
    )

    # Volume ratios & persistence
    avg_vol_20 = float(vol.tail(21).iloc[:-1].mean()) if len(vol) >= 21 else float(vol.mean())
    vol_x = round(float(vol.iloc[-1]) / avg_vol_20, 1) if avg_vol_20 and avg_vol_20 > 0 else 1.0
    if len(vol) >= 22 and avg_vol_20 and avg_vol_20 > 0:
        vol_prev_x = float(vol.iloc[-2]) / avg_vol_20
        vol_persist = bool((float(vol.iloc[-1]) / avg_vol_20) >= 1.3 and vol_prev_x >= 1.3)
    else:
        vol_persist = False

    # Intraday close strength: (Close - Low) / (High - Low)
    hi_last, lo_last = float(high.iloc[-1]), float(low.iloc[-1])
    if hi_last > lo_last:
        close_str = round(_clamp((last - lo_last) / (hi_last - lo_last), 0.0, 1.0), 2)
    else:
        close_str = 0.5

    d50 = _clean_num((last / float(close.rolling(50).mean().iloc[-1]) - 1) * 100, 1) if len(close) >= 50 else None
    d200 = _clean_num((last / float(close.rolling(200).mean().iloc[-1]) - 1) * 100, 1) if len(close) >= 200 else None
    high_gap = _clean_num((1 - last / float(close.tail(252).max())) * 100, 1)

    return {
        "price": round(last, 2),
        "rsi": rsi(close),
        "d50": d50,
        "d200": d200,
        "high_gap": high_gap if high_gap is not None else 0.0,
        "volume_x": vol_x,
        "vol_persist": vol_persist,
        "close_str": close_str,
        "move_since_news": move_since,
        "nifty_move": nifty_move,
        "alpha_since_news": alpha_since,
        "pre_news_move": pre_mv,
        "pre_news_vol_x": pre_vol_x,
        "leaky": leaky,
    }


def classify_conviction(ind, heat, high_heat_cutoff):
    if heat >= high_heat_cutoff and ind["volume_x"] >= 2.5 and ind["close_str"] < 0.45:
        return "Retail Spike"
    if (ind["vol_persist"] or ind["volume_x"] >= 1.5) and ind["close_str"] >= 0.65:
        return "Quiet Accumulation"
    return "Neutral"


def timing_score(ind, priced_in, alpha_move):
    """Rule-based timing score out of 10 incorporating RSI, trend, volume, alpha & leakage."""
    s = 4.0
    r = ind["rsi"]
    s += 1.5 if 40 <= r < 65 else 0 if r < 75 else -2.0
    d50 = ind["d50"]
    if d50 is not None:
        s += 1.5 if 0 <= d50 < 12 else -0.5 if d50 >= 12 else -1.5
    if ind["d200"] is not None and ind["d200"] > 0:
        s += 1.0
    if ind["volume_x"] >= 1.5 or ind["vol_persist"]:
        s += 1.0
    if priced_in is not None:
        s += -0.5 if alpha_move < 0 else 2.0 if priced_in < 40 else 0.0 if priced_in < 85 else -2.0
    if ind.get("leaky"):
        s -= 1.0
    return round(_clamp(s, 0.0, 10.0), 1)


def extract_candles(hist, news_date, n=20):
    tail = hist.tail(n)
    dates = _norm_dates(tail)
    news_ts = pd.Timestamp(news_date.date())
    news_ix = next((i for i, d in enumerate(dates) if d >= news_ts), len(tail) - 1)
    candles = []
    for dt, row in zip(dates, tail.itertuples()):
        candles.append({
            "d": dt.strftime("%Y-%m-%d"),
            "o": round(float(row.Open), 2),
            "h": round(float(row.High), 2),
            "l": round(float(row.Low), 2),
            "c": round(float(row.Close), 2),
            "v": int(row.Volume) if not pd.isna(row.Volume) else 0,
        })
    return candles, news_ix


# ---- Fundamentals (Yahoo Finance annual statements + 30d cache) ------------
def _row(df, names):
    """Values of the first matching row, newest year first."""
    if df is None or getattr(df, "empty", True):
        return None
    for n in names:
        if n in df.index:
            return [None if pd.isna(v) else float(v) for v in df.loc[n].tolist()]
    return None


def _ratio(a, b, scale=1.0, positive_den=False):
    if not a or not b:
        return []
    out = []
    for x, y in zip(a, b):
        ok = x is not None and y not in (None, 0) and (y > 0 or not positive_den)
        out.append(round(x / y * scale, 2) if ok else None)
    return out


def fetch_fundamentals(symbol):
    import yfinance as yf
    t = yf.Ticker(symbol + ".NS")

    def safe(fn):
        try:
            return fn()
        except Exception:
            return None

    info = safe(lambda: t.info) or {}
    inc = safe(lambda: t.financials)
    bs = safe(lambda: t.balance_sheet)
    cf = safe(lambda: t.cashflow)

    rev = _row(inc, ["Total Revenue", "Operating Revenue"])
    ebit = _row(inc, ["EBIT", "Operating Income"])
    opinc = _row(inc, ["Operating Income", "EBIT"])
    ni = _row(inc, ["Net Income", "Net Income Common Stockholders"])
    assets = _row(bs, ["Total Assets"])
    curl = _row(bs, ["Current Liabilities", "Total Current Liabilities"])
    debt = _row(bs, ["Total Debt"])
    eq = _row(bs, ["Stockholders Equity", "Common Stock Equity", "Total Equity Gross Minority Interest"])
    ocf = _row(cf, ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"])
    cap = [a - c if a is not None and c is not None else None for a, c in zip(assets, curl)] if assets and curl else None

    fin = info.get("sector") == "Financial Services"
    if fin:
        series = {
            "Return on equity": _ratio(ni, eq, 100, True),
            "Return on assets": _ratio(ni, assets, 100, True),
            "Net profit margin": _ratio(ni, rev, 100, True),
        }
    else:
        series = {
            "ROCE": _ratio(ebit, cap, 100, True),
            "Debt to equity": _ratio(debt, eq, 1, True),
            "Cash flow \u00f7 profit": _ratio(ocf, ni, 1, True),
            "Operating margin": _ratio(opinc, rev, 100, True),
        }
    pe = info.get("trailingPE")
    return {
        "fin": fin,
        "series": series,
        "sector": info.get("sector"),
        "industry": info.get("industry"),
        "pe": round(float(pe), 1) if isinstance(pe, (int, float)) and pe > 0 else None,
    }


def get_fund(symbol, cache):
    c = cache.get(symbol)
    if c:
        try:
            if (datetime.now() - datetime.fromisoformat(c["date"])).days < CACHE_DAYS:
                return c["data"]
        except Exception:
            pass
    try:
        data = fetch_fundamentals(symbol)
        time.sleep(0.35)
    except Exception as exc:
        print("  no fundamentals for", symbol, "-", exc)
        return None
    cache[symbol] = {"date": datetime.now().isoformat(), "data": data}
    return data


def load_peers_table():
    try:
        r = requests.get(NIFTY500_URL, headers=UA, timeout=30)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text))
        df.columns = [c.strip() for c in df.columns]
        df.to_csv("nifty500.csv", index=False)
    except Exception as exc:
        print("could not download the Nifty 500 list:", exc)
        df = pd.read_csv("nifty500.csv") if os.path.exists("nifty500.csv") else None
    return df


def sector_of(symbol, table, fund):
    if table is not None and "Symbol" in table.columns and "Industry" in table.columns:
        hit = table.loc[table["Symbol"] == symbol, "Industry"]
        if len(hit):
            return str(hit.iloc[0]).strip()
    if fund and fund.get("sector"):
        return str(fund["sector"])
    return "Other"


def peers_of(symbol, table):
    if table is None or "Symbol" not in table.columns or symbol not in set(table["Symbol"]):
        return []
    industry = table.loc[table["Symbol"] == symbol, "Industry"].iloc[0]
    same = sorted(x for x in table.loc[table["Industry"] == industry, "Symbol"] if x != symbol)
    return same[:PEERS]


def quality(fund, peer_funds):
    """Compare each measure with the company's own past and with peers."""
    rows, pts, mx = [], 0, 0
    bo = to = bp = tp = 0
    for label, ser in fund["series"].items():
        vals = [v for v in ser if v is not None]
        if not vals:
            continue
        now = vals[0]
        past = vals[1:4]
        own = round(statistics.mean(past), 2) if past else None
        pv = []
        for pf in peer_funds:
            pvals = [v for v in (pf or {}).get("series", {}).get(label, []) if v is not None]
            if pvals:
                pv.append(pvals[0])
        peer = round(statistics.median(pv), 2) if len(pv) >= 2 else None
        hi = label not in LOWER_IS_BETTER
        better = (lambda a, b: a > b) if hi else (lambda a, b: a < b)
        if own is not None:
            to += 1
            mx += 1
            if better(now, own):
                bo += 1
                pts += 1
        if peer is not None:
            tp += 1
            mx += 1
            if better(now, peer):
                bp += 1
                pts += 1
        rows.append({
            "label": label, "now": now, "own": own, "own_years": len(past),
            "peer": peer, "hi": hi, "unit": UNITS.get(label, "%"),
        })
    if mx < 3:
        return None, rows, None
    score = 10 * pts / mx
    labels = {r["label"]: r["now"] for r in rows}
    if any(labels.get(k, 1) < 0 for k in ("ROCE", "Return on equity")):
        score = min(score, 3.0)
    if labels.get("Debt to equity", 0) > 2.5:
        score -= 1.0
    return round(_clamp(score, 0.0, 10.0), 1), rows, {"bo": bo, "to": to, "bp": bp, "tp": tp}


def build_spider_metrics(q_rows, pe, pe_peer):
    """Build 5-axis [stock, peer] metrics for the Stock Report spider chart."""
    by_lbl = {r["label"]: r for r in q_rows}
    roce_r = by_lbl.get("ROCE") or by_lbl.get("Return on equity")
    marg_r = by_lbl.get("Operating margin") or by_lbl.get("Net profit margin")
    debt_r = by_lbl.get("Debt to equity")
    cf_r = by_lbl.get("Cash flow \u00f7 profit")

    def pair_pct(row, default_s=15.0, default_p=15.0):
        if not row:
            return [default_s, default_p]
        return [round(row["now"], 1), round(row["peer"] if row["peer"] is not None else default_p, 1)]

    def debt_score(v):
        if v is None:
            return 75
        return int(_clamp(round(100 - v * 35), 10, 100))

    def cf_score(v):
        if v is None:
            return 70
        return int(_clamp(round(v * 80), 10, 100))

    def val_score(p, pp):
        if not p:
            return [60, 60]
        if not pp:
            return [int(_clamp(round(100 - p * 0.6), 20, 95)), 65]
        ratio = p / pp
        return [int(_clamp(round(100 - (ratio - 0.6) * 55), 15, 98)), 68]

    return {
        "roce": pair_pct(roce_r, 15.0, 15.0),
        "margin": pair_pct(marg_r, 14.0, 14.0),
        "debt": [debt_score(debt_r["now"] if debt_r else None), debt_score(debt_r["peer"] if debt_r else None)],
        "cf": [cf_score(cf_r["now"] if cf_r else None), cf_score(cf_r["peer"] if cf_r else None)],
        "val": val_score(pe, pe_peer),
    }


# ---- History Logging, Self-Grading & Auto-Calibration ----------------------
def load_history_rows():
    if not os.path.exists(HISTORY_FILE):
        return []
    rows = []
    try:
        with open(HISTORY_FILE, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                norm_row = {k: r.get(k, "") for k in HISTORY_FIELDS}
                rows.append(norm_row)
    except Exception as exc:
        print("  warning: could not read history.csv -", exc)
    return rows


def save_history_rows(rows):
    with open(HISTORY_FILE, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=HISTORY_FIELDS)
        w.writeheader()
        w.writerows(rows)


def _forward_return(hist, start_ts, offset_days):
    """Return % move from first close on/after start_ts to offset_days trading sessions later."""
    if hist is None or len(hist) < offset_days + 2:
        return None
    dates = _norm_dates(hist)
    idx_list = [i for i, d in enumerate(dates) if d >= start_ts]
    if not idx_list:
        return None
    i0 = idx_list[0]
    i1 = i0 + offset_days
    if i1 >= len(hist):
        return None
    p0 = float(hist["Close"].iloc[i0])
    p1 = float(hist["Close"].iloc[i1])
    if p0 <= 0:
        return None
    return round((p1 / p0 - 1) * 100, 2)


def grade_and_calibrate(rows, nifty_hist):
    """Backfill 5d and 15d realized returns/alpha on matured picks and calibrate USUAL_MOVE."""
    now = datetime.now(timezone.utc)
    updated = 0
    for r in rows:
        try:
            run_dt = datetime.fromisoformat(r["run_at"].replace("Z", "+00:00"))
            if run_dt.tzinfo is None:
                run_dt = run_dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue
        age_days = (now - run_dt).days
        need_5 = age_days >= 7 and r["ret_5d"] == ""
        need_15 = age_days >= 21 and r["ret_15d"] == ""
        if not (need_5 or need_15):
            continue

        hist = get_history(r["symbol"], period="6mo")
        if hist is None:
            continue
        start_ts = pd.Timestamp(run_dt.date())

        if need_5:
            s5 = _forward_return(hist, start_ts, 5)
            n5 = _forward_return(nifty_hist, start_ts, 5) if nifty_hist is not None else 0.0
            if s5 is not None:
                r["ret_5d"] = str(s5)
                r["alpha_5d"] = str(round(s5 - (n5 or 0.0), 2))
                updated += 1
        if need_15:
            s15 = _forward_return(hist, start_ts, 15)
            n15 = _forward_return(nifty_hist, start_ts, 15) if nifty_hist is not None else 0.0
            if s15 is not None:
                r["ret_15d"] = str(s15)
                r["alpha_15d"] = str(round(s15 - (n15 or 0.0), 2))
                updated += 1

    if updated:
        print(f"  graded {updated} matured historical outcomes in history.csv")

    # Auto-calibrate USUAL_MOVE for any event with >= 10 resolved 5d observations
    usual = dict(DEFAULT_USUAL_MOVE)
    by_event = {}
    for r in rows:
        if r["alpha_5d"] != "":
            try:
                by_event.setdefault(r["event"], []).append(float(r["alpha_5d"]))
            except ValueError:
                pass

    calibrated = {}
    for ev, vals in by_event.items():
        if len(vals) >= 10 and usual.get(ev) is not None:
            med = round(statistics.median(abs(v) for v in vals), 1)
            if med >= 1.0:
                usual[ev] = med
                calibrated[ev] = {"median_5d": med, "obs": len(vals)}

    return usual, calibrated


def append_new_history(rows, stocks, stamp):
    """Deduplicate by (day, symbol, event) and (first_news_date, symbol, event)."""
    day = stamp[:10]
    seen_day = {(r["run_at"][:10], r["symbol"], r["event"]) for r in rows}
    seen_news = {(r["first_news_utc"][:10], r["symbol"], r["event"]) for r in rows if r.get("first_news_utc")}

    for st in stocks:
        first = min(h["published"] for h in st["headlines"]) if st["headlines"] else stamp
        k_day = (day, st["symbol"], st["event"])
        k_news = (first[:10], st["symbol"], st["event"])
        if k_day in seen_day or k_news in seen_news:
            continue
        seen_day.add(k_day)
        seen_news.add(k_news)
        rows.append({
            "run_at": stamp,
            "symbol": st["symbol"],
            "event": st["event"],
            "first_news_utc": first,
            "price": st["price"],
            "move_since_news": st["move_since_news"],
            "alpha_since_news": st["alpha_since_news"],
            "priced_in": "" if st["priced_in"] is None else st["priced_in"],
            "quality_score": "" if st["quality_score"] is None else st["quality_score"],
            "timing_score": st["timing_score"],
            "leaky": "1" if st["leaky"] else "0",
            "conviction": st["conviction_tag"],
            "ret_5d": "",
            "alpha_5d": "",
            "ret_15d": "",
            "alpha_15d": "",
        })
    return rows


def build_scorecard(rows, calibrated):
    resolved = []
    for r in rows:
        if r["alpha_5d"] == "":
            continue
        try:
            resolved.append({
                "symbol": r["symbol"],
                "event": r["event"],
                "q": float(r["quality_score"]) if r["quality_score"] != "" else 5.0,
                "pi": float(r["priced_in"]) if r["priced_in"] != "" else 50.0,
                "leaky": r["leaky"] in ("1", "True", "true"),
                "quiet": r["conviction"] == "Quiet Accumulation",
                "ret5": float(r["alpha_5d"]),
                "ret15": float(r["alpha_15d"]) if r["alpha_15d"] != "" else float(r["alpha_5d"]),
            })
        except ValueError:
            continue

    if len(resolved) < 5:
        return {
            "status": "collecting",
            "total_tracked": len(rows),
            "matured_count": len(resolved),
            "calibrated_events": calibrated,
            "history_log": resolved,
        }

    early = [x for x in resolved if x["pi"] < 40]
    late = [x for x in resolved if x["pi"] >= 85]

    def avg(lst, k):
        return round(statistics.mean(x[k] for x in lst), 2) if lst else None

    hit_5d = round(sum(1 for x in early if x["ret5"] > 0) / len(early) * 100, 1) if early else None
    return {
        "status": "ready",
        "total_tracked": len(rows),
        "matured_count": len(resolved),
        "early_avg_5d": avg(early, "ret5"),
        "early_avg_15d": avg(early, "ret15"),
        "late_avg_5d": avg(late, "ret5"),
        "late_avg_15d": avg(late, "ret15"),
        "early_hit_rate_5d": hit_5d,
        "calibrated_events": calibrated,
        "history_log": resolved,
    }


# ---- Main ------------------------------------------------------------------
def load_universe():
    try:
        r = requests.get(EQUITY_URL, headers=UA, timeout=30)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text))
        df.columns = [c.strip() for c in df.columns]
        if "SERIES" in df.columns:
            df = df[df["SERIES"].str.strip() == "EQ"]
        df.to_csv("universe.csv", index=False)
        return df
    except Exception as exc:
        print("could not download the company list:", exc, "- using universe.csv")
        return pd.read_csv("universe.csv")


def build_stock_record(sym, r, names, nifty_hist, usual_map, cache, peer_table, high_heat_cutoff, mode):
    hist = get_history(sym)
    if hist is None:
        return None
    ind = indicators(hist, r["first"], nifty_hist)
    tail = hist.tail(16)
    base = float(tail["Close"].iloc[0])
    tail_dates = _norm_dates(tail)
    news_ix = next((i for i, d in enumerate(tail_dates) if d >= pd.Timestamp(r["first"].date())), len(tail) - 1)
    candles, candle_news_ix = extract_candles(hist, r["first"], n=20)

    usual = usual_map.get(r["event"])
    priced_in = round(max(0.0, ind["alpha_since_news"] / usual) * 100) if usual else None

    fund = get_fund(sym, cache)
    peers = peers_of(sym, peer_table)
    peer_funds = [get_fund(p, cache) for p in peers] if fund else []
    q_score, q_rows, q_sum = quality(fund, peer_funds) if fund else (None, [], None)
    pe_peers = [pf["pe"] for pf in peer_funds if pf and pf.get("pe")]
    pe_peer = round(statistics.median(pe_peers), 1) if len(pe_peers) >= 2 else None
    pe = fund["pe"] if fund else None

    raw_timing = timing_score(ind, priced_in, ind["alpha_since_news"])
    t_score = raw_timing if usual else min(6.5, raw_timing)
    conv = classify_conviction(ind, r["heat"], high_heat_cutoff)

    return {
        "symbol": sym,
        "name": names.get(sym, sym),
        "sector": sector_of(sym, peer_table, fund),
        "event": r["event"],
        "mode": mode,
        "mentions": max(1, round(r["mentions"])),
        "sources": len(r["sources"]),
        "heat": r["heat"],
        "news_age_days": max(0, (datetime.now(timezone.utc) - r["first"]).days),
        "usual_move": usual,
        "priced_in": priced_in,
        **ind,
        "conviction_tag": conv,
        "timing_score": t_score,
        "quality_score": q_score,
        "quality": q_rows,
        "quality_summary": q_sum,
        "metrics": build_spider_metrics(q_rows, pe, pe_peer),
        "peers": peers,
        "pe": pe,
        "pe_peer": pe_peer,
        "series": [round(float(v) / base * 100, 2) for v in tail["Close"]],
        "news_index": news_ix,
        "candles": candles,
        "candle_news_index": candle_news_ix,
        "headlines": [
            {
                "title": a["title"], "source": a["source"], "link": a["link"],
                "published": a["published"].isoformat(), "roundup": a["roundup"],
            }
            for a in sorted(r["headlines"], key=lambda a: a["published"], reverse=True)[:6]
        ],
    }



def get_market_breadth(universe, peer_table):
    """Calculate breadth only from official NSE bhavcopy closes on a common session."""
    from zoneinfo import ZoneInfo
    from scripts.collect_eod_prices import fetch_bhavcopy, parse_bhavcopy, prime_nse_session

    symbols = {
        str(value).strip().upper()
        for value in universe["SYMBOL"].dropna().tolist()
        if str(value).strip()
    }
    names = dict(zip(universe["SYMBOL"].astype(str).str.upper(), universe["NAME OF COMPANY"].astype(str)))
    sectors = {}
    if peer_table is not None and "Symbol" in peer_table.columns and "Industry" in peer_table.columns:
        sectors = dict(zip(peer_table["Symbol"].astype(str).str.upper(), peer_table["Industry"].astype(str)))

    # Do not mix Yahoo's per-symbol latest dates. Every percentage below is
    # based on the same official NSE trading session and its official previous close.
    session = requests.Session()
    prime_nse_session(session)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    candidate_days = [
        today - timedelta(days=offset)
        for offset in range(15)
        if (today - timedelta(days=offset)).weekday() < 5
    ]
    sessions = []
    for day in candidate_days:
        try:
            fmt, csv_text = fetch_bhavcopy(session, day)
            if csv_text is None:
                continue
            frame, stats = parse_bhavcopy(csv_text, day)
            frame = frame[frame["series"].astype(str).str.upper() == "EQ"].copy()
            if frame.empty:
                print(f"  NSE breadth {day}: no EQ rows after validation")
                continue
            sessions.append((day, frame))
            print(f"  NSE breadth {day}: {len(frame)} validated EQ rows ({fmt})")
            if len(sessions) >= 2:
                break
        except Exception as exc:
            print(f"  NSE breadth {day} unavailable/invalid: {exc}")
        time.sleep(0.25)

    if len(sessions) < 2:
        print("  market breadth unavailable: fewer than two validated official NSE sessions")
        return {
            "as_of": sessions[0][0].isoformat() if sessions else None,
            "previous_as_of": None, "price_source": "NSE official bhavcopy",
            "universe_count": len(symbols), "valid_count": 0, "coverage_pct": 0,
            "advances": 0, "declines": 0, "unchanged": 0, "stocks": [],
            "error": "Two validated NSE sessions are required; breadth is intentionally withheld.",
        }

    latest_day, latest_frame = sessions[0]
    prior_closes = {}
    previous_day = sessions[1][0].isoformat() if len(sessions) > 1 else None
    if len(sessions) > 1:
        prior_frame = sessions[1][1]
        prior_closes = dict(zip(
            prior_frame["symbol"].astype(str).str.upper(),
            pd.to_numeric(prior_frame["close"], errors="coerce"),
        ))

    rows = []
    for record in latest_frame.itertuples(index=False):
        symbol = str(record.symbol).strip().upper()
        if symbol not in symbols:
            continue
        latest = pd.to_numeric(record.close, errors="coerce")
        official_previous = getattr(record, "previous_close", None)
        previous = pd.to_numeric(official_previous, errors="coerce")
        if pd.isna(previous) or float(previous) <= 0:
            previous = prior_closes.get(symbol)
        if pd.isna(latest) or pd.isna(previous) or float(latest) <= 0 or float(previous) <= 0:
            continue
        latest, previous = float(latest), float(previous)
        change = (latest / previous - 1) * 100
        if not math.isfinite(change):
            continue
        rows.append({
            "symbol": symbol,
            "name": names.get(symbol, symbol),
            "sector": sectors.get(symbol, "Other / unclassified"),
            "price": _clean_num(latest, 2),
            "previous_close": _clean_num(previous, 2),
            "change_pct": _clean_num(change, 2),
            "as_of": latest_day.isoformat(),
            "previous_as_of": previous_day,
        })

    rows.sort(key=lambda item: item["change_pct"], reverse=True)
    advances = sum(1 for item in rows if item["change_pct"] > 0.05)
    declines = sum(1 for item in rows if item["change_pct"] < -0.05)
    unchanged = len(rows) - advances - declines
    print(f"  official NSE market breadth: {len(rows)}/{len(symbols)} symbols; session {latest_day}")
    return {
        "as_of": latest_day.isoformat(),
        "previous_as_of": previous_day,
        "price_source": "NSE official bhavcopy",
        "change_method": "NSE close versus official previous close; common trading session",
        "universe_count": len(symbols),
        "valid_count": len(rows),
        "coverage_pct": _clean_num(len(rows) / len(symbols) * 100, 1) if symbols else 0,
        "advances": advances,
        "declines": declines,
        "unchanged": unchanged,
        "stocks": rows,
    }


def get_upcoming_market_events():
    """Verified dated events from official RBI and NSE notices; expired dates are omitted."""
    events = [
        {
            "date": "2026-12-18",
            "title": "RBI MPC meeting minutes",
            "category": "RBI · Monetary policy",
            "detail": "Minutes from the December 2–4, 2026 Monetary Policy Committee meeting.",
            "source": "Reserve Bank of India",
            "url": "https://www.rbi.org.in/scripts/bs_pressreleasedisplay.aspx?prid=64116",
        },
        {
            "date": "2026-12-25",
            "title": "NSE trading holiday · Christmas",
            "category": "NSE · Trading calendar",
            "detail": "Equity and equity-derivatives markets closed.",
            "source": "National Stock Exchange of India",
            "url": "https://nsearchives.nseindia.com/content/circulars/CMTR71775.pdf",
        },
        {
            "date": "2027-02-03",
            "end_date": "2027-02-05",
            "title": "RBI Monetary Policy Committee",
            "category": "RBI · Monetary policy",
            "detail": "Scheduled three-day MPC meeting; policy decision expected on the final day.",
            "source": "Reserve Bank of India",
            "url": "https://www.rbi.org.in/Scripts/FS_Overview.aspx?fn=2752",
        },
    ]
    today = datetime.now(timezone.utc).date().isoformat()
    return [event for event in events if event.get("end_date", event["date"]) >= today]



def main():
    universe = load_universe()
    print(f"{len(universe)} companies in the universe")
    index, regex, first_index = build_index(universe)
    names = dict(zip(universe["SYMBOL"], universe["NAME OF COMPANY"]))

    articles, feed_telemetry = fetch_articles()
    print(f"{len(articles)} articles from the last {LOOKBACK_DAYS} days")
    ranked_all = rank_companies(articles, index, regex, first_index)

    nifty_hist = get_history("^NSEI", period="1y")
    market = get_market_regime(nifty_hist)
    market["indices"] = get_index_snapshots(nifty_hist)

    # Load, grade & calibrate history before scoring today's stocks
    history_rows = load_history_rows()
    usual_map, calibrated = grade_and_calibrate(history_rows, nifty_hist)

    cache = {}
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, encoding="utf-8") as f:
                cache = json.load(f)
        except Exception:
            cache = {}

    peer_table = load_peers_table()

    # Full-universe daily returns are separate from news-ranked stock research.
    breadth = get_market_breadth(universe, peer_table)
    market["breadth"] = breadth
    market["events"] = get_upcoming_market_events()

    # Determine top-quartile heat cutoff for "Retail Spike" classification
    top_ranked = ranked_all[:TOP_N]
    heats = sorted(r["heat"] for _, r in top_ranked)
    high_heat_cutoff = heats[int(len(heats) * 0.75)] if heats else 20

    stocks = []
    for sym, r in top_ranked:
        rec = build_stock_record(sym, r, names, nifty_hist, usual_map, cache, peer_table, high_heat_cutoff, "heat")
        if rec:
            stocks.append(rec)

    # Scan remaining matched companies for Silent Catalysts ("Hidden Gems")
    silent_stocks = []
    heat_syms = {s["symbol"] for s in stocks}
    silent_pool = [
        (sym, r) for sym, r in ranked_all[TOP_N:]
        if sym not in heat_syms and 1 <= round(r["mentions"]) <= 2 and r["event"] != "Other"
    ][:SILENT_CANDIDATES]

    for sym, r in silent_pool:
        if len(silent_stocks) >= SILENT_MAX:
            break
        rec = build_stock_record(sym, r, names, nifty_hist, usual_map, cache, peer_table, high_heat_cutoff, "silent")
        if not rec:
            continue
        q_ok = rec["quality_score"] is None or rec["quality_score"] >= 6.5
        pi_ok = rec["priced_in"] is None or rec["priced_in"] < 30
        if q_ok and pi_ok:
            silent_stocks.append(rec)

    stamp = datetime.now(timezone.utc).isoformat()
    history_rows = append_new_history(history_rows, stocks + silent_stocks, stamp)
    save_history_rows(history_rows)
    scorecard = build_scorecard(history_rows, calibrated)

    out = {
        "generated_at": stamp,
        "universe_count": len(universe),
        "market": market,
        "usual_moves": usual_map,
        "telemetry": feed_telemetry,
        "scorecard": scorecard,
        "stocks": stocks,
        "silent_stocks": silent_stocks,
    }
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(_json_safe(out), f, indent=2, ensure_ascii=False, allow_nan=False)
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f)

    print(f"wrote data.json with {len(stocks)} heat stocks + {len(silent_stocks)} silent catalysts")


if __name__ == "__main__":
    main()
