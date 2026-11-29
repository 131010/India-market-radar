"""
India Market Radar - data job, step 1.

What it does
1. Downloads the list of NSE-listed companies.
2. Reads news RSS feeds and keeps the last LOOKBACK_DAYS days.
3. Matches headlines to companies and ranks them by "heat".
4. Downloads prices for the hottest companies and computes RSI, trend,
   volume, distance from the 52 week high and the move since the news.
5. Writes data.json for the website.

Not done yet (needs a data source, see the notes in the chat):
quality score, P/E history, article summaries.

Install:  pip install feedparser pandas requests yfinance
Run:      python radar_data.py
"""
import io
import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

import feedparser
import pandas as pd
import requests

# ---- Settings you can edit -------------------------------------------------
LOOKBACK_DAYS = 3
TOP_N = 15
UA = {"User-Agent": "Mozilla/5.0 (compatible; IndiaMarketRadar/0.1)"}
EQUITY_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"

# Feed addresses change over time. Open each in a browser first; if it does
# not show XML, find the site's current RSS page and replace the address.
FEEDS = {
    "Economic Times": "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms",
    "Moneycontrol": "https://www.moneycontrol.com/rss/marketreports.xml",  # unverified, test it
    "Zerodha Pulse": "https://pulse.zerodha.com/feed.xml",  # aggregates other sites, check its terms
    "Business Standard": "https://www.business-standard.com/rss/markets-106.rss",
    "Mint": "https://www.livemint.com/rss/markets",
}

# Short names that headlines use. Add to this as you spot misses.
ALIASES = {
    "L&T": "LT", "Larsen": "LT", "HAL": "HAL", "Airtel": "BHARTIARTL",
    "Sun Pharma": "SUNPHARMA", "SBI": "SBIN", "HDFC Bank": "HDFCBANK",
    "ICICI Bank": "ICICIBANK", "Infosys": "INFY", "TCS": "TCS",
    "Reliance": "RELIANCE", "Tata Motors": "TATAMOTORS", "M&M": "M&M",
    "SBI Life": "SBILIFE", "Marathon Nextgen": "MARATHON", "BEL": "BEL", "Bharat Electronics": "BEL",
}

# Words too generic to identify a company on their own.
GENERIC = {"india", "indian", "bank", "power", "steel", "global", "national",
           "united", "bharat", "general", "new", "first", "tata", "adani",
           "birla", "reliance", "state", "central", "industries", "finance"}

# Template pages that are not news (for example "HDFC Bank Share Price Highlights").
NOISE_TITLES = re.compile(r"(share price highlights|stock price history|share price today|"
                          r"stock price today|live updates|live blog|horoscope)", re.I)

# A headline must contain at least one business or market word to count as
# material news. This removes sports, entertainment and lifestyle stories that
# merely contain a company name (for example a marathon sponsored by a group).
MATERIAL = re.compile(
    r"\b(shares?|stocks?|equity|share price|stock price|order|orders|contract|wins?|bags?|secures?|"
    r"profit|loss|results|earnings|revenue|sales|margins?|dividend|bonus|split|buyback|stake|deal|"
    r"acquires?|acquisition|merger|demerger|takeover|ipo|qip|raises?|fund ?raise|debt|loan|rating|"
    r"upgrade|downgrade|target|brokerage|buy|sell|accumulate|rally|rallies|surge|surges|jumps?|slump|"
    r"slumps|plunge|plunges|falls?|gains?|tumbles?|soars?|record date|sebi|rbi|regulator|usfda|"
    r"approval|approves|probe|penalty|tariff|capex|guidance|outlook|growth|nifty|sensex|market cap|"
    r"valuation|promoter|block deal|bulk deal|pledge|nclt|insolvency|lawsuit|fraud|investment|"
    r"expansion|plant|capacity|launch|launches|production|exports?|mou|partnership|ceo|md|chairman|"
    r"resigns|appoints|auditor|q[1-4]|fy\d+|quarter|quarterly|annual|52-week|bse|nse|analysts?)\b", re.I)

