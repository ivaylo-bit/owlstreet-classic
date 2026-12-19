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
import csv, email.utils, hashlib, html, io, json, os, re, shutil, subprocess, sys, time, zipfile, datetime as dt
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


def ecb():
    z = zipfile.ZipFile(io.BytesIO(get("https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip")))
    text = z.read(z.namelist()[0]).decode()
    rd = list(csv.DictReader(io.StringIO(text)))
    keep = [k.strip() for k in rd[0].keys() if k.strip() and k.strip() != "Date"]
    cutoff = (dt.date.today() - dt.timedelta(days=3 * 365)).isoformat()
    series = {k: [] for k in keep}
    for r in rd:
        d = r["Date"].strip()
        if d < cutoff:
            continue
        for k in keep:
            v = (r.get(k) or r.get(" " + k) or "").strip()
            if v and v != "N/A":
                series[k].append([d, float(v)])
    return {k: sorted(v) for k, v in series.items() if len(v) > 100}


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
    # When CoinGecko turns a call away, the rest keep their hourly line.
    STABLE = {"USDT", "USDC", "USDS", "USDE", "DAI", "FDUSD", "PYUSD", "USD1", "BUIDL", "LEO", "WBTC", "STETH", "WSTETH",
              "WEETH", "WBETH", "FIGR_HELOC", "BSC-USD", "USDT0", "SUSDE", "CBBTC"}
    five, btc = {}, {}
    for cid in [c["id"] for c in coins if c["sym"] not in STABLE][:8] + ["pax-gold", "kinesis-silver"]:
        time.sleep(12)  # CoinGecko's free API turns away quicker calls
        try:
            d = json.loads(get(f"https://api.coingecko.com/api/v3/coins/{cid}/market_chart?vs_currency=usd&days=1", tries=2))
        except Exception as e:
            print("  skip 5-minute prices from", cid, e, file=sys.stderr)
            break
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
    return coins, hist, hourly7, five, fx


# FRED (St. Louis Fed) public CSVs, no key. id: (name, group, unit, source). The source is named next to each
# chart, as FRED asks for series marked "Copyrighted: Citation Required". Series marked "Copyrighted:
# Pre-Approval Required" are left out: the S&P 500, Nasdaq and Dow Jones indexes need their owners' written
# permission first (S&P Dow Jones Indices, Nasdaq). Checked on each series page on 18 Dec 2026.
FRED = {
    "NIKKEI225": ("Nikkei 225", "Indexes", "", "Nikkei"), "DTWEXBGS": ("US dollar index (broad)", "Indexes", "", "Federal Reserve"),
    "VIXCLS": ("VIX (S&P 500 volatility)", "Volatility", "", "Cboe"), "GVZCLS": ("Gold volatility (GVZ)", "Volatility", "", "Cboe"),
    "OVXCLS": ("Oil volatility (OVX)", "Volatility", "", "Cboe"),
    "DCOILWTICO": ("WTI crude oil", "Energy", "$/barrel", "EIA"), "DCOILBRENTEU": ("Brent crude oil", "Energy", "$/barrel", "EIA"),
    "DHHNGSP": ("Natural gas (Henry Hub)", "Energy", "$/MMBtu", "EIA"), "PURANUSDM": ("Uranium", "Energy", "$/lb, monthly", "IMF"),
    "PCOPPUSDM": ("Copper", "Metals", "$/tonne, monthly", "IMF"), "PALUMUSDM": ("Aluminium", "Metals", "$/tonne, monthly", "IMF"),
    "PNICKUSDM": ("Nickel", "Metals", "$/tonne, monthly", "IMF"), "PZINCUSDM": ("Zinc", "Metals", "$/tonne, monthly", "IMF"),
    "PLEADUSDM": ("Lead", "Metals", "$/tonne, monthly", "IMF"), "PTINUSDM": ("Tin", "Metals", "$/tonne, monthly", "IMF"),
    "PIORECRUSDM": ("Iron ore", "Metals", "$/tonne, monthly", "IMF"),
    "PWHEAMTUSDM": ("Wheat", "Agriculture", "$/tonne, monthly", "IMF"), "PMAIZMTUSDM": ("Corn", "Agriculture", "$/tonne, monthly", "IMF"),
    "PCOFFOTMUSDM": ("Coffee", "Agriculture", "cents/lb, monthly", "IMF"), "PSUGAISAUSDM": ("Sugar", "Agriculture", "cents/lb, monthly", "IMF"),
    "PCOCOUSDM": ("Cocoa", "Agriculture", "$/tonne, monthly", "IMF"),
    "DTB3": ("US 3-month bill yield", "Rates", "%", "Federal Reserve"), "DGS2": ("US 2-year yield", "Rates", "%", "Federal Reserve"),
    "DGS10": ("US 10-year yield", "Rates", "%", "Federal Reserve"), "DGS30": ("US 30-year yield", "Rates", "%", "Federal Reserve"),
    "T10Y2Y": ("US 10Y minus 2Y spread", "Rates", "%", "St. Louis Fed"),
}


