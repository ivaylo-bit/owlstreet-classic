#!/usr/bin/env python3
"""Owlstreet prototype: fetch free market data into site/data.js.

Sources (all free, no API key):
  - Economic calendar from official sources only: central banks and national statistics agencies
    (see calendar_sources.py for the list, the credit each one asks for, and the dates typed in by hand)
  - Bank holidays for the calendar's eight currencies from official lists and rules (holiday_sources.py)
  - ECB euro reference rates (daily history)
  - CoinGecko public API (top coins + 1y daily prices)
  - News headlines from central banks, statistics agencies and governments (NEWS_FEEDS below)
  - SEC EDGAR (company info, filings, XBRL financial facts, past and expected earnings dates)

Run:  python3 build_data.py   (writes site/data.js next to index.html)
"""
import concurrent.futures, csv, email.utils, gzip, hashlib, html, io, json, os, re, shutil, subprocess, sys, threading, time, zipfile
import datetime as dt
import urllib.error, urllib.parse, urllib.request
from zoneinfo import ZoneInfo

import calendar_sources
import holiday_sources

UA = "Owlstreet-prototype (research use)"
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "docs", "data.js")
SOFIA = ZoneInfo("Europe/Sofia")


def get(url, tries=4, data=None, ctype=None):
    """GET, or POST when data is given (with ctype as its Content-Type)."""
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, "Accept-Encoding": "identity",
                                                                  **({"Content-Type": ctype} if ctype else {})})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except Exception as e:
            print("  retry", url, e, file=sys.stderr)
            time.sleep(20 * (i + 1))
    raise RuntimeError("failed " + url)


# How the site names and describes where economic events come from. The sources, their credits and the
# events themselves are in calendar_sources.py.
CALENDAR_SRC = {"name": "official sources", "note": "Times and actual figures come from the central banks and "
                "statistics agencies themselves. There are no forecasts, because official sources don't publish them."}


def economic():
    """Economic events from official sources. Reuses the last run's copy for any source that fails."""
    path = os.path.join(CACHE, "economic.json")
    old = json.load(open(path))["v"] if os.path.exists(path) else None
    return calendar_sources.build(get, old)


HIST_FX = ("USD", "JPY", "GBP", "CHF", "AUD", "NZD", "CAD")


def ecb():
    z = zipfile.ZipFile(io.BytesIO(get("https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip")))
    text = z.read(z.namelist()[0]).decode()
    rd = list(csv.DictReader(io.StringIO(text)))
    keep = [k.strip() for k in rd[0].keys() if k.strip() and k.strip() != "Date"]
    series = {k: [] for k in keep}
    for r in rd:
        d = r["Date"].strip()
        for k in keep:
            v = (r.get(k) or r.get(" " + k) or "").strip()
            if v and v != "N/A":
                series[k].append([d, float(v)])
    # Every day since 1999 for the currencies the Market page lists, for its charts' All time (hist.json); data.js keeps 3 years.
    json.dump({k: sorted(series[k]) for k in HIST_FX if series.get(k)}, open(os.path.join(CACHE, "fx_full.json"), "w"))
    cutoff = (dt.date.today() - dt.timedelta(days=3 * 365)).isoformat()
    return {k: sorted(x for x in v if x[0] >= cutoff) for k, v in series.items() if len(v) > 100}