# Headlines that list many stocks are market roundups, not news about one company.
ROUNDUP = re.compile(r"(stocks? to (watch|buy|bet)|\bamong \d+|\b\d+ (small|micro|mid|large)?-?\s?cap stocks|"
                     r"\b\d+ stocks|best \d|top \d|top stocks|stocks that|stocks with gains|stocks hitting|"
                     r"gainers|losers|stocks in focus|stock picks|corporate actions this week)", re.I)
INCLUDE_ROUNDUP_ONLY = False  # True would also show companies that appear only in roundups

# Ordinary words that are also the first word of a company name. These are
# never used on their own to identify a company.
COMMON = {"share", "shares", "stock", "stocks", "silver", "gold", "dollar", "investment",
          "invest", "asset", "future", "capital", "energy", "digital", "premier", "prime",
          "nation", "market", "markets", "trade", "trading", "world", "universal", "modern",
          "marathon", "royal", "super", "smart", "great", "sector", "city", "fund", "funds", "money",
          "bengal", "kerala", "punjab", "gujarat", "rajasthan", "mumbai", "delhi", "kolkata",
          "chennai", "hyderabad", "bangalore", "karnataka", "andhra", "assam", "tamil",
          "himachal", "haryana", "odisha", "bihar", "mysore", "madras", "bombay", "deccan"}

# Words that usually start the second half of a different company name. If a
# single-word match is followed by one of these, it is probably another company
# (for example "Indus Finance" is not "Indus Towers").
OTHER_CO_WORDS = {"finance", "bank", "industries", "motors", "steel", "power", "energy", "pharma",
                  "technologies", "textiles", "foods", "cement", "chemicals", "capital", "securities",
                  "insurance", "housing", "infra", "infrastructure", "ventures", "enterprises",
                  "holdings", "logistics", "metals", "paper", "sugar", "fertilisers", "tubes"}

# Never treat a short name as a match when one of these words follows it,
# for example "SBI Life" must not count as the bank.
NOT_FOLLOWED = r"(?!\s+(?:life|cards?|general|mutual|funds?|amc))"

# Placeholder "usual reaction" per event type, in percent. These are guesses
# and must be replaced by numbers measured from past events (backtest).
# "Price move" has no estimate on purpose: it describes a reaction, not a cause.
USUAL_MOVE = {"Order win": 6, "Results": 6, "Regulatory": 5, "Block deal": 3, "Capital action": 3,
              "Fundraise": 3, "M&A or stake": 4, "Analyst view": 2.5, "Policy or tariff": 3.5,
              "Management": 4, "Expansion": 3, "Price move": None}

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
        c = clean_name(name)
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


# ---- News ------------------------------------------------------------------
def fetch_articles():
    cutoff = datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)
    seen, out = set(), []
    for source, url in FEEDS.items():
        feed = feedparser.parse(url, request_headers=UA)
        if not feed.entries:
            print(f"  warning: no entries from {source} ({url})")
        for e in feed.entries:
            ts = e.get("published_parsed") or e.get("updated_parsed")
            if not ts:
                continue
            when = datetime(*ts[:6], tzinfo=timezone.utc)
            title = e.get("title", "").strip()
            if when < cutoff or not title or title.lower() in seen or NOISE_TITLES.search(title):
                continue
            seen.add(title.lower())
            out.append({"title": title, "summary": e.get("summary", ""),
                        "link": e.get("link", ""), "source": source, "published": when})
    return out


def rank_companies(articles, index, regex, first_index):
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
                r = agg.setdefault(s, {"mentions": 0.0, "sources": set(), "first": a["published"],
                                       "events": Counter(), "headlines": [], "specific": 0})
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
    return sorted(agg.items(), key=lambda kv: -kv[1]["heat"])[:TOP_N]


# ---- Prices and indicators ---------------------------------------------------
def rsi(close, n=14):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return float((100 - 100 / (1 + up / dn)).iloc[-1])