def fred():
    out = {}
    for sid, (name, group, unit, src) in FRED.items():
        try:
            # FRED drops urllib connections; plain curl works.
            text = subprocess.run(["curl", "-sf", "-m", "60", "--retry", "2", f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}"],
                                  capture_output=True, check=True, text=True).stdout
        except Exception as e:
            print("  skip", sid, e, file=sys.stderr)
            continue
        monthly = "monthly" in unit
        cutoff = (dt.date.today() - dt.timedelta(days=(10 if monthly else 3) * 365)).isoformat()
        rows = []
        for line in text.splitlines()[1:]:
            d, _, v = line.partition(",")
            if d >= cutoff and v not in ("", "."):
                rows.append([d, round(float(v), 4)])
        if rows:
            out[sid] = {"name": name, "group": group, "unit": unit, "src": src, "s": rows}
    return out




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


def periods(facts, tags, unit="USD"):
    """Merge all tags: single quarters and fiscal years, keyed by period end date.
    Fiscal Q4 is not filed on its own (it sits in the 10-K), so it is derived as
    full year minus the three reported quarters."""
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
        was = [a1[end] and total / a1[end]] + [q1[k] and q[k] / q1[k] for k in inside]
        if unit == "USD" and max(was + [1]) - min(was + [1]) > .03:
            then = [(v, a1[k]) for k, v in by[report[end][1]].items() if 350 <= (D(end) - D(k)).days <= 380 and k in a1]
            sold = any(abs(v - w) > .02 * abs(w) for v, w in then)
            q[end] = a1[end] - sum((q if sold else q1)[k] for k in inside)
        else:
            q[end] = total - sum(q[k] for k in inside)
            if unit != "USD":
                q[end] = round(q[end], 4)
    # A company that moves its financial year files some quarters twice, a month or so apart: keep the newer run.
    ends = []
    for k in sorted(q, reverse=True):
        if not ends or (D(ends[-1]) - D(k)).days >= 75:
            ends.append(k)
    q = {k: q[k] for k in ends}
    return sorted(q.items())[-12:], sorted(a.items())[-6:]