def crypto():
    top = json.loads(get("https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&order=market_cap_desc&per_page=15&page=1&price_change_percentage=24h,7d&sparkline=true"))
    coins = [{"id": c["id"], "sym": c["symbol"].upper(), "name": c["name"], "price": c["current_price"],
              "cap": c["market_cap"], "vol": c["total_volume"], "ch24": c.get("price_change_percentage_24h"),
              "ch7": c.get("price_change_percentage_7d_in_currency")} for c in top]
    # The last 7 days, one price an hour (CoinGecko's sparkline), for the coins and the gold and silver tokens:
    # the 1D and 1W trend lines on Owlstreet Classic's Market page.
    hourly7 = {}
    try:
        time.sleep(8)
        metals = json.loads(get("https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&ids=pax-gold,kinesis-silver&sparkline=true"))
    except Exception as e:
        print("  skip gold and silver day", e, file=sys.stderr)
        metals = []
    for c in top + metals:
        hourly = [x for x in ((c.get("sparkline_in_7d") or {}).get("price") or []) if x]
        if len(hourly) >= 25:
            hourly7[c["id"]] = [float(f"{x:.6g}") for x in hourly[-169:]]
    hist = {}
    for cid in ["bitcoin", "ethereum", "solana", "pax-gold", "kinesis-silver"]:
        time.sleep(8)
        try:
            d = json.loads(get(f"https://api.coingecko.com/api/v3/coins/{cid}/market_chart?vs_currency=usd&days=365&interval=daily"))
        except Exception as e:
            print("  skip", cid, e, file=sys.stderr)
            continue
        seen = {}
        for ms, p in d["prices"]:
            day = dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).date().isoformat()
            seen[day] = round(p, 4)
        hist[cid] = sorted(seen.items())
    # The last 24 hours, one price every 5 minutes (CoinGecko's 1-day chart), for the coins Owlstreet Classic lists
    # (the first 8 that are not stablecoins or wrapped tokens) and the gold and silver tokens: the 1D trend line.
    # When CoinGecko turns two calls in a row away, the rest keep the line of the run before.
    STABLE = {"USDT", "USDC", "USDS", "USDE", "DAI", "FDUSD", "PYUSD", "USD1", "BUIDL", "LEO", "WBTC", "STETH", "WSTETH",
              "WEETH", "WBETH", "FIGR_HELOC", "BSC-USD", "USDT0", "SUSDE", "CBBTC"}
    five, btc, no = {}, {}, 0
    for cid in [c["id"] for c in coins if c["sym"] not in STABLE][:8] + ["pax-gold", "kinesis-silver"]:
        time.sleep(12)  # CoinGecko's free API turns away quicker calls
        try:
            d = json.loads(get(f"https://api.coingecko.com/api/v3/coins/{cid}/market_chart?vs_currency=usd&days=1", tries=2))
        except Exception as e:
            print("  skip 5-minute prices from", cid, e, file=sys.stderr)
            no += 1
            if no > 1:
                break
            continue
        no = 0
        prices = [p for _, p in d.get("prices") or [] if p]
        if len(prices) >= 100:
            five[cid] = [float(f"{p:.6g}") for p in prices]
        if cid == "bitcoin":
            btc["usd"] = {int(t // 1000): p for t, p in d.get("prices") or [] if p}
    # Currencies every 5 minutes for the last 24 hours, worked out from CoinGecko's Bitcoin price in each currency at
    # the same moment (BTC in USD / BTC in EUR = EUR/USD): the rates CoinGecko converts with, within about 0.1% of
    # traded rates. The ECB publishes one reference rate a day. Owlstreet Classic draws them as the 1D trend line.
    for cur in ([] if "usd" in btc else ["usd"]) + ["eur", "gbp", "jpy", "chf", "aud", "nzd", "cad"]:
        time.sleep(12)
        try:
            d = json.loads(get(f"https://api.coingecko.com/api/v3/coins/bitcoin/market_chart?vs_currency={cur}&days=1", tries=2))
        except Exception as e:
            print("  skip 5-minute exchange rates from", cur, e, file=sys.stderr)
            break
        btc[cur] = {int(t // 1000): p for t, p in d.get("prices") or [] if p}
    fx = {}
    for pair in ["EUR/USD", "GBP/USD", "USD/JPY", "USD/CHF", "AUD/USD", "NZD/USD", "USD/CAD", "EUR/GBP", "EUR/JPY", "EUR/CHF"]:
        base, quote = pair.lower().split("/")
        if base in btc and quote in btc:
            ts = sorted(set(btc[base]) & set(btc[quote]))
            if len(ts) >= 100:
                fx[pair] = [float(f"{btc[quote][t] / btc[base][t]:.6g}") for t in ts]
    return keep_coins(coins, hist, hourly7, five, fx)


def steady(v, lim):
    """Which of these prices to keep. Gold and silver are thinly traded tokens, and CoinGecko now and then shows a wrong
    price for an hour or so (silver at 67 instead of 42 on 23 Dec 2026). The prices are cut where one jumps more than lim
    from the one before, and only the parts in line with the longest one stay. The same as steady() in docs/index.html."""
    off = lambda a, b: max(a / b, b / a) > 1 + lim
    parts = []
    for i, x in enumerate(v):
        if i and not off(x, v[i - 1]):
            parts[-1][1] = i
        else:
            parts.append([i, i])
    ok = [False] * len(v)
    if not parts:
        return ok
    m = max(range(len(parts)), key=lambda i: parts[i][1] - parts[i][0])
    for way, near, far in ((parts[m:], 0, 1), (parts[m::-1], 1, 0)):
        last = v[parts[m][near]]
        for p in way:
            if not off(v[p[near]], last):
                ok[p[0]:p[1] + 1] = [True] * (p[1] - p[0] + 1)
                last = v[p[far]]
    return ok


def steady_metals(hist, hourly7, five):
    """Takes the wrong prices out of gold and silver: every 5 minutes, every hour and every day. Today's price of the day
    is the newest right one."""
    for cid in ("pax-gold", "kinesis-silver"):
        for part, lim in ((five, .12), (hourly7, .2)):
            if part.get(cid):
                part[cid] = [x for x, k in zip(part[cid], steady(part[cid], lim)) if k]
        if hist.get(cid):
            days = [list(x) for x in hist[cid]]
            ok = steady([p for _, p in days], .35)
            if not ok[-1] and five.get(cid):
                days[-1][1], ok[-1] = five[cid][-1], True
            hist[cid] = [x for x, k in zip(days, ok) if k]


def keep_coins(coins, hist, hourly7, five, fx):
    """Fills what CoinGecko refused this time from earlier runs: the year of daily prices, and lines of the day that are under 3 hours old."""
    path, now = os.path.join(CACHE, "crypto.json"), dt.datetime.now(SOFIA)
    read = {k: now.isoformat(timespec="minutes") for k in [*five, *fx]}  # when each line of the day was read
    old = json.load(open(path)) if os.path.exists(path) else {}
    if old.get("v") and old.get("at"):
        _, h, _, f, x, was = [*old["v"], *[None] * 6][:6]
        was = was or {}
        age = lambda k: now - dt.datetime.fromisoformat(was.get(k, old["at"]))
        shown = {c["id"] for c in coins} | {"pax-gold", "kinesis-silver"}
        hist = {**{k: v for k, v in (h or {}).items() if v and (now.date() - dt.date.fromisoformat(v[-1][0])).days < 3}, **hist}
        for new, had in ((five, f or {}), (fx, x or {})):
            for k, v in had.items():
                if k not in new and (k in shown or "/" in k) and age(k) < dt.timedelta(hours=3):
                    new[k], read[k] = v, was.get(k, old["at"])
    steady_metals(hist, hourly7, five)
    return coins, hist, hourly7, five, fx, read


# US Treasury yields, from the Treasury's own daily tables (public, no key). Kept in data.js under "fred", where the
# daily prices from FRED used to be; nothing is read from FRED any more (oil, gas and uranium were taken off on 21 Dec 2026).
YIELDS = {"DTB3": "US 3-month bill yield", "DGS2": "US 2-year yield", "DGS10": "US 10-year yield", "DGS30": "US 30-year yield",
          "T10Y2Y": "US 10Y minus 2Y spread"}


def yields():
    path, today = os.path.join(CACHE, "yields.json"), dt.date.today()
    old = (json.load(open(path)).get("v") or {}) if os.path.exists(path) else {}
    have = {sid: dict(old[sid]["s"]) if sid in old else {} for sid in YIELDS}
    first = today.year if have["DGS10"] and max(have["DGS10"]) >= f"{today.year}-01" else today.year - 1 if have["DGS10"] else today.year - 3
    for y in range(first, today.year + 1):
        for kind, cols in [("yield_curve", {"DGS2": "2 Yr", "DGS10": "10 Yr", "DGS30": "30 Yr"}), ("bill_rates", {"DTB3": "13 WEEKS BANK DISCOUNT"})]:
            text = get(f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{y}/all?type=daily_treasury_{kind}&field_tdr_date_value={y}&page&_format=csv").decode()
            for r in csv.DictReader(io.StringIO(text)):
                m, d, yy = r["Date"].split("/")
                for sid, col in cols.items():
                    if r.get(col):
                        have[sid][f"{yy}-{m}-{d}"] = float(r[col])
                if kind == "yield_curve" and r.get("2 Yr") and r.get("10 Yr"):
                    have["T10Y2Y"][f"{yy}-{m}-{d}"] = round(float(r["10 Yr"]) - float(r["2 Yr"]), 2)
    since = (today - dt.timedelta(days=3 * 365)).isoformat()
    return {sid: {"name": name, "group": "Rates", "unit": "%", "src": "US Treasury", "own": 1, "s": sorted([d, v] for d, v in have[sid].items() if d >= since)}
            for sid, name in YIELDS.items()}






def history(data):
    """docs/hist.json, which the Market page loads only for a chart's All time: every ECB reference rate since 1999,
    the Treasury's daily yields since 1990 (3-month bills since 2002) and the coins' and the gold and silver tokens'
    daily prices. CoinGecko's free feed only goes back 365 days, so those are kept from run to run and grow by a day
    each day. Each part keeps its last copy when its source doesn't answer."""
    load = lambda n: json.load(open(os.path.join(CACHE, n))) if os.path.exists(os.path.join(CACHE, n)) else {}
    fx = load("fx_full.json")
    ys = {k: dict(v) for k, v in load("yields_full.json").items()}
    for sid, v in (data.get("fred") or {}).items():
        ys.setdefault(sid, {}).update(dict(v["s"]))
    # The years still missing, newest first: about 60 small tables the first time, then none.
    years = sorted({int(d[:4]) for d in ys.get("DGS10", {})})
    first = years[0] if years else dt.date.today().year
    for y in range(first - 1, 1989, -1):
        try:
            for kind, cols in [("yield_curve", {"DGS2": "2 Yr", "DGS10": "10 Yr", "DGS30": "30 Yr"}), ("bill_rates", {"DTB3": "13 WEEKS BANK DISCOUNT"})]:
                if kind == "bill_rates" and y < 2002:
                    continue  # the Treasury's daily bill rates start in 2002
                time.sleep(1)
                text = get(f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{y}/all?type=daily_treasury_{kind}&field_tdr_date_value={y}&page&_format=csv", tries=2).decode()
                for row in csv.DictReader(io.StringIO(text)):
                    m, d, yy = row["Date"].split("/")
                    for sid, col in cols.items():
                        if row.get(col):
                            ys.setdefault(sid, {})[f"{yy}-{m}-{d}"] = float(row[col])
                    if kind == "yield_curve" and row.get("2 Yr") and row.get("10 Yr"):
                        ys.setdefault("T10Y2Y", {})[f"{yy}-{m}-{d}"] = round(float(row["10 Yr"]) - float(row["2 Yr"]), 2)
        except Exception as e:
            print("  history skip yields", y, e, file=sys.stderr)
            break
    json.dump({k: sorted(v.items()) for k, v in ys.items()}, open(os.path.join(CACHE, "yields_full.json"), "w"))
    coins = {k: dict(v) for k, v in load("coins_full.json").items()}
    for cid, v in (data.get("coin_hist") or {}).items():
        coins.setdefault(cid, {}).update(dict(v))
        if cid in ("pax-gold", "kinesis-silver"):
            days = sorted(coins[cid].items())
            coins[cid] = dict(x for x, k in zip(days, steady([p for _, p in days], .35)) if k)
    json.dump({k: sorted(v.items()) for k, v in coins.items()}, open(os.path.join(CACHE, "coins_full.json"), "w"))
    # Compact: one list of days per part, and per market its value on each of those days (null where there is none).
    def pack(series):
        days = sorted({d for s in series.values() for d in s})
        return {"days": days, "v": {k: [s.get(d) for d in days] for k, s in series.items()}}
    out = {"fx": pack({k: dict(v) for k, v in fx.items()}), "y": pack(ys), "c": pack(coins)}
    with open(os.path.join(HERE, "docs", "hist.json"), "w") as f:
        json.dump(out, f, separators=(",", ":"))
    print("history", {k: v["days"][0] if v["days"] else None for k, v in out.items()}, file=sys.stderr)


def after_split(rows):
    """Per-share figures that can be compared with today's. After a stock split, new filings repeat older
    figures adjusted for it. Anything filed before the latest split and not repeated since is left out,
    because full year minus quarters would mix the two."""
    split, last = "", {}
    for v in sorted((v for v in rows if "start" in v), key=lambda v: v["filed"]):
        old = last.get((v["start"], v["end"]))
        if old and old["filed"] >= split and abs(v["val"] - old["val"]) > .05 \
                and not (old["val"] and .7 < v["val"] / old["val"] < 1.43):
            split = v["filed"]
        last[v["start"], v["end"]] = v
    return sorted((v for v in last.values() if v["filed"] >= split), key=lambda v: v["filed"])


def three_before(end, ends):
    """The quarters that ended about 3, 6 and 9 months before a year did, or None if one is missing."""
    day = lambda k: (dt.date.fromisoformat(end) - dt.date.fromisoformat(k)).days
    out = [min((k for k in ends if abs(day(k) - n) <= 25), key=lambda k: abs(day(k) - n), default=None) for n in (91, 182, 273)]
    return out if all(out) else None


def fourth_eps(ciks):
    """EPS of a fourth quarter: a function (year end, the year's EPS, {quarter end: EPS} of the other three) that gives it.
    The year less three quarters adds up four roundings, which is often a cent off (Microsoft's June 2026 quarter came out at
    4.80 instead of 4.81). So it is the quarter's profit divided by its shares, both worked out from the filings. Only when the same
    division gives the EPS the company filed for the year and for the other three quarters, and the result is as near to the
    year less three quarters as rounding allows; otherwise it stays that. Checked on 584 fourth quarters that companies
    did file (Dec 2026): 68% to the cent, against 49%."""
    D, seen = dt.date.fromisoformat, {}

    def of(tag, unit):  # {quarter end: value}, {year end: value}, fetched when first needed
        if tag not in seen:
            seen[tag] = {}, {}
            for v in concept(ciks, tag, unit):
                n = (D(v["end"]) - D(v["start"])).days if "start" in v else 0
                if 80 <= n <= 115 or 350 <= n <= 380:
                    seen[tag][n > 115][v["end"]] = v["val"]
        return seen[tag]

    def eps(end, year, three):
        rough = round(year - sum(three.values()), 4)
        for shares in ("WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfShareOutstandingBasicAndDiluted"):
            nq, ny = of(shares, "shares")
            if not ny.get(end) or not all(nq.get(k) for k in three):
                continue
            n = 4 * ny[end] - sum(nq[k] for k in three)
            for profit in ("NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"):
                pq, py = of(profit, "USD")
                if n <= 0 or end not in py or not all(k in pq for k in three):
                    continue
                fits = abs(year - py[end] / ny[end]) <= .00501 and all(abs(v - pq[k] / nq[k]) <= .00501 for k, v in three.items())
                exact = (py[end] - sum(pq[k] for k in three)) / n
                if fits and abs(exact - rough) <= .0201:
                    cents = all(abs(v * 100 - round(v * 100)) < 1e-6 for v in (year, *three.values()))
                    return round(exact, 2 if cents else 4)
        return rough
    return eps


def periods(facts, tags, unit="USD", fourth=None):
    """Merge all tags: single quarters and fiscal years, keyed by period end date.
    Fiscal Q4 is not filed on its own (it sits in the 10-K), so it is derived as
    full year minus the three reported quarters, or by `fourth` (see fourth_eps)."""
    g = facts.get("facts", {}).get("us-gaap", {})
    day, D = dt.timedelta(days=1), dt.date.fromisoformat
    q, a, q1, a1 = {}, {}, {}, {}  # quarters and years as last filed, and as first filed
    report, by = {}, {}  # the filing a year was first in, and the years each filing has
    for tag in reversed(tags):  # earlier tags in the list win
        rows = g.get(tag, {}).get("units", {}).get(unit, [])
        new = {}, {}, {}, {}
        for v in rows if unit == "USD" else after_split(rows):
            if "start" not in v:
                continue
            days = (D(v["end"]) - D(v["start"])).days
            if 80 <= days <= 115 or 350 <= days <= 380:  # Kroger's first quarter has 16 weeks
                k = days > 115
                new[k][v["end"]] = v["val"]
                new[k + 2].setdefault(v["end"], v["val"])
                if k:
                    by.setdefault(v["accn"], {})[v["end"]] = v["val"]
                    report[v["end"]] = min(report.get(v["end"], ("9", "")), (v["filed"], v["accn"]))
        for have, more in zip((q, a, q1, a1), new):
            have.update(more)
    for end, total in a.items():
        if end in q:
            continue
        inside = three_before(end, q)
        if not inside:
            continue
        # After part of a business is sold, newer filings repeat older figures without it, but not all of them. So when a figure
        # has changed, take the year and the quarters as first filed, or the quarters as last filed if that year's report
        # already left the sold part out, which shows in its figure for the year before.
        was = [v / w for v, w in [(total, a1[end]), *((q[k], q1.get(k)) for k in inside)] if w]
        if unit == "USD" and max(was + [1]) - min(was + [1]) > .03:
            then = [(v, a1[k]) for k, v in by[report[end][1]].items() if 350 <= (D(end) - D(k)).days <= 380 and k in a1]
            sold = any(abs(v - w) > .02 * abs(w) for v, w in then)
            q[end] = a1[end] - sum(q[k] if sold else q1.get(k, q[k]) for k in inside)
        else:
            q[end] = fourth(end, total, {k: q[k] for k in inside}) if fourth else total - sum(q[k] for k in inside)
            if unit != "USD":
                q[end] = round(q[end], 4)
    # A company that moves its financial year files some quarters twice, a month or so apart: keep the newer run.
    ends = []
    for k in sorted(q, reverse=True):
        if not ends or (D(ends[-1]) - D(k)).days >= 75:
            ends.append(k)
    q = {k: q[k] for k in ends}
    return sorted(q.items())[-12:], sorted(a.items())[-6:]


def year_ago(tags, rows, unit, quarters, redone=None, fourth=None):
    """The figure a year earlier for each of `quarters` ([end, value], oldest first), or None. It comes from the
    company's own report on that quarter, which sets both side by side. A later split of the shares or of the
    business changes one of the two in newer filings, so figures from different filings may not compare.
    The fourth quarter is the full year minus the other three (or what `fourth` says), for both years. If the quarter's own figure has
    been restated since, the one a year earlier is scaled with it, so the change stays as reported.
    Quarters restated by more than a tenth are added to `redone`."""
    day, D = dt.timedelta(days=1), dt.date.fromisoformat
    by = {}  # filing: ({quarter end: value}, {year end: value})
    for tag in reversed(tags):  # earlier tags win
        for v in rows.get(tag, []):
            if "start" in v:
                n = (D(v["end"]) - D(v["start"])).days
                if 80 <= n <= 115 or 350 <= n <= 380:
                    f = by.setdefault((v["filed"], v["accn"]), ({}, {}))
                    f[n > 115][v["end"]] = v["val"]

    def pair(end, k):
        """Value, year-earlier value and the day that year or quarter ended, from the first filing that has both."""
        for _, f in sorted(by.items(), key=lambda x: x[0]):
            if end in f[k]:
                old = [(v, e) for e, v in f[k].items() if abs((D(end) - D(e)).days - 364) <= 11]
                if old:
                    return f[k][end], *old[0]
        return None

    ends, out = {e for f in by.values() for e in f[0]}, []
    for end, val in quarters:
        p, slack = pair(end, 0), 0
        if not p:
            a, inside = pair(end, 1), three_before(end, ends)
            three = [pair(e, 0) for e in inside or []]
            if a and inside and all(three):
                p = a[0] - sum(x[0] for x in three), a[1] - sum(x[1] for x in three)
                if fourth:
                    p = fourth(end, a[0], dict(zip(inside, (x[0] for x in three)))), fourth(a[2], a[1], {x[2]: x[1] for x in three})
                    slack = .0101  # the same quarter can come out a cent apart
                if abs(val - p[0]) > .1 * abs(val) + slack:  # the year was restated and the quarters were not
                    p = None
        if not p:
            out.append(None)
            continue
        new, old = p[:2]
        if abs(val - new) > abs(new) * .02 + slack:  # restated or split since
            r = val / new if new else 0
            if redone is not None and abs(r - 1) > .1:
                redone.append(end)
            old = old * r if .01 < r < 100 else None
        out.append(old if old is None else round(old, 4) if unit != "USD" else round(old))
    return out


# Large US companies in the earnings calendar. ticker:SEC number:name. Two numbers mean the company
# moved to a new SEC registration and its older reports sit under the second one.
EARNINGS = """
AAPL:320193:Apple|MSFT:789019:Microsoft|NVDA:1045810:NVIDIA|AMZN:1018724:Amazon|GOOGL:1652044:Alphabet (Google)
META:1326801:Meta Platforms|TSLA:1318605:Tesla|AVGO:1730168:Broadcom|BRK-B:1067983:Berkshire Hathaway
LLY:59478:Eli Lilly|JPM:19617:JPMorgan Chase|NFLX:1065280:Netflix|MA:1141391:Mastercard|V:1403161:Visa
COST:909832:Costco|WMT:104169:Walmart|HD:354950:Home Depot|MU:723125:Micron|JNJ:200406:Johnson & Johnson
BAC:70858:Bank of America|ORCL:1341439:Oracle|PG:80424:Procter & Gamble|AMAT:6951:Applied Materials|ABBV:1551152:AbbVie
KO:21344:Coca-Cola|PLTR:1321655:Palantir|CSCO:858877:Cisco|PM:1413329:Philip Morris|UNH:731766:UnitedHealth
IBM:51143:IBM|GE:40545:GE Aerospace|WFC:72971:Wells Fargo|CVX:93410:Chevron|ABT:1800:Abbott|AXP:4962:American Express
LIN:1707925:Linde|MS:895421:Morgan Stanley|GS:886982:Goldman Sachs|MCD:63908:McDonald's|T:732717:AT&T|MRK:310158:Merck
RTX:101829:RTX|ISRG:1035267:Intuitive Surgical|CRM:1108524:Salesforce|TXN:97476:Texas Instruments|UBER:1543151:Uber
BKNG:1075531:Booking Holdings|VZ:732712:Verizon|CAT:18230:Caterpillar|PEP:77476:PepsiCo|LRCX:707549:Lam Research
NOW:1373715:ServiceNow|ADI:6281:Analog Devices|DIS:1744489:Walt Disney|SPGI:64040:S&P Global|KLAC:319201:KLA
BLK:2012383+1364742:BlackRock|BSX:885725:Boston Scientific|BA:12927:Boeing|SCHW:316709:Charles Schwab|C:831001:Citigroup
PGR:80661:Progressive|DE:315189:Deere|TMO:97745:Thermo Fisher|AMGN:318154:Amgen|HON:773840:Honeywell|ADBE:796343:Adobe
SYK:310764:Stryker|GEV:1996810:GE Vernova|NEE:753308+37634:NextEra Energy|TJX:109198:TJX|ETN:1551182:Eaton|PFE:78003:Pfizer
UNP:100885:Union Pacific|INTU:896878:Intuit|COF:927628:Capital One|QCOM:804328:Qualcomm|CMCSA:1166691:Comcast
ACN:1467373:Accenture|LOW:60667:Lowe's|DHR:313616:Danaher|PANW:1327567:Palo Alto Networks|MDT:1613103:Medtronic
CB:896159:Chubb|VRTX:875320:Vertex|TMUS:1283699:T-Mobile US|COP:1163165:ConocoPhillips|CRWD:1535527:CrowdStrike
BX:1393818:Blackstone|LMT:936468:Lockheed Martin|ANET:1596532:Arista Networks|MSTR:1050446:Strategy|GILD:882095:Gilead
APP:1751008:AppLovin|INTC:50863:Intel|SBUX:829224:Starbucks|MO:764180:Altria|BMY:14272:Bristol-Myers Squibb
DASH:1792789:DoorDash|CVS:64803:CVS Health|MMM:66740:3M|NKE:320187:Nike|COIN:1679788:Coinbase|SNOW:1640147:Snowflake
UPS:1090727:UPS|PYPL:1633917:PayPal|HOOD:1783879:Robinhood|GD:40533:General Dynamics|NOC:1133421:Northrop Grumman
FDX:1048911:FedEx|MRVL:1835632:Marvell|CMG:1058090:Chipotle|MAR:1048286:Marriott|ABNB:1559720:Airbnb
FCX:831259:Freeport-McMoRan|NEM:1164727:Newmont|USB:36104:U.S. Bancorp|PNC:713676:PNC Financial|RBLX:1315098:Roblox
SHOP:1594805:Shopify|AMD:2488:AMD|GM:1467858:General Motors|F:37996:Ford|TGT:27419:Target|DELL:1571996:Dell
SMCI:1375365:Super Micro Computer|LULU:1397187:Lululemon|DAL:27904:Delta Air Lines|UAL:100517:United Airlines
CCL:815097:Carnival|RIVN:1874178:Rivian|GIS:40704:General Mills|KHC:1637459:Kraft Heinz|KR:56873:Kroger
MRNA:1682852:Moderna|ROKU:1428439:Roku|EBAY:1065088:eBay|ZM:1585521:Zoom|DDOG:1561550:Datadog|NET:1477333:Cloudflare
SOFI:1818874:SoFi|RDDT:1713445:Reddit|CVNA:1690820:Carvana|GME:1326380:GameStop|HPQ:47217:HP|CHTR:1091667:Charter
HUM:49071:Humana|VLO:1035002:Valero|OXY:797468:Occidental|SLB:87347:SLB|LEN:920760:Lennar|DHI:882184:D.R. Horton
DG:29534:Dollar General|BBY:764478:Best Buy|ULTA:1403568:Ulta Beauty|YUM:1041061:Yum! Brands
STZ:16918:Constellation Brands|HSY:47111:Hershey|XOM:2115436+34088:ExxonMobil
"""
NY = ZoneInfo("America/New_York")


def earnings_list():
    """(ticker, [SEC numbers], name) for each company in EARNINGS."""
    for row in EARNINGS.replace("\n", "|").strip("|").split("|"):
        tk, ciks, name = row.split(":", 2)
        yield tk, [f"{int(c):010d}" for c in ciks.split("+")], name


# The figures on each company page, from the SEC's XBRL data one concept at a time (the whole-company file is
# several megabytes for the biggest companies). Companies tag revenue differently: banks report net revenue,
# others use one of three tags, some of which can hold only part of revenue. So the revenue tag is the one with
# the biggest recent full year, except that a bank's net revenue wins when it files one.
REV_TAGS = ["RevenuesNetOfInterestExpense", "RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
            "RevenueFromContractWithCustomerIncludingAssessedTax", "RegulatedAndUnregulatedOperatingRevenue"]
NI_TAGS = ["NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"]
MORE_REV_TAGS = ["RealEstateRevenueNet", "OperatingLeaseLeaseIncome", "GrossInvestmentIncomeOperating", "InterestAndDividendIncomeOperating",
                 "OilAndGasRevenue", "ElectricUtilityRevenue", "InvestmentBankingRevenue", "InterestIncomeExpenseNet"]  # landlords, lenders and a few others without one of the tags above
EPS_TAGS = ["EarningsPerShareDiluted", "IncomeLossFromContinuingOperationsPerDilutedShare"]
CASH_TAGS = ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "CashAndDueFromBanks", "Cash"]


FACTS = {}  # SEC number: all the figures of a company, while more_companies() works on it


def concept(ciks, tag, unit="USD"):
    """All the values of one figure, oldest filing first. Proxy statements (DEF 14A) are left out: many give the year's profit
    in thousands or millions without saying so. So are whole years filed as if they were the last quarter (HF Sinclair, L3Harris)."""
    days = lambda v: (dt.date.fromisoformat(v["end"]) - dt.date.fromisoformat(v["start"])).days if "start" in v else 0
    def units(c):
        if c in FACTS:
            return FACTS[c].get(tag, {}).get("units", {})
        return (sec(f"https://data.sec.gov/api/xbrl/companyconcept/CIK{c}/us-gaap/{tag}.json") or {}).get("units", {})
    rows = [v for c in ciks for v in units(c).get(unit, []) if "14A" not in v.get("form", "")]
    years = {(v["accn"], v["end"], v["val"]) for v in rows if days(v) > 300 and v["val"]}
    return sorted((v for v in rows if not (80 <= days(v) <= 115 and (v["accn"], v["end"], v["val"]) in years)), key=lambda v: v["filed"])


def facts_of(tag, rows, unit="USD"):
    return {"facts": {"us-gaap": {tag: {"units": {unit: rows}}}}}


def recent_q(tag, rows, unit="USD", days=400):
    """True when the tag has a quarter that ended in the last `days` days (some tags only hold year-to-date figures)."""
    q = periods(facts_of(tag, rows, unit), [tag], unit)[0]
    return bool(q) and q[-1][0] >= (dt.date.today() - dt.timedelta(days=days)).isoformat()


def net_income(ciks):
    """Net income for the shareholders: quarters, years and a year earlier. Some companies leave out the main tag in some
    reports. Then profit including minority owners will do if it is nearly the same, or else net income for common shares fills the gaps."""
    rows = {t: concept(ciks, t) for t in NI_TAGS}
    since = (dt.date.today() - dt.timedelta(days=1150)).isoformat()
    q = {t: {k: v for k, v in periods(facts_of(t, r), [t])[0] if k >= since} for t, r in rows.items()}
    main, whole, common = NI_TAGS
    both = [k for k in q[main] if k in q[whole]]
    if len(q[main]) >= 11:
        order = [main]
    elif len(q[whole]) >= 11 and all(abs(q[whole][k] - q[main][k]) <= .03 * abs(q[main][k]) for k in both):
        order = [whole]
    else:
        order = [main, common] if q[main] or q[common] else [whole]
    got = periods({"facts": {"us-gaap": {t: {"units": {"USD": rows[t]}} for t in order}}}, order)
    if order == [main] and both and all(abs(q[whole][k] - q[main][k]) <= .03 * abs(q[main][k]) for k in both):
        order = [main, whole]  # the same figure: UPS used the other tag for it in some reports
    return got[0], got[1], year_ago(order, rows, "USD", got[0])


def first_recent(ciks, tags, unit="USD", days=400):
    """Quarters and years from the first tag with a quarter in the last `days` days, and the quarters a year earlier.
    Tags tried before it fill older periods."""
    got = []
    for tag in tags:
        got.append((tag, concept(ciks, tag, unit)))
        if recent_q(tag, got[-1][1], unit, days):
            got.insert(0, got.pop())  # periods() lets the first tag win
            break
    order, fourth = [t for t, _ in got], fourth_eps(ciks) if unit == "USD/shares" else None
    q, a = periods({"facts": {"us-gaap": {t: {"units": {unit: r}} for t, r in got}}}, order, unit, fourth)
    return q, a, year_ago(order, dict(got), unit, q, fourth=fourth)


PROFILE_AGE_H, PROFILES_PER_RUN = 12, 40


def figures(ciks, bank=False, landlord=False):
    """Revenue, net income and EPS (each: quarters, years, the quarters a year earlier), cash, the revenue tag and the quarters that
    were restated."""
    # Revenue: the tag with the biggest latest full year among those with recent figures.
    rev_rows = {t: concept(ciks, t) for t in REV_TAGS}
    # A few filings have the same figure twice, once in thousands by mistake: the bigger one counts.
    top = {}
    for v in (v for r in rev_rows.values() for v in r if "start" in v):
        k = v["accn"], v["start"], v["end"]
        top[k] = max(top.get(k, 0), abs(v["val"]))
    rev_rows = {t: [v for v in r if "start" not in v or abs(v["val"]) * 100 >= top[v["accn"], v["start"], v["end"]]] for t, r in rev_rows.items()}

    def summed(one, two):  # two figures of the same filing and period, put together
        more = {(v["accn"], v["start"], v["end"]): v["val"] for v in concept(ciks, two) if "start" in v}
        return [{**v, "val": v["val"] + more[v["accn"], v["start"], v["end"]]} for v in concept(ciks, one) if "start" in v and (v["accn"], v["start"], v["end"]) in more]
    found = lambda rows: {t: periods(facts_of(t, r), [t]) for t, r in rows.items() if recent_q(t, r)}
    net = lambda: {"RevenuesNetOfInterestExpense": summed("InterestIncomeExpenseNet", "NoninterestIncome")}
    recent = found(rev_rows)
    # What a bank earns in interest after paying its own, and its fees: a total called revenue is rarely filed. And rents, which
    # some landlords only file next to a small figure for everything else.
    if bank and "RevenuesNetOfInterestExpense" not in recent and found(net()):
        rev_rows = net()
    elif landlord and "Revenues" not in recent and found({"OperatingLeaseLeaseIncome": concept(ciks, "OperatingLeaseLeaseIncome")}):
        rents = summed("OperatingLeaseLeaseIncome", "RevenueFromContractWithCustomerExcludingAssessedTax")
        rev_rows = {"OperatingLeaseLeaseIncome": rents if recent_q("x", rents) else concept(ciks, "OperatingLeaseLeaseIncome")}
    elif not recent:
        rev_rows = net() if found(net()) else {t: concept(ciks, t) for t in MORE_REV_TAGS}
    recent = found(rev_rows)
    if "RevenuesNetOfInterestExpense" in recent:
        best = "RevenuesNetOfInterestExpense"
    else:
        best = max(recent, key=lambda t: (recent[t][1][-1][1] if recent[t][1] else 0, len(recent[t][0])), default=None)
    order = ([best] if best else []) + [t for t in rev_rows if t != best]
    rev = periods({"facts": {"us-gaap": {t: {"units": {"USD": rev_rows[t]}} for t in order}}}, order)
    redone = []  # a sign that part of the business was sold or split off
    rev = rev[0], rev[1], year_ago(order, rev_rows, "USD", rev[0], redone)
    ni = net_income(ciks)
    eps = first_recent(ciks, EPS_TAGS, "USD/shares")
    # Three years. With a gap in the filings there could be a much older quarter among the last 12.
    since = (dt.date.today() - dt.timedelta(days=1190)).isoformat()
    rev, ni, eps = [([x for x in q if x[0] >= since], a, [y for x, y in zip(q, ya) if x[0] >= since]) for q, a, ya in (rev, ni, eps)]
    # A figure the company stopped filing in a form we can read would show as its latest: drop it.
    soon = (dt.date.today() - dt.timedelta(days=400)).isoformat()
    rev, ni, eps = [x if x[0] and x[0][-1][0] >= soon else ([], [], []) for x in (rev, ni, eps)]
    cash = None
    for tag in CASH_TAGS:
        rows = sorted((v["end"], v["val"]) for v in concept(ciks, tag) if "start" not in v)
        if rows and rows[-1][0] >= soon:
            cash = rows[-1]
            break
    return rev, ni, eps, cash, best, redone


def companies():
    """Refreshes at most PROFILES_PER_RUN companies a run, oldest first, each when its copy is PROFILE_AGE_H hours old.
    All 159 at once take about ten minutes, which with the other steps could pass the workflow's 20-minute limit."""
    path = os.path.join(CACHE, "profiles.json")
    prev = (json.load(open(path)).get("v") or {}) if os.path.exists(path) else {}
    now = dt.datetime.now(SOFIA)
    stale = lambda tk: not prev.get(tk, {}).get("at") or prev[tk].get("v", 1) < FIGURES  # these go first, the largest companies ahead
    due = lambda tk: stale(tk) or now - dt.datetime.fromisoformat(prev[tk]["at"]) > dt.timedelta(hours=PROFILE_AGE_H)
    todo = sorted((r for r in earnings_list() if due(r[0])), key=lambda r: "" if stale(r[0]) else prev[r[0]]["at"])[:PROFILES_PER_RUN]
    keep = {r[0] for r in earnings_list()}
    out, failed = {tk: v for tk, v in prev.items() if tk in keep}, 0
    for tk, ciks, short in todo:
        try:
            sub = sec(f"https://data.sec.gov/submissions/CIK{ciks[0]}.json")
            if not sub:
                raise RuntimeError("no filing list")
            rev, ni, eps, cash, best, redone = figures(ciks)
        except Exception as e:
            print("  skip", tk, e, file=sys.stderr)
            failed += 1
            if failed > 10:
                raise RuntimeError("too many SEC failures")
            continue
        # The 8 latest main filings, and the dates of up to 30 insider trade reports. Banks file thousands of
        # bond prospectuses, which can push their reports out of the latest 1,000, so older pages are read too.
        filings, ins = [], []
        pages = [sub["filings"]["recent"]] + [f["name"] for f in sub["filings"].get("files", [])[:3]]
        for rec in pages:
            if isinstance(rec, str):
                if len(filings) >= 4:
                    break
                rec = sec("https://data.sec.gov/submissions/" + rec) or {"form": []}
            for i in range(len(rec["form"])):
                f = rec["form"][i]
                if f == "4" and len(ins) < 30:
                    ins.append(rec["filingDate"][i])
                elif f in ("10-K", "10-Q", "8-K", "DEF 14A", "S-1", "20-F", "6-K", "40-F") and len(filings) < 8:
                    acc = rec["accessionNumber"][i].replace("-", "")
                    filings.append({"form": f, "date": rec["filingDate"][i], "desc": rec["primaryDocDescription"][i],
                                    "items": rec.get("items", [""] * 9999)[i],
                                    "url": f"https://www.sec.gov/Archives/edgar/data/{int(ciks[0])}/{acc}/{rec['primaryDocument'][i]}"})
        addr = sub.get("addresses", {}).get("business", {})
        out[tk] = {
            "name": sub["name"], "short": short, "cik": ciks[0], "sic": sub.get("sicDescription", ""),
            "exchange": ", ".join(dict.fromkeys(x for x in sub.get("exchanges", []) or [] if x)), "fy_end": sub.get("fiscalYearEnd", "") or "",
            "state": sub.get("stateOfIncorporation", ""),
            "hq": ", ".join(x for x in [addr.get("city"), addr.get("stateOrCountryDescription")] if x),
            "website": sub.get("website", ""),
            "rev_q": rev[0], "rev_a": rev[1], "ni_q": ni[0], "ni_a": ni[1], "eps_q": eps[0], "cash": cash,
            "ya": {"rev": rev[2], "ni": ni[2], "eps": eps[2]},  # the same quarters a year earlier
            "redone": redone,
            "rev_tag": best, "filings": filings, "ins": [len(ins), ins[-1], ins[0]] if ins else None,
            "at": now.isoformat(timespec="minutes"), "v": FIGURES,
        }
        print("  sec", tk, len(out[tk]["rev_q"]), "quarters", best, file=sys.stderr)
    return out


SEC_LOCK, SEC_AT = threading.Lock(), [0.0]


def sec(url):
    """One SEC request. None if the page doesn't exist, so a missing figure doesn't wait for retries."""
    with SEC_LOCK:  # the SEC allows 10 requests a second
        wait = SEC_AT[0] + .125 - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        SEC_AT[0] = time.monotonic()
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read()
            return json.loads(gzip.decompress(body) if r.headers.get("Content-Encoding") == "gzip" else body)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def report_history(subs, filing_too=False):
    """Earnings announcements, oldest first, plus results announced since the last 10-Q or 10-K.
    Results are 8-K filings with item 2.02. Some companies use that item for other news too (Tesla's
    delivery numbers), so take the last one before the quarter's 10-Q or 10-K that is at least
    9 days after the quarter ended. With filing_too, a quarter without one counts as reported on the day of its
    10-Q or 10-K, unless other news came out before that (some give their results in an 8-K of another kind)."""
    day = dt.timedelta(days=1)
    ends, results, filings, other = {}, [], {}, []
    for sub in subs:
        rec = sub["filings"]["recent"]
        for i, form in enumerate(rec["form"]):
            if form in ("10-Q", "10-K") and rec["reportDate"][i]:
                end = rec["reportDate"][i]
                ends[end] = min(ends.get(end, "9999"), rec["filingDate"][i])
            elif form == "8-K" and re.search(r"[78]\.01", rec["items"][i]):
                other.append(dt.date.fromisoformat(rec["filingDate"][i]))
            if form in ("10-Q", "10-K") or form == "8-K" and "2.02" in rec["items"][i]:
                t = dt.datetime.fromisoformat(rec["acceptanceDateTime"][i].replace("Z", "+00:00")).astimezone(NY)
                hm = t.hour * 60 + t.minute
                r = {"date": t.date(), "when": "pre" if hm < 570 else "post" if hm >= 960 else "mid",
                     "url": f"https://www.sec.gov/Archives/edgar/data/{int(sub['cik'])}/{rec['accessionNumber'][i].replace('-', '')}/{rec['primaryDocument'][i]}"}
                if form == "8-K":
                    results.append(r)
                else:
                    filings[rec["reportDate"][i], rec["filingDate"][i]] = r
    out = []
    for end, filed in sorted(ends.items())[-13:]:
        end, filed = dt.date.fromisoformat(end), dt.date.fromisoformat(filed)
        hits = [r for r in results if end + 9 * day <= r["date"] <= filed + day]
        if hits:
            out.append({"end": end, **max(hits, key=lambda r: r["date"])})
        elif filing_too and not any(end + 9 * day <= d < filed - day for d in other):
            out += [{"end": end, **r} for r in [filings.get((end.isoformat(), filed.isoformat()))] if r]
    last_filed = dt.date.fromisoformat(max(ends.values()))
    return out, sorted((r for r in results if r["date"] > last_filed + day), key=lambda r: r["date"])


def next_report(hist):
    """Expected next report: the same quarter a year ago, moved 52 weeks so the weekday matches.
    Companies that end their quarters on a set weekday add a week every five or six years. Their report
    dates move with it, so those get 53 weeks. Tested on 1,216 past reports (Dec 2024 to Dec 2026):
    55% on the exact day, 97% within a week."""
    def year_before(end):
        return next((r["end"] for r in hist if abs((end - r["end"]).days - 364) <= 10), None)

    last = hist[-1]["end"]
    for r in hist:
        if 70 <= (r["end"] - last).days + 364 <= 125:
            move, same, prev = 364, year_before(last), year_before(r["end"])
            if same and prev and (prev.month, prev.day) != (r["end"].month, r["end"].day) \
                    and 5 <= (last - r["end"]).days - (same - prev).days <= 9:
                move = 371
            move, last4 = dt.timedelta(days=move), [x["when"] for x in hist[-4:]]
            return {"end": r["end"] + move, "date": r["date"] + move, "when": max(set(last4), key=last4.count)}
    return None


def older_reports(ciks, ends, until):
    """[quarter end, date, link] of the results for the quarters in `ends` announced before `until`, from the SEC's full-text
    search. Banks file so many bond prospectuses that their latest 1,000 filings only go back a year."""
    day, hits = dt.timedelta(days=1), []
    for c in ciks:
        j = sec(f"{EFTS}q=&forms=8-K&ciks={c}&dateRange=custom&startdt={min(ends)}&enddt={until}") or {}
        for h in j.get("hits", {}).get("hits", []):
            src = h["_source"]
            if src.get("form") == "8-K" and "2.02" in (src.get("items") or []):
                acc, doc = h["_id"].split(":")
                hits.append((src["file_date"], f"https://www.sec.gov/Archives/edgar/data/{int(c)}/{acc.replace('-', '')}/{doc}"))
    out = []
    for end in ends:
        e = dt.date.fromisoformat(end)
        near = [h for h in hits if (e + 9 * day).isoformat() <= h[0] <= min((e + 50 * day).isoformat(), until)]
        if near:
            out.append([end, *max(near)])
    return out


def reports(ciks, subs, eps, today, filing_too=False):
    """A year of past reports (oldest first), the expected next one, and the dates and links of older reports for the company summary."""
    since = today.replace(year=today.year - 1, day=1)
    hist, fresh = report_history(subs, filing_too)
    nxt = next_report(hist) if hist else None
    if nxt:  # results already out, but the 10-Q isn't filed yet
        done = [r for r in fresh if r["date"] >= nxt["end"] + dt.timedelta(days=9)]
        if done:
            hist.append({**done[-1], "end": nxt["end"]})
            nxt = next_report(hist)
        if nxt and (today - nxt["date"]).days > 21:  # the estimate was wrong, so show nothing
            nxt = None

    def eps_at(end):
        near = [v for d, v in eps if abs((dt.date.fromisoformat(d) - end).days) <= 10]
        return near[0] if near else None

    def pack(r):
        return {"end": r["end"].isoformat(), "date": r["date"].isoformat(), "when": r["when"], "eps": eps_at(r["end"]),
                "eps_ya": eps_at(r["end"] - dt.timedelta(days=364)), **({"url": r["url"]} if "url" in r else {})}
    old = [[r["end"].isoformat(), r["date"].isoformat(), r["url"]] for r in hist if r["date"] < since and "url" in r]
    if 0 < len(hist) < 11 and not filing_too:
        first = hist[0]["end"] - dt.timedelta(days=20)
        ends = [d for d, _ in eps if d < first.isoformat()]
        try:
            old = (older_reports(ciks, ends, hist[0]["date"].isoformat()) if ends else []) + old
        except Exception as e:  # only the links of old reports are missing then
            print("  older reports", ciks[0], e, file=sys.stderr)
    return {"past": [pack(r) for r in hist if r["date"] >= since], "next": nxt and pack(nxt), "old": old}


def earnings():
    out, failed, today = {}, 0, dt.datetime.now(NY).date()
    for tk, ciks, name in earnings_list():
        try:
            subs = [sec(f"https://data.sec.gov/submissions/CIK{c}.json") for c in ciks]
            # A few companies (Airbnb, General Dynamics) only file the second figure.
            for tag in EPS_TAGS:
                eps = periods(facts_of(tag, concept(ciks, tag, "USD/shares"), "USD/shares"), [tag], "USD/shares", fourth_eps(ciks))[0]
                if eps and eps[-1][0] > (today - dt.timedelta(days=270)).isoformat():
                    break
            out[tk] = {"name": name, "v": FIGURES, **reports(ciks, subs, eps, today)}
        except Exception as e:
            print("  skip", tk, e, file=sys.stderr)
            failed += 1
            if failed > 10:
                raise RuntimeError("too many SEC failures")
    return out


# IPOs from SEC EDGAR, no key. Registration statements (S-1, or F-1 for companies based abroad) whose text says
# the company has applied, or will apply, to list on a stock exchange; the SEC declaring the registration
# effective (EFFECT), after which the shares can be sold; and the final prospectus (424B4) filed once the price is
# set. Companies that already file annual or quarterly reports are left out, as their offerings aren't IPOs.
# EDGAR filings are public, and the full-text search is the SEC's own (efts.sec.gov).
EFTS = "https://efts.sec.gov/LATEST/search-index?"
IPO_DAYS = 180
PERIODIC = {"10-K", "10-Q", "20-F", "40-F", "10-KT", "10-QT"}


def ipos():
    today = dt.date.today()
    start = (today - dt.timedelta(days=IPO_DAYS)).isoformat()
    ciks = {}
    for frm in range(0, 3000, 100):
        for i in range(4):  # the search sometimes answers with an error in place of results
            j = sec(EFTS + urllib.parse.urlencode({"q": '"applied to list" OR "apply to list" OR "approved for listing"',
                                                    "forms": "S-1,F-1", "startdt": start, "enddt": today.isoformat(), "from": frm}))
            if j and "hits" in j:
                break
            time.sleep(3 * (i + 1))
        hits = j["hits"]["hits"]
        for h in hits:
            ciks.setdefault(h["_source"]["ciks"][0], 1)
        if not hits or frm + 100 >= j["hits"]["total"]["value"]:
            break
    link = lambda cik, acc: f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{acc}-index.htm"
    out = []
    for cik in ciks:
        sub = sec(f"https://data.sec.gov/submissions/CIK{cik}.json")
        if not sub:
            continue
        r = sub["filings"]["recent"]
        fs = sorted(zip(r["filingDate"], r["form"], r["accessionNumber"]))  # oldest first
        # Commodity and crypto trusts (no industry code, or 6221) register shares the same way but aren't companies.
        if (sub.get("sic") or "") in ("", "6221") or re.search(r"\bETF\b", sub["name"]):
            continue
        # The registration this IPO runs on: the first S-1 or F-1 after any earlier offering was priced or withdrawn.
        base, closed = None, False
        for f in fs:
            if f[1] in ("S-1", "F-1") and (not base or closed):
                base, closed = f, False
            elif base and f[1] in ("424B4", "424B1", "RW"):
                closed = True
        if not base or any(f[1] in PERIODIC and f[0] < base[0] for f in fs):
            continue
        after = [f for f in fs if f[0] >= base[0]]
        first = lambda forms: next((f for f in after if f[1] in forms), None)
        amend = [f for f in after if f[1] in ("S-1/A", "F-1/A")]
        effect, priced, rw = first({"EFFECT"}), first({"424B4", "424B1"}), first({"RW"})
        # Without a final price, but filing quarterly or yearly reports since: it went public some other way.
        if not priced and (rw or any(f[1] in PERIODIC for f in after)):
            continue
        last = max(f[0] for f in [base, *amend[-1:], *([effect] if effect else [])])
        if (priced and priced[0] < start) or (not priced and last < start):
            continue
        addr = (sub.get("addresses") or {}).get("business") or {}
        out.append({"cik": cik, "name": sub["name"], "tk": (sub.get("tickers") or [""])[0], "exch": (sub.get("exchanges") or [""])[0] or "",
                    "ind": sub.get("sicDescription") or "", "spac": sub.get("sic") == "6770",
                    "loc": ", ".join(x for x in [(addr.get("city") or "").title(), addr.get("stateOrCountryDescription") or addr.get("stateOrCountry") or ""] if x),
                    "form": base[1], "filed": base[0], "filed_url": link(cik, base[2]),
                    "amended": amend[-1][0] if amend else "", "amended_url": link(cik, amend[-1][2]) if amend else "",
                    "effect": effect[0] if effect else "", "effect_url": link(cik, effect[2]) if effect else "",
                    "priced": priced[0] if priced else "", "priced_url": link(cik, priced[2]) if priced else ""})
    return sorted(out, key=lambda x: x["priced"] or x["effect"] or x["amended"] or x["filed"], reverse=True)


# News: the latest headlines from central banks, statistics agencies and governments, from their own feeds. Only each
# headline, its time and its link are kept, and the text stays on the source's site. The reuse terms of the sources
# the calendar has too are in calendar_sources.py, the others' are here.
# Kinds: bank, stats, gov (what a government did or announced) and talk (somebody speaking).
# Not here: the Reserve Bank of Australia and the BLS, whose feeds turn scripts away, and Eurostat, which has no feed
# of its releases.
US_WORK = "https://www.copyright.gov/title17/92chap1.html#105"  # works of the U.S. government have no copyright
OGL = "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"
NEWS_SOURCES = {
    "wh": {"short": "WH", "name": "White House", "url": "https://www.whitehouse.gov/news/",
           "credit": "Source: The White House. Public domain.", "lic": "https://www.whitehouse.gov/copyright/"},
    "ust": {"short": "UST", "name": "U.S. Treasury", "url": "https://home.treasury.gov/news/press-releases",
            "credit": "Source: U.S. Department of the Treasury. Public domain.", "lic": US_WORK},
    "ustr": {"short": "USTR", "name": "U.S. Trade Representative", "url": "https://ustr.gov/about-us/policy-offices/press-office",
             "credit": "Source: Office of the U.S. Trade Representative. Public domain.", "lic": US_WORK},
    "no10": {"short": "No 10", "name": "UK Prime Minister's Office", "lic": OGL,
             "url": "https://www.gov.uk/government/organisations/prime-ministers-office-10-downing-street",
             "credit": "Contains public sector information licensed under the Open Government Licence v3.0."},
    "hmt": {"short": "HMT", "name": "HM Treasury", "url": "https://www.gov.uk/government/organisations/hm-treasury",
            "credit": "Contains public sector information licensed under the Open Government Licence v3.0.", "lic": OGL},
    "eu": {"short": "EU", "name": "European Commission", "url": "https://ec.europa.eu/commission/presscorner/home/en",
           "credit": "Source: European Commission. © European Union, reuse authorised with the source acknowledged.",
           "lic": "https://commission.europa.eu/legal-notice_en"},
}
# The White House's videos are how it publishes the president speaking; it hardly ever posts a transcript. Kept: the
# ones named after him or the vice president where he speaks (press, remarks, leaders' meetings, signings), not clips.
SPEAKS = re.compile(r"^(?:(?:The )?(?:Vice )?President\b.*\b(?:remarks|address(?:es)?|speech|speaks|press conference|news conference|"
                    r"gaggles?|interview|(?:cabinet|bilateral|trilateral|multilateral) meeting|trilateral talks|plenary|signs|signing)\b|"
                    r".*\bPress Secretary\b.*\bbrief)", re.I)
EMOJI = re.compile("[\U0001F000-\U0001FAFF]")


def wh_video(title, link, cats):
    return "talk" if SPEAKS.match(title) and not EMOJI.search(title) else None


def wh_text(title, link, cats):
    """Orders, trade deals and statements, without messages for holidays, nominations and bills known only by number."""
    return None if "Nominations" in cats or re.search(r"^Presidential Message on|First Lady|^Congressional Bill|\b(?:Day|Week|Month), 20\d\d$",
                                                      title, re.I) else "gov"


def gov_uk(title, link, cats):
    if re.match(r"DAO \d|Government correspondence", title):  # letters to accounting officers
        return None
    return "talk" if "/government/speeches/" in link or re.search(r"\bspeech\b|statement to the House", title, re.I) else "gov"


def no10(title, link, cats):  # only the prime minister speaking: the rest is mostly domestic policy
    return "talk" if gov_uk(title, link, cats) == "talk" else None


def eu(title, link, cats):
    """The Commission president speaking, and the economy, trade, EU budget and sanctions."""
    money = re.search(r"TRADEPOL|ECOMONAFF|BUDFINPROG", cats)
    if "Eurobarometer" in title:  # opinion polls
        return None
    if re.search(r"/(?:speech|statement|read)_", link):
        return "talk" if money or re.search(r"(?<!Vice-)\bPresident (?!of\b)", title) else None
    return "gov" if "/ip_" in link and (money or "sanctions" in title.lower()) else None


def bank(title, link, cats):
    return "talk" if re.search(r"/speech|/press/(?:key|inter|press_conference)/|/koen_|interview-transcript", link) else "bank"


WH = "https://www.whitehouse.gov/"
NEWS_FEEDS = [
    ("fed", bank, "https://www.federalreserve.gov/feeds/press_all.xml"),
    ("fed", bank, "https://www.federalreserve.gov/feeds/speeches.xml"),
    ("ecb", bank, "https://www.ecb.europa.eu/rss/press.html"),
    ("boe", "talk", "https://www.bankofengland.co.uk/rss/speeches"),
    ("boe", bank, "https://www.bankofengland.co.uk/rss/news"),
    ("boj", bank, "https://www.boj.or.jp/en/rss/whatsnew.xml"),
    ("boc", bank, "https://www.bankofcanada.ca/content_type/press-releases/feed/"),
    ("boc", "talk", "https://www.bankofcanada.ca/content_type/speeches/feed/"),
    ("snb", bank, "https://www.snb.ch/public/en/rss/pressrel"),
    ("snb", "talk", "https://www.snb.ch/public/en/rss/speeches"),
    ("rbnz", bank, "https://www.rbnz.govt.nz/feeds/news"),
    ("bea", "stats", "https://apps.bea.gov/rss/rss.xml"),
    ("census", "stats", "https://www.census.gov/economic-indicators/indicator.xml"),
    ("ons", "stats", "https://www.ons.gov.uk/releasecalendar?rss"),
    *[("wh", wh_video, f"{WH}videos/feed/?paged={i}") for i in (1, 2, 3, 4)],  # 30 a page, about ten days each
    ("wh", "talk", WH + "remarks/feed/"),
    ("wh", wh_text, WH + "presidential-actions/feed/"),
    ("wh", wh_text, WH + "briefings-statements/feed/"),
    ("ust", None, "https://home.treasury.gov/news-data/press-releases/search/{year}.json"),
    ("ustr", "gov", "https://ustr.gov/rss.xml"),
    ("no10", no10, "https://www.gov.uk/government/organisations/prime-ministers-office-no-10.atom"),
    ("hmt", gov_uk, "https://www.gov.uk/search/news-and-communications.atom?organisations[]=hm-treasury"),
    ("eu", eu, "https://ec.europa.eu/commission/presscorner/api/rss?language=en&pagesize=100"),
]
NEWS_DAYS = 30

# Pictures for the headlines. The White House's videos and GOV.UK's speeches come with their own; most sources only have
# their logo, so those get a photo of their building or of the speaker, in docs/pics/ (640 x 360, and 176 x 99 as -s).
# All are public domain or free to use with credit, from Wikimedia Commons, cropped. The page lists them under
# "Picture credits", which the Creative Commons licences ask for: who or what, by whom, licence, its text, the original.
PICS = {
    "fed": ("Federal Reserve", "Federal Reserve", "Public domain",
        "",
        "https://commons.wikimedia.org/wiki/File:Eccles_Building_(26088200676).jpg"),
    "ust": ("U.S. Treasury", "MeanieHyaena", "CC BY 4.0",
        "https://creativecommons.org/licenses/by/4.0",
        "https://commons.wikimedia.org/wiki/File:Us-treasury-building.jpg"),
    "ustr": ("U.S. Trade Representative", "APK", "CC BY 4.0",
        "https://creativecommons.org/licenses/by/4.0",
        "https://commons.wikimedia.org/wiki/File:Winder_Building_-_Washington,_D.C.jpg"),
    "no10": ("10 Downing Street", "UK Government", "Open Government Licence v3.0",
        "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3",
        "https://commons.wikimedia.org/wiki/File:10_Downing_Street_Door_2020.jpg"),
    "hmt": ("HM Treasury", "Carlos Delgado", "CC BY-SA 3.0",
        "https://creativecommons.org/licenses/by-sa/3.0",
        "https://commons.wikimedia.org/wiki/File:Government_Offices_Great_George_Street.jpg"),
    "eu": ("European Commission", "Trougnouf (Benoit Brummer)", "CC BY 4.0",
        "https://creativecommons.org/licenses/by/4.0",
        "https://commons.wikimedia.org/wiki/File:Berlaymont_building_(DSCF7542-DSCF7548).jpg"),
    "ecb": ("European Central Bank", "Dr. Thomas Liptak", "CC BY-SA 4.0",
        "https://creativecommons.org/licenses/by-sa/4.0",
        "https://commons.wikimedia.org/wiki/File:Frankfurt_am_Main,_Seat_of_the_European_Central_Bank_(Skytower_(ECB)).jpg"),
    "boe": ("Bank of England", "David Iliff", "CC BY-SA 3.0",
        "https://creativecommons.org/licenses/by-sa/3.0",
        "https://commons.wikimedia.org/wiki/File:Bank_of_England_Building,_London,_UK_-_Diliff.jpg"),
    "boj": ("Bank of Japan", "Syced", "CC0",
        "https://creativecommons.org/publicdomain/zero/1.0/deed.en",
        "https://commons.wikimedia.org/wiki/File:Bank_of_Japan_building_(14490).jpg"),
    "boc": ("Bank of Canada", "Wladyslaw (Taxiarchos228)", "CC BY-SA 3.0",
        "https://creativecommons.org/licenses/by-sa/3.0/",
        "https://commons.wikimedia.org/wiki/File:Ottawa_-_ON_-_Bank_of_Canada.jpg"),
    "snb": ("Swiss National Bank", "Conceptuel", "CC0",
        "https://creativecommons.org/publicdomain/zero/1.0/deed.en",
        "https://commons.wikimedia.org/wiki/File:Schweizerische_Nationalbank_Swiss_National_Bank_in_Bern_by_Robbie_Conceptuel.png"),
    "rbnz": ("Reserve Bank of New Zealand", "Clilly4", "CC0",
        "https://creativecommons.org/publicdomain/zero/1.0/deed.en",
        "https://commons.wikimedia.org/wiki/File:Reserve_Bank_of_New_Zealand_building,_Wellington.jpg"),
    "census": ("Census Bureau and BEA", "U.S. Census Bureau", "Public domain",
        "",
        "https://commons.wikimedia.org/wiki/File:Census_Bureau_headquarters,_Suitland,_Maryland,_2007.jpg"),
    "ons": ("Office for National Statistics", "M J Roscoe", "CC BY-SA 2.0",
        "https://creativecommons.org/licenses/by-sa/2.0",
        "https://commons.wikimedia.org/wiki/File:Office_of_National_Statistics,_Newport_-_geograph.org.uk_-_5071471.jpg"),
    "wh": ("White House", "Nishkid64", "Public domain",
        "",
        "https://commons.wikimedia.org/wiki/File:North_Fa%C3%A7ade_White_House.JPG"),
    "bowman": ("Michelle Bowman", "Federal Reserve", "Public domain",
        "",
        "https://commons.wikimedia.org/wiki/File:Michelle_Bowman.jpg"),
    "cook": ("Lisa Cook", "Federal Reserve", "Public domain",
        "",
        "https://commons.wikimedia.org/wiki/File:Lisa_D._Cook,_Federal_Reserve_Governor.jpg"),
    "waller": ("Christopher Waller", "Federal Reserve", "Public domain",
        "",
        "https://commons.wikimedia.org/wiki/File:Christopher_J._Waller,_Federal_Reserve_Governor_2.jpg"),
    "jefferson": ("Philip Jefferson", "Federal Reserve", "Public domain",
        "",
        "https://commons.wikimedia.org/wiki/File:Jefferson_Philip_BDM_June_16_22-091_8x10_(52247534443).jpg"),
    "barr": ("Michael Barr", "Federal Reserve", "Public domain",
        "",
        "https://commons.wikimedia.org/wiki/File:Michael_S._Barr,_Federal_Reserve_Member.jpg"),
    "warsh": ("Kevin Warsh", "Federal Reserve", "Public domain",
        "",
        "https://commons.wikimedia.org/wiki/File:Official_portrait_of_Kevin_M._Warsh.jpg"),
    "powell": ("Jerome Powell", "Federal Reserve", "Public domain",
        "",
        "https://commons.wikimedia.org/wiki/File:Jerome_H._Powell,_Federal_Reserve_Chair.jpg"),
    "bessent": ("Scott Bessent", "U.S. Department of the Treasury", "Public domain",
        "",
        "https://commons.wikimedia.org/wiki/File:Official_portrait_of_Treasury_Secretary_Scott_Bessent.jpg"),
    "lagarde": ("Christine Lagarde", "European Parliament", "CC BY 2.0",
        "https://creativecommons.org/licenses/by/2.0",
        "https://commons.wikimedia.org/wiki/File:Christine_Lagarde,_2023.jpg"),
    "leyen": ("Ursula von der Leyen", "European People's Party", "CC BY 2.0",
        "https://creativecommons.org/licenses/by/2.0",
        "https://commons.wikimedia.org/wiki/File:Ursula_von_der_Leyen_2024_v2.jpg"),
}
SPEAKERS = {"bowman": "fed", "cook": "fed", "waller": "fed", "jefferson": "fed", "barr": "fed", "warsh": "fed", "powell": "fed",
            "bessent": "ust", "lagarde": "ecb", "leyen": "eu"}


def stock_pic(n):
    """The photo in docs/pics/ for a headline: the speaker if it names one of them, otherwise the source's building."""
    for who, src in SPEAKERS.items():
        if n["src"] == src and re.search(rf"^{who}, " if src == "fed" else rf"\b{who}\b", n["title"], re.I):
            return who
    return {"bea": "census"}.get(n["src"], n["src"])  # the BEA is in the Census Bureau's building


def own_pic(n):
    """The picture a headline's own page comes with, made small in cache/pics. Returns its name, or None."""
    video = n["src"] == "wh" and "/videos/" in n["url"]
    if not video and not (n["kind"] == "talk" and n["url"].startswith("https://www.gov.uk/")):
        return None
    name = hashlib.sha1(n["url"].encode()).hexdigest()[:12]
    path = os.path.join(CACHE, "pics", name)
    if os.path.exists(path + "-s.jpg"):
        return name
    try:
        from PIL import Image, ImageOps
        if video:
            time.sleep(3)
            m = re.search(r'property="og:image" content="([^"]+/uploads/[^"]+)"', get(n["url"], tries=2).decode("utf-8", "replace"))
            url = m and "Social-Share" not in m[1] and html.unescape(m[1])
        else:  # the speaker's portrait
            page = json.loads(get(n["url"].replace("www.gov.uk/", "www.gov.uk/api/content/"), tries=2))
            url = ((page.get("details") or {}).get("image") or {}).get("url")
        if not url:
            return None
        pic = Image.open(io.BytesIO(get(url, tries=2))).convert("RGB")
        if video:  # without the bottom fifth, where the stream has a banner with a phone number to text
            pic = pic.crop((int(pic.width * .1), 0, int(pic.width * .9), int(pic.height * .8)))
        pic = ImageOps.fit(pic, (640, 360), Image.LANCZOS, centering=(.5, .5 if video else .15))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        pic.save(path + ".jpg", quality=78, optimize=True, progressive=True)
        pic.resize((176, 99)).save(path + "-s.jpg", quality=80, optimize=True)
        return name
    except Exception as e:  # also when Pillow isn't installed
        print("  no picture", n["url"], e, file=sys.stderr)
        return None


def place_pics(items):
    """Put the headlines' own pictures into docs/pics/news, and take out the ones no longer used."""
    folder = os.path.join(HERE, "docs", "pics", "news")
    os.makedirs(folder, exist_ok=True)
    used = set()
    for n in items or []:
        if n.get("img", "").startswith("news/"):
            files = [n["img"][5:] + end for end in (".jpg", "-s.jpg")]
            for f in files:
                if os.path.exists(os.path.join(CACHE, "pics", f)):
                    shutil.copyfile(os.path.join(CACHE, "pics", f), os.path.join(folder, f))
            if all(os.path.exists(os.path.join(folder, f)) for f in files):
                used.update(files)
                continue
            del n["img"]
        n.setdefault("img", stock_pic(n))
    for f in os.listdir(folder):
        if f not in used:
            os.remove(os.path.join(folder, f))


def feed_field(item, *names):
    for n in names:
        m = re.search(rf"<{n}\b[^>]*>(.*?)</{n}>", item, re.S)
        if m and m.group(1).strip():
            return re.sub(r"\s+", " ", html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", m.group(1)))).strip()
    return ""


def feed_items(url):
    """The (title, link, time, topics) of everything in a feed."""
    text = get(url.replace("{year}", str(dt.date.today().year)), tries=2).decode("utf-8", "replace")
    if url.endswith(".json"):  # the U.S. Treasury has no feed, but the list its own page is built from
        rows = json.loads(text)["items"]
        if dt.date.today().month == 1:
            rows += json.loads(get(url.replace("{year}", str(dt.date.today().year - 1)), tries=2))["items"]
        return [(re.sub(r"\s+", " ", r["title"]).strip(), urllib.parse.urljoin(url, r["url"]), r["datetime"],
                 f"{r.get('sectionSlug')} {(r.get('subcategory') or {}).get('slug')}") for r in rows]
    return [(feed_field(i, "title"),
             feed_field(i, "link") or (re.search(r'<link[^>]*href="([^"]+)"', i) or [None, ""])[1],
             feed_field(i, "pubDate", "dc:date", "published", "updated"),
             html.unescape(" ".join(re.findall(r"<category[^>]*>(.*?)</category>", i, re.S))))
            for i in re.findall(r"<(?:item|entry)\b.*?</(?:item|entry)>", text, re.S)[:100]]


def calm(title):
    """A headline typed all in capitals, in ordinary ones."""
    words = title.split()
    if len(words) < 4 or sum(c.isupper() for c in title) < .8 * sum(c.isalpha() for c in title):
        return re.sub(r"^READOUT: ", "Readout: ", title)
    small = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "with"}
    keep = {"US", "U.S.", "USA", "UK", "EU", "UAE", "G7", "G20", "NATO", "AI", "FISA", "USMCA", "WTO", "IRS", "LNG"}
    return " ".join(w if w.strip(",:;()") in keep else w.lower() if i and w.lower() in small
                    else "-".join(x.capitalize() for x in w.split("-")) for i, w in enumerate(words))


def news():
    now = dt.datetime.now(dt.timezone.utc)
    since = now - dt.timedelta(days=NEWS_DAYS)
    out, seen, said, ok = [], set(), {}, 0
    for src, kind, url in NEWS_FEEDS:
        if src == "wh":
            time.sleep(3)  # it answers "too many requests" to pages asked for back to back
        try:
            items = feed_items(url)
        except Exception as e:
            print("  news skip", src, e, file=sys.stderr)
            continue
        ok += 1
        for title, link, stamp, cats in items:
            title = re.sub(r"^\d{4}-\d\d-\d\d - |\s*\*$", "", title)  # the SNB starts titles with the date, the EU ends updated ones with *
            link = re.sub(r"^http://", "https://", link)  # the Bank of Japan's feed links over plain http
            if not title or not link.startswith("https://") or link in seen or title.endswith(" time series") \
                    or "-restricted/" in link:  # the SNB's page for journalists
                continue
            if src == "ust":
                k = "talk" if re.search(r"remarks|testimon", cats) else "gov"
            else:
                k = kind(title, link, cats) if callable(kind) else kind
            if not k:
                continue
            day = ""
            try:
                t = email.utils.parsedate_to_datetime(stamp)
            except (TypeError, ValueError):
                try:
                    t = dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                except ValueError:  # the Fed's feeds leave the date empty; it is in the link
                    m = re.search(r"(20\d\d)(\d\d)(\d\d)", link)
                    if not m:
                        continue
                    day = f"{m[1]}-{m[2]}-{m[3]}"
                    t = dt.datetime.fromisoformat(day + "T12:00:00+00:00")
            if t.tzinfo is None:
                t = t.replace(tzinfo=dt.timezone.utc)
            if not day and (t.hour, t.minute) == (0, 0):  # midnight means the feed gives only the day
                day = t.date().isoformat()
            # The same headline again within two days is the same news posted twice.
            if t < since or abs(t - said.get((src, title), since - dt.timedelta(days=9))) < dt.timedelta(days=2):
                continue
            seen.add(link)
            said[src, title] = t
            out.append({"src": src, "kind": k, "title": calm(title)[:300], "url": link,
                        **({"day": day} if day else {"t": t.astimezone(dt.timezone.utc).isoformat(timespec="minutes")})})
    if not ok:
        raise RuntimeError("no news feed answered")
    for n in out:
        own = own_pic(n)
        n["img"] = "news/" + own if own else stock_pic(n)
    return sorted(out, key=lambda x: x.get("t") or x["day"] + "T23:59", reverse=True)


# What hedge funds and prop trading firms publish themselves: market notes, memos and blog posts. As with the news, only the
# headline, its date and its link are kept. Firms with a feed that scripts may read are read from it. The others are read from
# the public page that lists their posts: Oaktree, AQR and Topstep have no feed, and the
# robots.txt of Earn2Trade and City Traders Imperium keeps scripts off theirs. Man Group is left out: GitHub's servers get
# its insights page without the posts.
# Short name, name, hedge fund or prop firm, address people get, and what is read, with how a page marks up its posts.
MDY = r"(?P<date>[A-Z][a-z]{2,8} \d{1,2}, 20\d\d)"
FIRMS = {
    "bw": ("BW", "Bridgewater Associates", "fund", "https://www.bridgewater.com/research-and-insights", "https://www.bridgewater.com/research-and-insights.rss", None),
    "oak": ("OAK", "Oaktree Capital", "fund", "https://www.oaktreecapital.com/insights/memos", "https://www.oaktreecapital.com/insights/memos",
            r'datetime=">?(?P<date>20\d\d-\d\d-\d\d)[^>]*>[^<]*</time> ?<a class="oc-title-link" href="(?P<link>/insights/memo/[^"]+)">(?P<title>.*?)</a>'),
    "aqr": ("AQR", "AQR Capital Management", "fund", "https://www.aqr.com/Insights/Research", "https://www.aqr.com/Insights/Research",
            r'href="(?P<link>/Insights/Research/[^"]+)"[^>]*>(?P<title>[^<]+)</a> ?</h2> ?<p class="article__date[^>]*> ?' + MDY),
    "ts": ("2S", "Two Sigma", "fund", "https://www.twosigma.com/articles/", "https://www.twosigma.com/articles/feed/", None),
    "cres": ("CRES", "Crescat Capital", "fund", "https://www.crescat.net/", "https://www.crescat.net/feed/", None),
    "ftmo": ("FTMO", "FTMO", "prop", "https://ftmo.com/en/blog/", "https://ftmo.com/en/blog/feed/", None),
    "tops": ("TOP", "Topstep", "prop", "https://www.topstep.com/blog/", "https://www.topstep.com/blog/",
             r'href="(?P<link>/blog/[^"]+)"[^>]*><h5>(?P<title>.*?)</h5>(?:(?!<h5>).)*?class="plain-text"> ?' + MDY),
    "e2t": ("E2T", "Earn2Trade", "prop", "https://www.earn2trade.com/blog/", "https://www.earn2trade.com/blog/",
            r'<a href="(?P<link>https://www\.earn2trade\.com/blog/[^"]+)"(?:(?!</a>).)*?-title">(?P<title>.*?)</h\d>(?:(?!</a>).)*?<time[^>]*>' + MDY),
    "cti": ("CTI", "City Traders Imperium", "prop", "https://citytradersimperium.com/blog/", "https://citytradersimperium.com/category/market-news/",
            r'class="blog-card-meta">' + MDY + r'(?:(?!</h2>).)*?<a href="(?P<link>https://citytradersimperium\.com/[^"]+)">(?P<title>.*?)</a>'),
}
FIRM_DAYS = 60  # some post only once a month
FIRM_KINDS = ("fund", "prop")
NEWS_SOURCES.update({k: {"short": f[0], "name": f[1], "url": f[3]} for k, f in FIRMS.items()})
# Not market news: Two Sigma's puzzles and staff portraits, and advertising for discounts.
FIRM_SKIP = re.compile(r"^(?:Puzzle|Meet the PhD|Over Coffee)\b|\brefer(?:ral)?\b|\bdiscount|\bpromo\b|giveaway|\bblack friday\b|\d% off", re.I)


def firm_posts(url, pattern):
    """The (title, link, day or time) of a firm's posts."""
    if not pattern:
        return [(title, link, email.utils.parsedate_to_datetime(stamp)) for title, link, stamp, _ in feed_items(url) if stamp]
    page, out = re.sub(r"\s+", " ", re.sub(r"<(script|style)\b.*?</\1>", "", get(url, tries=2).decode("utf-8", "replace"), flags=re.S)), []
    for m in re.finditer(pattern, page):
        g = m.groupdict()
        for form in ("%Y-%m-%d", "%b %d, %Y", "%B %d, %Y"):
            try:
                day = dt.datetime.strptime(g["date"], form).date()
            except ValueError:
                continue
            out.append((re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", g["title"]))).strip(), urllib.parse.urljoin(url, g["link"]), day))
            break
    return out


def firms():
    """The posts of the last 60 days. A firm whose site doesn't answer, or has changed, keeps the ones found last time."""
    now = dt.datetime.now(dt.timezone.utc)
    since, path, had, out, ok = (now - dt.timedelta(days=FIRM_DAYS)).date().isoformat(), os.path.join(CACHE, "firms.json"), [], [], 0
    if os.path.exists(path):
        had = json.load(open(path))["v"] or []
    for src, (_, name, kind, _, url, pattern) in FIRMS.items():
        got = {}
        try:
            posts = firm_posts(url, pattern)
            if not posts:
                raise RuntimeError("no posts found on the page")
            for title, link, when in posts:
                if not title or not link.startswith("https://") or link in got or FIRM_SKIP.search(title):
                    continue
                at = {"t": when.astimezone(dt.timezone.utc).isoformat(timespec="minutes")} if isinstance(when, dt.datetime) else {"day": when.isoformat()}
                got[link] = {"src": src, "kind": kind, "title": calm(title)[:300], "url": link, **at}
            ok += 1
        except Exception as e:
            print("  firm skip", name, e, "- keeping its last posts", file=sys.stderr)
            got = {n["url"]: n for n in had if n["src"] == src}
        new = [n for n in got.values() if since <= (n.get("t") or n["day"])[:10] <= now.date().isoformat()]
        print(f"  {name}: {len(new)}", file=sys.stderr)
        out += new
    if not ok:
        raise RuntimeError("no firm's site answered")
    return out


# The stocks the Market page's search finds by name: companies on Nasdaq and the New York exchanges, from Wikidata
# (public domain, CC0), best known first, and the funds people look up most. Any other ticker can still be typed in.
WIKIDATA = "https://query.wikidata.org/sparql?"
EXCHANGES = ("Q82059", "Q13677", "Q846626")  # Nasdaq, New York Stock Exchange, NYSE American
FUNDS = {"SPY": "SPDR S&P 500 ETF", "VOO": "Vanguard S&P 500 ETF", "QQQ": "Invesco QQQ (Nasdaq 100) ETF", "VTI": "Vanguard Total Stock Market ETF",
         "DIA": "SPDR Dow Jones ETF", "IWM": "iShares Russell 2000 ETF", "GLD": "SPDR Gold Shares ETF", "SLV": "iShares Silver Trust ETF",
         "USO": "United States Oil Fund", "TLT": "iShares 20+ Year Treasury Bond ETF", "HYG": "iShares High Yield Corporate Bond ETF",
         "ARKK": "ARK Innovation ETF", "SMH": "VanEck Semiconductor ETF", "SOXX": "iShares Semiconductor ETF", "IBIT": "iShares Bitcoin Trust ETF",
         "XLF": "Financial Select Sector SPDR ETF", "XLE": "Energy Select Sector SPDR ETF", "XLK": "Technology Select Sector SPDR ETF",
         "XLV": "Health Care Select Sector SPDR ETF", "XLY": "Consumer Discretionary Select Sector SPDR ETF",
         "XLP": "Consumer Staples Select Sector SPDR ETF", "XLI": "Industrial Select Sector SPDR ETF", "XLU": "Utilities Select Sector SPDR ETF",
         "VXUS": "Vanguard Total International Stock ETF", "EEM": "iShares MSCI Emerging Markets ETF", "EFA": "iShares MSCI EAFE ETF",
         "VNQ": "Vanguard Real Estate ETF", "SCHD": "Schwab US Dividend Equity ETF", "JEPI": "JPMorgan Equity Premium Income ETF",
         "TQQQ": "ProShares UltraPro QQQ", "SQQQ": "ProShares UltraPro Short QQQ"}


MORE = {"SNDK": "Sandisk", "CELH": "Celsius Holdings", "B": "Barrick Mining"}  # missing from Wikidata, or under an old ticker there
GONE = {"GOLD"}  # tickers Wikidata still gives to a company that has changed its own


def filers():
    """The SEC numbers of companies that filed a report in the last year."""
    y, q, out = dt.date.today().year, (dt.date.today().month - 1) // 3 + 1, set()
    for _ in range(5):
        for what in ("dei/EntityCommonStockSharesOutstanding/shares", "us-gaap/Assets/USD"):
            try:
                out |= {r["cik"] for r in json.loads(get("https://data.sec.gov/api/xbrl/frames/%s/CY%dQ%dI.json" % (what, y, q), tries=1))["data"]}
            except Exception as e:
                print("  no SEC filers for", what, y, q, e, file=sys.stderr)
        y, q = (y, q - 1) if q > 1 else (y - 1, 4)
    if len(out) < 4000:
        raise RuntimeError("too few SEC filers: %d" % len(out))
    return out


def stocks():
    """[ticker, name] for each stock, best known first. US companies that stopped filing with the SEC have left the
    exchanges, whatever Wikidata says; foreign ones file in other ways, so those stay."""
    found, act = {}, filers()
    for ex in EXCHANGES:
        q = ("SELECT ?i ?iLabel ?t ?n ?c ?k WHERE { ?i p:P414 ?s . ?s ps:P414 wd:%s ; pq:P249 ?t . FILTER NOT EXISTS { ?s pq:P582 ?end } "
             "FILTER NOT EXISTS { ?i wdt:P576 ?gone } FILTER NOT EXISTS { ?i wdt:P31 wd:Q223371 } ?i wikibase:sitelinks ?n . "  # Q223371: a stock index
             "OPTIONAL { ?i wdt:P5531 ?c } OPTIONAL { ?i wdt:P17 ?k } "  # P5531: its SEC number, P17: its country
             'SERVICE wikibase:label { bd:serviceParam wikibase:language "en,mul". } }') % ex
        for b in json.loads(get(WIKIDATA + urllib.parse.urlencode({"query": q, "format": "json"})))["results"]["bindings"]:
            tk, name = b["t"]["value"].strip().upper().replace("-", "."), b["iLabel"]["value"].strip()
            if re.fullmatch(r"[A-Z]{1,5}(\.[A-Z])?", tk) and not re.fullmatch(r"Q\d+", name) and tk not in GONE:
                x = found.setdefault((tk, b["i"]["value"]), [name, int(b["n"]["value"]), set(), set()])
                x[2].update(int(v) for v in [b.get("c", {}).get("value", "")] if v.isdigit())
                x[3].add(b.get("k", {}).get("value", "").rsplit("/", 1)[-1])
        time.sleep(2)
    best = {}
    for (tk, _), (name, n, ciks, lands) in found.items():
        left = ciks and not ciks & act and (lands == {""} or "Q30" in lands)  # Q30: the United States
        if not left and n > best.get(tk, ("", -1))[1]:
            best[tk] = (name, n)
    if len(best) < 2000:
        raise RuntimeError("the stock list is too short: %d" % len(best))
    own = {**FUNDS, **MORE}
    return [[t, n] for t, n in own.items()] + [[t, v[0]] for t, v in sorted(best.items(), key=lambda x: -x[1][1]) if t not in own]


# More companies on the Earnings page: the largest ones after those in EARNINGS, up to LARGEST in all. The page loads them
# on their own (docs/earnings.json for the calendar and the list, docs/co/TICKER.json when one is opened), so it stays quick.
# Size is the market value of the freely traded shares, which each company puts on the cover of its yearly report.
LARGEST = 1000
MORE_PER_RUN = 150  # about two minutes
FIGURES = 2  # one more when the way the figures are worked out changes: every company is then read again, some each run
BANKS = {"6021", "6022", "6029", "6035", "6036", "6712"}
CO = os.path.join(HERE, "docs", "co")


def largest():
    """[SEC number, name, size in dollars] of the largest companies, largest first, the ones in EARNINGS included."""
    y, q, size = dt.date.today().year, (dt.date.today().month - 1) // 3 + 1, {}
    frame = lambda what, per: (sec(f"https://data.sec.gov/api/xbrl/frames/{what}/USD/{per}.json") or {}).get("data", [])
    for n in range(8, -1, -1):  # two years of quarters, the newest last
        k = y * 4 + q - 1 - n
        for r in frame("dei/EntityPublicFloat", f"CY{k // 4}Q{k % 4 + 1}I"):
            size[r["cik"]] = [r["entityName"], r["val"]]
    if len(size) < 3000:
        raise RuntimeError("too few company sizes: %d" % len(size))
    top, base = {int(c) for _, ciks, _ in earnings_list() for c in ciks}, {}
    for what, per in [("us-gaap/Assets", f"CY{y - 1}Q4I"), ("us-gaap/Assets", f"CY{y - (q == 1)}Q{(q - 2) % 4 + 1}I"), ("us-gaap/Revenues", f"CY{y - 1}"),
                      ("us-gaap/RevenueFromContractWithCustomerExcludingAssessedTax", f"CY{y - 1}")]:
        for r in frame(what, per):
            base[r["cik"]] = max(base.get(r["cik"], 0), r["val"])
    for cik, x in size.items():
        if cik not in top and (x[1] > 150e9 or x[1] > 60 * max(base.get(cik, 0), 5e7)):  # a wrong number of zeros
            x[1] /= 1e6 if x[1] > 1e15 else 1e3
    # Newly listed ones don't have a yearly report with a value yet. Profit says enough about the size of those.
    for r in [*frame("us-gaap/NetIncomeLoss", f"CY{y - 1}"), *frame("us-gaap/NetIncomeLoss", f"CY{y - 2}")]:
        if size.get(r["cik"], ["", 0])[1] < 1e6 and r["val"] > 1.5e8:
            size[r["cik"]] = [r["entityName"], r["val"] * 15]
    rows = sorted(([c, n, round(v)] for c, (n, v) in size.items()), key=lambda r: -r[2])
    return rows[:LARGEST * 2]


SUFFIX = re.compile(r"[,\s]+(the|inc|incorporated|corp|corporation|co|company|companies|ltd|limited|plc|n\.?v|s\.?a|s\.?e|ag|l\.?p|llc|lp|trust|"
                    r"/[a-z]{2,3}/?|\(the\)|& co|and company)\.?$", re.I)


def short_name(name):
    """Apple Inc. -> Apple. Names the SEC has in capitals get small letters, apart from short ones that read as initials."""
    name = re.sub(r"\s+", " ", re.sub(r"[\u00a0\ufffd\u0092]+", lambda m: "'" if m[0] in "\u0092" else " ", name)).strip()
    name = re.sub(r"\s*/[A-Za-z]{2,4}/?$", "", name)
    full = name
    while True:
        cut = SUFFIX.sub("", name).rstrip(" ,&.")
        if cut == name or len(cut) < 2:
            break
        name = cut
    if re.fullmatch(r"(?i)the \S+( \S+)?", full) or len(name) < 3:
        name = re.sub(r"(?i)^the ", "", name)
    letters = re.sub(r"[^A-Za-z]", "", name)
    if letters and letters == letters.upper() and len(letters) > 4:
        small = {"of", "and", "the", "for", "in", "de", "a", "at", "on"}
        name = " ".join(w if len(w) <= 3 and w.lower() not in small and not re.search(r"[AEIOUY]", w) else
                        w.lower() if i and w.lower() in small else re.sub(r"[A-Za-z']+", lambda m: m[0][0].upper() + m[0][1:].lower(), w)
                        for i, w in enumerate(name.split(" ")))
    return name


# Names the rules above get wrong, or that people know better by another one
NAMES = dict(x.split("|") for x in """MRSH|Marsh;BILL|BILL;BROS|Dutch Bros;FNB|F.N.B.;MCK|McKesson;MCO|Moody's;CRH|CRH;TROW|T. Rowe Price;USFD|US Foods;VICI|VICI Properties;CNP|CenterPoint Energy;UMBF|UMB Financial
OGE|OGE Energy;LEA|Lear;MOG-A|Moog;MKC|McCormick;NSC|Norfolk Southern;NTRS|Northern Trust;ET|Energy Transfer;EPD|Enterprise Products Partners;COO|CooperCompanies
LITE|Lumentum;FHN|First Horizon;J|Jacobs;CART|Instacart;VFC|VF Corporation;BNY|BNY;NWSA|News Corp;FOXA|Fox Corporation;CI|Cigna;SO|Southern Company
WMB|Williams Companies;ROST|Ross Stores;FWONA|Formula One (Liberty Media);BJ|BJ's Wholesale Club;DKNG|DraftKings;SN|SharkNinja;TKO|TKO Group;FTAI|FTAI Aviation
ONC|BeOne Medicines;MARA|MARA Holdings;UFPI|UFP Industries;STAG|STAG Industrial;OMF|OneMain;HQY|HealthEquity;EXLS|ExlService;SSB|SouthState;FCFS|FirstCash
WSC|WillScot;IDA|IDACORP;EGP|EastGroup Properties;NNN|NNN REIT;SBRA|Sabra Health Care REIT;STEP|StepStone Group;AGNC|AGNC Investment;CG|Carlyle;LH|Labcorp
ESS|Essex Property Trust;CPT|Camden Property Trust;WAB|Wabtec;SW|Smurfit Westrock;STWD|Starwood Property Trust;CRDO|Credo Technology;AMTM|Amentum
CCC|CCC Intelligent Solutions;ST|Sensata Technologies;MTSI|MACOM;MTD|Mettler-Toledo;CHRW|C.H. Robinson;RJF|Raymond James;EL|Estée Lauder;FERG|Ferguson
VMRK|Vivmark Residential;POOL|Pool Corporation;IONQ|IonQ;GRMN|Garmin;BAM|Brookfield Asset Management;FICO|FICO (Fair Isaac);OBDC|Blue Owl Capital Corporation
NEU|NewMarket;LAMR|Lamar Advertising;MELI|MercadoLibre;RCL|Royal Caribbean;TDG|TransDigm;HLT|Hilton;MSGS|Madison Square Garden Sports;KKR|KKR;CME|CME Group
BDX|BD (Becton Dickinson);IBKR|Interactive Brokers;RPRX|Royalty Pharma;TW|Tradeweb;BAH|Booz Allen Hamilton;HIMS|Hims & Hers;BBWI|Bath & Body Works
GEN|Gen Digital;WTW|WTW;PCG|PG&E;FIS|FIS;PEG|PSEG;GWW|Grainger;LNC|Lincoln Financial;CAG|Conagra Brands;SIRI|SiriusXM;CPB|Campbell's;SLM|Sallie Mae
WRB|W. R. Berkley;RDN|Radian Group;ELF|e.l.f. Beauty;HRB|H&R Block;CHD|Church & Dwight;FIX|Comfort Systems USA;ALAB|Astera Labs;RBRK|Rubrik
VRT|Vertiv;CRBG|Corebridge Financial;EQH|Equitable;VOYA|Voya Financial;TMDX|TransMedics;IRTC|iRhythm;WTRG|Essential Utilities;GPN|Global Payments""".replace("\n", ";").split(";"))
NOT_SHARES = {823277, 1376986, 1527469}  # CHS, the Tennessee Valley Authority and Athene list only preferred shares or bonds


def filed_under():
    """Filing -> SEC number its figures are kept under. A report that a company files together with its own subsidiaries (Southern
    Company with Georgia Power) has the group's figures under the number of one of them, and which one changes."""
    y, q, out = dt.date.today().year, (dt.date.today().month - 1) // 3 + 1, {}
    per = [f"CY{k // 4}Q{k % 4 + 1}" for k in range(y * 4 + q - 1 - 12, y * 4 + q)] + [f"CY{y - n}" for n in (3, 2, 1)]
    for what in ("NetIncomeLoss", "ProfitLoss", "Revenues"):
        for k in per:
            for r in (sec(f"https://data.sec.gov/api/xbrl/frames/us-gaap/{what}/USD/{k}.json") or {}).get("data", []):
                out.setdefault(r["accn"], set()).add(r["cik"])
    return {a: sorted(c) for a, c in out.items()}


def one_company(cik, cover, names, today, under):
    """A record for docs/co/, or why this company can't have one."""
    c = f"{cik:010d}"
    sub = sec(f"https://data.sec.gov/submissions/CIK{c}.json") or {}
    tks = [t for t, ex in zip(sub.get("tickers") or [], sub.get("exchanges") or []) if ex in ("NYSE", "Nasdaq", "CBOE", "TXSE") and "-P" not in t]
    if not tks:
        return "not on a US exchange"
    if cik in NOT_SHARES or sub.get("sic") == "6221" or re.search(r"\b(ETF|ETFs|Bitcoin|Ether|ProShares)\b", sub["name"], re.I):
        return "not a company with shares"
    rec = sub["filings"]["recent"]
    if "10-Q" not in rec["form"]:
        return "no quarterly results at the SEC"
    facts = (sec(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{c}.json") or {}).get("facts", {}).get("us-gaap")
    if not facts:
        return "no figures"
    mine = {a for a, f in zip(rec["accessionNumber"], rec["form"]) if f in ("10-Q", "10-K", "10-Q/A", "10-K/A")}
    for other in {c for a in mine for c in under.get(a, [])} - {cik}:
        more = (sec(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{other:010d}.json") or {}).get("facts", {}).get("us-gaap", {})
        for tag, t in more.items():
            for unit, rows in t["units"].items():
                have = facts.setdefault(tag, {"units": {}})["units"].setdefault(unit, [])
                seen = {(v["accn"], v.get("start"), v["end"]) for v in have}
                have += [v for v in rows if v["accn"] in mine and (v["accn"], v.get("start"), v["end"]) not in seen]
    return sub, tks, facts


def record(cik, got, cover, names, today):
    sub, tks, facts = got
    c = f"{cik:010d}"
    FACTS[c] = facts
    try:
        rev, ni, eps, _, _, redone = figures([c], sub.get("sic") in BANKS, (sub.get("sic") or "")[:2] == "65" or sub.get("sic") == "6798")
        e = reports([c], [sub], eps[0], today, True)
    finally:
        del FACTS[c]
    if not e["past"] or e["past"][-1]["date"] < (today - dt.timedelta(days=200)).isoformat():
        return "no results lately"
    if len(ni[0]) < 2 and len(rev[0]) < 2:
        return "no quarterly figures"
    tk = min(tks, key=len) if len(tks[0]) > 4 else tks[0]
    short, known = short_name(cover or sub["name"]), names.get(tk.replace("-", "."), "")
    first = lambda n: re.sub(r"[^a-z0-9]", "", re.sub(r"^the ", "", n.lower()))[:4]
    if known and first(known) == first(short) and len(known) <= len(short) + 8:
        short = SUFFIX.sub("", known).rstrip(" ,&.") or known  # Wikidata's, as people write it
    short = NAMES.get(tk, short)
    return {"tk": tk, "cik": cik, "e": {"name": short, **e},
            "c": {"name": sub["name"], "short": short, "rev_q": rev[0], "rev_a": rev[1], "ni_q": ni[0], "ni_a": ni[1], "eps_q": eps[0],
                  "ya": {"rev": rev[2], "ni": ni[2], "eps": eps[2]}, "redone": redone}}


def new_results(since):
    """SEC numbers of the companies that filed results or a quarterly or yearly report since a day."""
    out = {}
    for form in ("8-K", "10-Q", "10-K"):
        for frm in range(0, 9900, 100):
            j = sec(EFTS + urllib.parse.urlencode({"q": "", "forms": form, "dateRange": "custom", "startdt": since, "enddt": dt.date.today().isoformat(), "from": frm}))
            hits = j["hits"]["hits"]
            for h in hits:
                x = h["_source"]
                if form != "8-K" or "2.02" in (x.get("items") or []):
                    for c in x["ciks"]:
                        out[int(c)] = max(out.get(int(c), ""), x["file_date"])
            if len(hits) < 100:
                break
    return out


def more_companies(limit=MORE_PER_RUN):
    """Brings docs/co/ up to date: companies not read yet (largest first), then those with new filings, then the oldest copies."""
    keep = os.path.join(CACHE, "co")  # what earlier runs read, next to the copies that came with the site's files
    os.makedirs(CO, exist_ok=True)
    os.makedirs(keep, exist_ok=True)
    have = {}
    for d in (CO, keep):
        for f in os.listdir(d):
            r = json.load(open(os.path.join(d, f), encoding="utf-8"))
            if r["at"] >= have.get(r["cik"], {"at": ""})["at"]:
                have[r["cik"]] = r
    nopath = os.path.join(CACHE, "co-no.json")
    no = {int(k): v for k, v in json.load(open(nopath)).items()} if os.path.exists(nopath) else {}
    size = section("largest", largest, 24 * 7)["v"] or []
    own = {int(c) for _, ciks, _ in earnings_list() for c in ciks}
    room, now = LARGEST - len(list(earnings_list())), dt.datetime.now(SOFIA)
    age = lambda at: (now - dt.datetime.fromisoformat(at)).total_seconds() / 3600
    cand = [r for r in size if r[0] not in own and not (r[0] in no and age(no[r[0]][1]) < 24 * 30)]
    cover = {r[0]: r[1] for r in cand}
    try:
        filed = new_results((now - dt.timedelta(days=3)).date().isoformat())
    except Exception as e:
        print("  new results", e, file=sys.stderr)
        filed = {}
    path = os.path.join(HERE, "docs", "stocks.json")
    names = dict(json.load(open(path, encoding="utf-8"))) if os.path.exists(path) else {}
    under = section("filed-under", filed_under, 20)["v"] or {}
    done = 0
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        tried = set()
        while done < limit:
            good = [r[0] for r in cand if r[0] not in no or age(no[r[0]][1]) >= 24 * 30][:room]
            new = [c for c in good if c not in have]
            late = [c for c in good if c in have and have[c]["at"][:10] <= filed.get(c, "") and age(have[c]["at"]) > 5]
            late += [c for c in good if c in have and have[c].get("v", 1) < FIGURES]
            old = sorted((c for c in good if c in have and age(have[c]["at"]) > 24 * 14), key=lambda c: have[c]["at"])[:20]
            todo = [c for c in dict.fromkeys(new + late + old) if c not in tried][:min(48, limit - done)]
            if not todo:
                break
            tried.update(todo)
            done += len(todo)
            for c, job in [(c, pool.submit(one_company, c, cover[c], names, now.date(), under)) for c in todo]:
                try:
                    got = job.result()
                    r = got if isinstance(got, str) else record(c, got, cover[c], names, now.date())
                except Exception as e:
                    print("  skip", c, cover[c], repr(e), file=sys.stderr)
                    continue
                at = now.isoformat(timespec="minutes")
                if isinstance(r, str):
                    no[c] = [r, at]
                    have.pop(c, None)
                else:
                    no.pop(c, None)
                    have[c] = {**r, "at": at, "v": FIGURES}
            print("  companies read:", done, file=sys.stderr)
    json.dump(no, open(nopath, "w"))
    tks, rows = {r[0] for r in earnings_list()}, []
    for c in [r[0] for r in size if r[0] in have and r[0] not in own]:
        if len(rows) < room and have[c]["tk"] not in tks:
            tks.add(have[c]["tk"])
            rows.append(have[c])
    if len(rows) < 100:
        raise RuntimeError("too few companies: %d" % len(rows))
    for f in os.listdir(CO):
        if f[:-5] not in tks:
            os.remove(os.path.join(CO, f))
    for r in rows:
        for d in (CO, keep):
            with open(os.path.join(d, r["tk"] + ".json"), "w", encoding="utf-8") as f:
                json.dump(r, f, ensure_ascii=False, separators=(",", ":"))
    # the order by size, for all of them
    val, mine = {r[0]: r[2] for r in size}, {}
    last = 4e12
    for tk, ciks, _ in earnings_list():  # already largest first; one without a value goes after the one before it
        last = mine[tk] = max([val.get(int(c), 0) for c in ciks] + [0]) or last - 1
    order = sorted([*mine.items(), *((r["tk"], val[r["cik"]]) for r in rows)], key=lambda x: -x[1])
    with open(os.path.join(HERE, "logos.txt")) as f:
        logos = dict(x.split() for x in f if x.strip() and x[0] != "#")
    return {"order": [tk for tk, _ in order], "co": {r["tk"]: [*brief(r), logos.get(r["tk"], "")] for r in rows}}


def brief(r):
    """[name, [reports: [quarter end, date, 0 before the open, 1 in the day, 2 after the close, EPS, a year earlier, revenue, a year earlier]], next]"""
    c, e = r["c"], r["e"]
    off = lambda a, b: abs((dt.date.fromisoformat(a) - dt.date.fromisoformat(b)).days)

    def rev(end, back=0):
        return next((v for d, v in c["rev_q"] if abs((dt.date.fromisoformat(end) - dt.date.fromisoformat(d)).days - back) < 11), None)

    def ya(end):
        i = next((i for i, (d, _) in enumerate(c["rev_q"]) if off(d, end) < 11), None)
        v = None if i is None else c["ya"]["rev"][i]
        return rev(end, 364) if v is None else v
    w = {"pre": 0, "mid": 1, "post": 2}
    n = e["next"]
    return [e["name"], [[p["end"], p["date"], w[p["when"]], p["eps"], p["eps_ya"], rev(p["end"]), ya(p["end"])] for p in e["past"]],
            n and [n["end"], n["date"], w[n["when"]], n["eps_ya"], rev(n["end"], 364)]]


CACHE = os.path.join(HERE, "cache")


def traders():
    """Accounts per country, from the totals the site keeps for its Traders registered map. Everyone can read them, without a key."""
    url = "https://firestore.googleapis.com/v1/projects/owlstreet-8d328/databases/(default)/documents/counts/world"
    n = json.loads(get(url, tries=1)).get("fields", {}).get("n", {}).get("mapValue", {}).get("fields", {})
    return {c: int(v.get("integerValue", 0)) for c, v in n.items()}


def section(name, fn, max_age_h=0):
    """Run one fetch; on failure fall back to the last good copy in cache/.
    With max_age_h, a good copy younger than that is used without fetching again."""
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, name + ".json")
    print(name, file=sys.stderr)
    if max_age_h and os.path.exists(path):
        val = json.load(open(path))
        if val["v"] and dt.datetime.now(SOFIA) - dt.datetime.fromisoformat(val["at"]) < dt.timedelta(hours=max_age_h):
            return val
    try:
        val = {"at": dt.datetime.now(SOFIA).isoformat(timespec="minutes"), "v": fn()}
        json.dump(val, open(path, "w"))
    except Exception as e:
        print("  FAILED", name, e, "- using cache", file=sys.stderr)
        val = json.load(open(path)) if os.path.exists(path) else {"at": None, "v": None}
    return val


# The site's data is split by page, so a phone opening the calendar only downloads what the calendar needs: data.js has
# the calendar, holidays, market clock and traders map, and each other page has a file of its own, loaded when it is
# opened or, quietly, once the first page is up. news_co: the company filings the News page lists (the last 60 days).
PARTS = {"co": ("companies", "earnings", "ipos"), "news": ("news", "news_co"),
         "mkt": ("fx", "fx_1d", "coins", "coin_hist", "coin_7d", "coin_1d", "fred")}


def write_site(data):
    since = (dt.date.today() - dt.timedelta(days=60)).isoformat()
    news_co = {}
    for tk, c in (data.get("companies") or {}).items():
        fs = [f for f in c.get("filings") or [] if f.get("form") in ("8-K", "10-Q", "10-K") and (f.get("date") or "") >= since]
        if fs:
            news_co[tk] = {"name": c.get("name"), "short": c.get("short"), "filings": fs}
    full = {**data, "news_co": news_co}
    inpart = {k for ks in PARTS.values() for k in ks}
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("window.OWL=" + json.dumps({k: v for k, v in full.items() if k not in inpart}, separators=(",", ":")) + ";\n")
    for p, ks in PARTS.items():
        with open(os.path.join(HERE, "docs", f"data-{p}.js"), "w", encoding="utf-8") as f:
            f.write(f"(window.OWLP||(window.OWLP={{}})).{p}=" + json.dumps({k: full.get(k) for k in ks}, separators=(",", ":")) + ";\n")


def snapshot():
    """The data the site has now: data.js and its page files."""
    d = {}
    for name in ["data.js"] + [f"data-{p}.js" for p in PARTS]:
        path = os.path.join(HERE, "docs", name)
        if os.path.exists(path):
            text = open(path, encoding="utf-8").read()
            d.update(json.loads(text[text.index('{"'):].rstrip().rstrip(";")))
    return d


def seed():
    """Without a cache (a first run, or one that GitHub has cleared) the snapshot that came with the site's files stands in for it."""
    if not os.path.exists(OUT):
        return
    d = snapshot()
    had = {"economic": {"events": d.get("calendar") or []}, "profiles": d.get("companies"),
           "crypto": [d.get(k) for k in ("coins", "coin_hist", "coin_7d", "coin_1d", "fx_1d")],
           "yields": {k: v for k, v in (d.get("fred") or {}).items() if k in YIELDS},
           "firms": [n for n in d.get("news") or [] if n["kind"] in FIRM_KINDS],
           **{k: d.get(k) for k in ("fx", "holidays", "earnings", "ipos", "news")}}
    os.makedirs(CACHE, exist_ok=True)
    for name, v in had.items():
        path, at = os.path.join(CACHE, name + ".json"), d["at"].get({"profiles": "companies", "yields": "yields" if "yields" in d["at"] else "fred"}.get(name, name))
        if v and at and not os.path.exists(path):
            json.dump({"at": at, "v": v}, open(path, "w"))


def main():
    seed()
    # Events from the earlier third-party calendar feed may still sit in a restored cache. Nothing reads
    # that file any more, and it is removed so it can't come back.
    if os.path.exists(os.path.join(CACHE, "calendar.json")):
        os.remove(os.path.join(CACHE, "calendar.json"))
    # A list of IPOs saved before the links to the amendments were added is fetched again right away.
    saved = os.path.join(CACHE, "ipos.json")
    ipo_age = 6 if os.path.exists(saved) and '"amended_url"' in open(saved).read() else 0
    # So are earnings worked out in an older way (see FIGURES).
    saved = os.path.join(CACHE, "earnings.json")
    eps_age = 5 if os.path.exists(saved) and f'"v": {FIGURES},' in open(saved).read() else 0
    data = {"built": dt.datetime.now(SOFIA).isoformat(timespec="minutes"), "at": {},
            "calendar_src": {**CALENDAR_SRC, "sources": {**calendar_sources.SOURCES, **holiday_sources.SOURCES, **NEWS_SOURCES}}}
    for name, fn, *age in [("economic", economic), ("fx", ecb), ("yields", yields, 5), ("crypto", crypto),
                           ("holidays", lambda: holiday_sources.build(get), 12), ("profiles", companies),
                           ("earnings", earnings, eps_age), ("ipos", ipos, ipo_age), ("news", news), ("firms", firms, 3), ("traders", traders)]:
        r = section(name, fn, *age)
        data["at"][name] = r["at"]
        if name == "crypto":
            v = r["v"] or ([], {}, {}, {}, {})
            data["coins"], data["coin_hist"] = v[0], v[1]
            data["coin_7d"], data["coin_1d"] = (v[2] if len(v) > 2 else {}), (v[3] if len(v) > 3 else {})
            data["fx_1d"] = v[4] if len(v) > 4 else {}
        elif name == "yields":  # shown with the other daily prices
            data["fred"] = r["v"] or {}
        elif name == "profiles":  # company pages, kept as "companies" in data.js
            data["companies"], data["at"]["companies"] = r["v"], r["at"]
            del data["at"]["profiles"]
        elif name == "economic":
            data["calendar"], data["at"]["calendar"] = (r["v"] or {}).get("events", []), r["at"]
        else:
            data[name] = r["v"]
    data["news"] = [n for n in data["news"] or [] if n["kind"] not in FIRM_KINDS]
    place_pics(data["news"])
    data["news"] = sorted(data["news"] + (data.pop("firms") or []), key=lambda x: x.get("t") or x["day"] + "T23:59", reverse=True)
    data["pics"] = list(PICS.values())
    write_site(data)
    # The sitemap for search engines: the site is one page, renewed with every build.
    with open(os.path.join(HERE, "docs", "sitemap.xml"), "w", newline="\n") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                f'  <url><loc>https://owlstreet.net/</loc><lastmod>{dt.date.today().isoformat()}</lastmod><changefreq>hourly</changefreq></url>\n</urlset>\n')
    try:
        history(data)
    except Exception as e:
        print("  FAILED history", e, file=sys.stderr)
    names = section("stocks", stocks, 24 * 7)["v"]
    if names:  # the names more_companies() uses
        with open(os.path.join(HERE, "docs", "stocks.json"), "w", encoding="utf-8") as f:
            json.dump(names, f, ensure_ascii=False, separators=(",", ":"))
    more = section("more", more_companies)["v"]
    if more:  # the page loads this one after it has opened
        with open(os.path.join(HERE, "docs", "earnings.json"), "w", encoding="utf-8") as f:
            json.dump(more, f, ensure_ascii=False, separators=(",", ":"))
    print("wrote", OUT, os.path.getsize(OUT), "bytes", file=sys.stderr)


if __name__ == "__main__":
    main()