def indicators(hist, news_date):
    close, vol = hist["Close"], hist["Volume"]
    last = float(close.iloc[-1])
    dates = pd.to_datetime(hist.index).tz_localize(None).normalize()
    before = close[dates < pd.Timestamp(news_date.date())]
    base = float(before.iloc[-1]) if len(before) else float(close.iloc[0])
    return {
        "price": round(last, 2),
        "rsi": round(rsi(close), 1),
        "d50": round(float((last / close.rolling(50).mean().iloc[-1] - 1) * 100), 1) if len(close) >= 50 else None,
        "d200": round(float((last / close.rolling(200).mean().iloc[-1] - 1) * 100), 1) if len(close) >= 200 else None,
        "high_gap": round(float((1 - last / close.tail(252).max()) * 100), 1),
        "volume_x": round(float(vol.iloc[-1] / vol.tail(21).iloc[:-1].mean()), 1),
        "move_since_news": round((last / base - 1) * 100, 1),
    }


def timing_score(ind, priced_in, move):
    """Starting rules only. Backtest these before trusting them."""
    s = 4.0
    r = ind["rsi"]
    s += 1.5 if 40 <= r < 65 else 0 if r < 75 else -2
    d50 = ind["d50"]
    if d50 is not None:
        s += 1.5 if 0 <= d50 < 12 else -0.5 if d50 >= 12 else -1.5
    if ind["d200"] is not None and ind["d200"] > 0:
        s += 1
    if ind["volume_x"] >= 1.5:
        s += 1
    if priced_in is not None:  # only when the event type has a usual reaction
        s += -0.5 if move < 0 else 2 if priced_in < 40 else 0 if priced_in < 85 else -2
    return round(max(0, min(10, s)), 1)


def get_history(symbol):
    import yfinance as yf
    h = yf.Ticker(symbol + ".NS").history(period="1y", interval="1d", auto_adjust=False)
    return h if len(h) > 30 else None