def year_ago(tags, rows, unit, quarters, redone=None):
    """The figure a year earlier for each of `quarters` ([end, value], oldest first), or None. It comes from the
    company's own report on that quarter, which sets both side by side. A later split of the shares or of the
    business changes one of the two in newer filings, so figures from different filings may not compare.
    The fourth quarter is the full year minus the other three, for both years. If the quarter's own figure has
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
        """Value and year-earlier value from the first filing that has both."""
        for _, f in sorted(by.items(), key=lambda x: x[0]):
            if end in f[k]:
                old = [v for e, v in f[k].items() if abs((D(end) - D(e)).days - 364) <= 11]
                if old:
                    return f[k][end], old[0]
        return None

    ends, out = {e for f in by.values() for e in f[0]}, []
    for end, val in quarters:
        p = pair(end, 0)
        if not p:
            a, inside = pair(end, 1), three_before(end, ends)
            three = [pair(e, 0) for e in inside or []]
            if a and inside and all(three):
                p = a[0] - sum(x[0] for x in three), a[1] - sum(x[1] for x in three)
                if abs(val - p[0]) > .1 * abs(val):  # the year was restated and the quarters were not
                    p = None
        if not p:
            out.append(None)
            continue
        new, old = p
        if abs(val - new) > abs(new) * .02:  # restated or split since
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
SYK:310764:Stryker|GEV:1996810:GE Vernova|NEE:753308:NextEra Energy|TJX:109198:TJX|ETN:1551182:Eaton|PFE:78003:Pfizer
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
EPS_TAGS = ["EarningsPerShareDiluted", "IncomeLossFromContinuingOperationsPerDilutedShare"]
CASH_TAGS = ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "CashAndDueFromBanks", "Cash"]


def concept(ciks, tag, unit="USD"):
    """All the values of one figure, oldest filing first. Proxy statements (DEF 14A) are left out: many give the year's profit
    in thousands or millions without saying so."""
    rows = [v for c in ciks for v in ((sec(f"https://data.sec.gov/api/xbrl/companyconcept/CIK{c}/us-gaap/{tag}.json") or {})
                                      .get("units", {}).get(unit, [])) if "14A" not in v.get("form", "")]
    return sorted(rows, key=lambda v: v["filed"])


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
    order = [t for t, _ in got]
    q, a = periods({"facts": {"us-gaap": {t: {"units": {unit: r}} for t, r in got}}}, order, unit)
    return q, a, year_ago(order, dict(got), unit, q)


PROFILE_AGE_H, PROFILES_PER_RUN = 12, 40


def companies():
    """Refreshes at most PROFILES_PER_RUN companies a run, oldest first, each when its copy is PROFILE_AGE_H hours old.
    All 159 at once take about ten minutes, which with the other steps could pass the workflow's 20-minute limit."""
    path = os.path.join(CACHE, "profiles.json")
    prev = (json.load(open(path)).get("v") or {}) if os.path.exists(path) else {}
    now = dt.datetime.now(SOFIA)
    due = lambda tk: not prev.get(tk, {}).get("at") or now - dt.datetime.fromisoformat(prev[tk]["at"]) > dt.timedelta(hours=PROFILE_AGE_H)
    todo = sorted((r for r in earnings_list() if due(r[0])), key=lambda r: prev.get(r[0], {}).get("at") or "")[:PROFILES_PER_RUN]
    keep = {r[0] for r in earnings_list()}
    out, failed = {tk: v for tk, v in prev.items() if tk in keep}, 0
    soon = (dt.date.today() - dt.timedelta(days=400)).isoformat()
    for tk, ciks, short in todo:
        try:
            sub = sec(f"https://data.sec.gov/submissions/CIK{ciks[0]}.json")
            if not sub:
                raise RuntimeError("no filing list")
            # Revenue: the tag with the biggest latest full year among those with recent figures.
            rev_rows = {t: concept(ciks, t) for t in REV_TAGS}
            recent = {t: periods(facts_of(t, r), [t]) for t, r in rev_rows.items() if recent_q(t, r)}
            if "RevenuesNetOfInterestExpense" in recent:
                best = "RevenuesNetOfInterestExpense"
            else:
                best = max(recent, key=lambda t: (recent[t][1][-1][1] if recent[t][1] else 0, len(recent[t][0])), default=None)
            order = ([best] if best else []) + [t for t in REV_TAGS if t != best]
            rev = periods({"facts": {"us-gaap": {t: {"units": {"USD": rev_rows[t]}} for t in order}}}, order)
            redone = []  # a sign that part of the business was sold or split off
            rev = rev[0], rev[1], year_ago(order, rev_rows, "USD", rev[0], redone)
            ni = net_income(ciks)
            eps = first_recent(ciks, EPS_TAGS, "USD/shares")
            # A figure the company stopped filing in a form we can read would show as its latest: drop it.
            rev, ni, eps = [x if x[0] and x[0][-1][0] >= soon else ([], [], []) for x in (rev, ni, eps)]
            cash = None
            for tag in CASH_TAGS:
                rows = sorted((v["end"], v["val"]) for v in concept(ciks, tag) if "start" not in v)
                if rows and rows[-1][0] >= soon:
                    cash = rows[-1]
                    break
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
            "at": now.isoformat(timespec="minutes"),
        }
        print("  sec", tk, len(out[tk]["rev_q"]), "quarters", best, file=sys.stderr)
    return out


def sec(url):
    """One SEC request. None if the page doesn't exist, so a missing figure doesn't wait for retries."""
    time.sleep(0.12)  # SEC allows 10 requests a second
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "identity"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def report_history(subs):
    """Earnings announcements, oldest first, plus results announced since the last 10-Q or 10-K.
    Results are 8-K filings with item 2.02. Some companies use that item for other news too (Tesla's
    delivery numbers), so take the last one before the quarter's 10-Q or 10-K that is at least
    9 days after the quarter ended."""
    day = dt.timedelta(days=1)
    ends, results = {}, []
    for sub in subs:
        rec = sub["filings"]["recent"]
        for i, form in enumerate(rec["form"]):
            if form in ("10-Q", "10-K") and rec["reportDate"][i]:
                end = rec["reportDate"][i]
                ends[end] = min(ends.get(end, "9999"), rec["filingDate"][i])
            elif form == "8-K" and "2.02" in rec["items"][i]:
                t = dt.datetime.fromisoformat(rec["acceptanceDateTime"][i].replace("Z", "+00:00")).astimezone(NY)
                hm = t.hour * 60 + t.minute
                results.append({"date": t.date(), "when": "pre" if hm < 570 else "post" if hm >= 960 else "mid",
                                "url": f"https://www.sec.gov/Archives/edgar/data/{int(sub['cik'])}/{rec['accessionNumber'][i].replace('-', '')}/{rec['primaryDocument'][i]}"})
    out = []
    for end, filed in sorted(ends.items())[-13:]:
        end, filed = dt.date.fromisoformat(end), dt.date.fromisoformat(filed)
        hits = [r for r in results if end + 9 * day <= r["date"] <= filed + day]
        if hits:
            out.append({"end": end, **max(hits, key=lambda r: r["date"])})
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