def log_history(stocks, stamp):
    """Append today's picks to history.csv. After a few weeks this file is used
    to measure how stocks really reacted to each type of news."""
    import csv, os
    new = not os.path.exists("history.csv")
    with open("history.csv", "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["run_at", "symbol", "event", "first_news_utc", "price", "move_since_news", "priced_in"])
        for st in stocks:
            first = min(h["published"] for h in st["headlines"])
            w.writerow([stamp, st["symbol"], st["event"], first, st["price"],
                        st["move_since_news"], st["priced_in"]])


# ---- Fundamentals (Yahoo Finance annual statements) ---------------------------
import os
import statistics
import time

CACHE_FILE = "fundamentals_cache.json"
CACHE_DAYS = 30
PEERS = 4
NIFTY500_URL = "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv"
LOWER_IS_BETTER = {"Debt to equity"}
UNITS = {"Debt to equity": "\u00d7", "Cash flow \u00f7 profit": "\u00d7"}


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
    inc, bs, cf = safe(lambda: t.financials), safe(lambda: t.balance_sheet), safe(lambda: t.cashflow)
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
        series = {"Return on equity": _ratio(ni, eq, 100, True), "Return on assets": _ratio(ni, assets, 100, True),
                  "Net profit margin": _ratio(ni, rev, 100, True)}
    else:
        series = {"ROCE": _ratio(ebit, cap, 100, True), "Debt to equity": _ratio(debt, eq, 1, True),
                  "Cash flow \u00f7 profit": _ratio(ocf, ni, 1, True), "Operating margin": _ratio(opinc, rev, 100, True)}
    pe = info.get("trailingPE")
    return {"fin": fin, "series": series, "industry": info.get("industry"),
            "pe": round(float(pe), 1) if isinstance(pe, (int, float)) and pe > 0 else None}


def get_fund(symbol, cache):
    c = cache.get(symbol)
    if c and (datetime.now() - datetime.fromisoformat(c["date"])).days < CACHE_DAYS:
        return c["data"]
    try:
        data = fetch_fundamentals(symbol)
        time.sleep(0.4)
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


def peers_of(symbol, table):
    if table is None or symbol not in set(table["Symbol"]):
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
            to += 1; mx += 1
            if better(now, own):
                bo += 1; pts += 1
        if peer is not None:
            tp += 1; mx += 1
            if better(now, peer):
                bp += 1; pts += 1
        rows.append({"label": label, "now": now, "own": own, "own_years": len(past), "peer": peer,
                     "hi": hi, "unit": UNITS.get(label, "%")})
    if mx < 3:
        return None, rows, None
    score = 10 * pts / mx
    labels = {r["label"]: r["now"] for r in rows}
    if any(labels.get(k, 1) < 0 for k in ("ROCE", "Return on equity")):
        score = min(score, 3)
    if labels.get("Debt to equity", 0) > 2.5:
        score -= 1
    return round(max(0, min(10, score)), 1), rows, {"bo": bo, "to": to, "bp": bp, "tp": tp}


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


def main():
    universe = load_universe()
    print(f"{len(universe)} companies in the universe")
    index, regex, first_index = build_index(universe)
    names = dict(zip(universe["SYMBOL"], universe["NAME OF COMPANY"]))

    articles = fetch_articles()
    print(f"{len(articles)} articles from the last {LOOKBACK_DAYS} days")
    ranked = rank_companies(articles, index, regex, first_index)

    cache = json.load(open(CACHE_FILE)) if os.path.exists(CACHE_FILE) else {}
    peer_table = load_peers_table()
    stocks = []
    for sym, r in ranked:
        hist = get_history(sym)
        if hist is None:
            print("  no price history for", sym)
            continue
        ind = indicators(hist, r["first"])
        tail = hist.tail(16)
        base = float(tail["Close"].iloc[0])
        tail_dates = pd.to_datetime(tail.index).tz_localize(None).normalize()
        news_ix = next((i for i, d in enumerate(tail_dates) if d >= pd.Timestamp(r["first"].date())), 15)
        usual = USUAL_MOVE.get(r["event"])
        priced_in = round(max(0, ind["move_since_news"] / usual) * 100) if usual else None
        fund = get_fund(sym, cache)
        peers = peers_of(sym, peer_table)
        peer_funds = [get_fund(p, cache) for p in peers] if fund else []
        q_score, q_rows, q_sum = quality(fund, peer_funds) if fund else (None, [], None)
        pe_peers = [pf["pe"] for pf in peer_funds if pf and pf.get("pe")]
        stocks.append({
            "symbol": sym, "name": names.get(sym, sym), "event": r["event"],
            "mentions": round(r["mentions"]), "sources": len(r["sources"]), "heat": r["heat"],
            "news_age_days": (datetime.now(timezone.utc) - r["first"]).days,
            "usual_move": usual, "priced_in": priced_in, **ind,
            "timing_score": (timing_score(ind, priced_in, ind["move_since_news"]) if usual
                             else min(6.5, timing_score(ind, priced_in, ind["move_since_news"]))),
            "quality_score": q_score, "quality": q_rows, "quality_summary": q_sum, "peers": peers,
            "pe": fund["pe"] if fund else None,
            "pe_peer": round(statistics.median(pe_peers), 1) if len(pe_peers) >= 2 else None,
            "series": [round(float(v) / base * 100, 2) for v in tail["Close"]],
            "news_index": news_ix,
            "headlines": [{"title": a["title"], "source": a["source"], "link": a["link"],
                           "published": a["published"].isoformat(), "roundup": a["roundup"]}
                          for a in sorted(r["headlines"], key=lambda a: a["published"], reverse=True)[:6]],
        })
    out = {"generated_at": datetime.now(timezone.utc).isoformat(), "stocks": stocks}
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    json.dump(cache, open(CACHE_FILE, "w"))
    log_history(stocks, out["generated_at"])
    print(f"wrote data.json with {len(stocks)} stocks")


if __name__ == "__main__":
    main()