def earnings():
    """Per company: a year of past reports (oldest first), the expected next one, and the dates and links of older
    reports for the company summary."""
    out, failed, today = {}, 0, dt.datetime.now(NY).date()
    since = today.replace(year=today.year - 1, day=1)
    for tk, ciks, name in earnings_list():
        try:
            hist, fresh = report_history([sec(f"https://data.sec.gov/submissions/CIK{c}.json") for c in ciks])
            nxt = next_report(hist)
            if nxt:  # results already out, but the 10-Q isn't filed yet
                done = [r for r in fresh if r["date"] >= nxt["end"] + dt.timedelta(days=9)]
                if done:
                    hist.append({**done[-1], "end": nxt["end"]})
                    nxt = next_report(hist)
                if nxt and (today - nxt["date"]).days > 21:  # the estimate was wrong, so show nothing
                    nxt = None
            # A few companies (Airbnb, General Dynamics) only file the second figure.
            for tag in ("EarningsPerShareDiluted", "IncomeLossFromContinuingOperationsPerDilutedShare"):
                rows = [v for c in ciks for v in ((sec(f"https://data.sec.gov/api/xbrl/companyconcept/CIK{c}/us-gaap/{tag}.json") or {})
                                                  .get("units", {}).get("USD/shares", []))]
                eps = periods({"facts": {"us-gaap": {tag: {"units": {"USD/shares": rows}}}}}, [tag], "USD/shares")[0]
                if eps and eps[-1][0] > (today - dt.timedelta(days=270)).isoformat():
                    break
        except Exception as e:
            print("  skip", tk, e, file=sys.stderr)
            failed += 1
            if failed > 10:
                raise RuntimeError("too many SEC failures")
            continue

        def eps_at(end):
            near = [v for d, v in eps if abs((dt.date.fromisoformat(d) - end).days) <= 10]
            return near[0] if near else None

        def pack(r):
            return {"end": r["end"].isoformat(), "date": r["date"].isoformat(), "when": r["when"], "eps": eps_at(r["end"]),
                    "eps_ya": eps_at(r["end"] - dt.timedelta(days=364)), **({"url": r["url"]} if "url" in r else {})}
        old = [[r["end"].isoformat(), r["date"].isoformat(), r["url"]] for r in hist if r["date"] < since and "url" in r]
        if len(hist) < 11:
            first = hist[0]["end"] - dt.timedelta(days=20)
            ends = [d for d, _ in eps if d < first.isoformat()]
            try:
                old = (older_reports(ciks, ends, hist[0]["date"].isoformat()) if ends else []) + old
            except Exception as e:  # only the links of old reports are missing then
                print("  older reports", tk, e, file=sys.stderr)
        out[tk] = {"name": name, "past": [pack(r) for r in hist if r["date"] >= since], "next": nxt and pack(nxt), "old": old}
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
        j = sec(EFTS + urllib.parse.urlencode({"q": '"applied to list" OR "apply to list" OR "approved for listing"',
                                                "forms": "S-1,F-1", "startdt": start, "enddt": today.isoformat(), "from": frm}))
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
        if (sub.get("sic") or "") in ("", "6221"):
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
        if rw and not priced:
            continue
        last = max(f[0] for f in [base, *amend[-1:], *([effect] if effect else [])])
        if (priced and priced[0] < start) or (not priced and last < start):
            continue
        addr = (sub.get("addresses") or {}).get("business") or {}
        out.append({"cik": cik, "name": sub["name"], "tk": (sub.get("tickers") or [""])[0], "exch": (sub.get("exchanges") or [""])[0] or "",
                    "ind": sub.get("sicDescription") or "", "spac": sub.get("sic") == "6770",
                    "loc": ", ".join(x for x in [(addr.get("city") or "").title(), addr.get("stateOrCountryDescription") or addr.get("stateOrCountry") or ""] if x),
                    "form": base[1], "filed": base[0], "filed_url": link(cik, base[2]),
                    "amended": amend[-1][0] if amend else "",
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


CACHE = os.path.join(HERE, "cache")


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


def main():
    # Events from the earlier third-party calendar feed may still sit in a restored cache. Nothing reads
    # that file any more, and it is removed so it can't come back.
    if os.path.exists(os.path.join(CACHE, "calendar.json")):
        os.remove(os.path.join(CACHE, "calendar.json"))
    data = {"built": dt.datetime.now(SOFIA).isoformat(timespec="minutes"), "at": {},
            "calendar_src": {**CALENDAR_SRC, "sources": {**calendar_sources.SOURCES, **holiday_sources.SOURCES, **NEWS_SOURCES}}}
    for name, fn, *age in [("economic", economic), ("fx", ecb), ("fred", fred), ("crypto", crypto),
                           ("holidays", lambda: holiday_sources.build(get), 12), ("profiles", companies),
                           ("earnings", earnings, 5), ("ipos", ipos, 6), ("news", news)]:
        r = section(name, fn, *age)
        data["at"][name] = r["at"]
        if name == "crypto":
            v = r["v"] or ([], {}, {}, {}, {})
            data["coins"], data["coin_hist"] = v[0], v[1]
            data["coin_7d"], data["coin_1d"] = (v[2] if len(v) > 2 else {}), (v[3] if len(v) > 3 else {})
            data["fx_1d"] = v[4] if len(v) > 4 else {}
        elif name == "profiles":  # company pages, kept as "companies" in data.js
            data["companies"], data["at"]["companies"] = r["v"], r["at"]
            del data["at"]["profiles"]
        elif name == "economic":
            data["calendar"], data["at"]["calendar"] = (r["v"] or {}).get("events", []), r["at"]
        else:
            data[name] = r["v"]
    place_pics(data["news"])
    data["pics"] = list(PICS.values())
    with open(OUT, "w") as f:
        f.write("window.OWL=" + json.dumps(data, separators=(",", ":")) + ";\n")
    names = section("stocks", stocks, 24 * 7)["v"]
    if names:  # a file of its own: the page only loads it when its search is used
        with open(os.path.join(HERE, "docs", "stocks.json"), "w", encoding="utf-8") as f:
            json.dump(names, f, ensure_ascii=False, separators=(",", ":"))
    print("wrote", OUT, os.path.getsize(OUT), "bytes", file=sys.stderr)


if __name__ == "__main__":
    main()
