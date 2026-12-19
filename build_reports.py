#!/usr/bin/env python3
"""Writes docs/reports.json: the yearly reports of large companies from outside the US.

The companies are in reports.txt, one a line: KEY|Name|website|Country|number. The number says where a company's reports are:
  - digits are its number (CIK) at the SEC: foreign companies listed in the US file a yearly 20-F or 40-F there
  - anything else is its Legal Entity Identifier at filings.xbrl.org, XBRL International's free index of the yearly
    reports that companies in Europe must publish with machine-readable figures (ESEF)
Both are free and need no account. What has been read is kept in cache/reports, so a second run only asks for what is new.
filings.xbrl.org is slow and run by a non-profit, so it is asked for two files at a time, and for three reports a company:
each has two years of figures.

Run:  python3 build_reports.py            (reads what is new, then writes docs/reports.json)
      python3 build_reports.py --sec      (only the companies at the SEC, which is quick; the others stay as they are)
      python3 build_reports.py --offline  (only from the cache)
"""
import concurrent.futures, gzip, json, math, os, re, sys, threading, time
import datetime as dt
import urllib.error, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache", "reports")
OUT = os.path.join(HERE, "docs", "reports.json")
SEC_UA, ESEF_UA, ESEF = "Owlstreet-prototype (research use)", "annual-report-reader/1.0", "https://filings.xbrl.org"
OFFLINE, ONLY_SEC = "--offline" in sys.argv, "--sec" in sys.argv
YEARS = 6
D, TODAY = dt.date.fromisoformat, dt.date.today().isoformat()
# Roughly what one unit of each currency is worth in dollars. Only used to put the largest companies first.
RATES = {"USD": 1, "EUR": 1.15, "GBP": 1.33, "JPY": .0065, "CNY": .14, "CAD": .72, "TWD": .032, "KRW": .0007, "INR": .0115, "BRL": .185,
         "MXN": .055, "DKK": .155, "SEK": .105, "NOK": .099, "CHF": 1.25, "ARS": .0007, "CLP": .00107, "COP": .00026, "IDR": .00006,
         "PHP": .0172, "ZAR": .058, "ILS": .3, "TRY": .024, "AUD": .66, "HKD": .128, "SGD": .77, "PEN": .29, "PLN": .27, "HUF": .003, "ISK": .008}
# The names of the figures in the filings, the best one first.
REVENUE = {"ifrs-full": ["Revenue", "RevenueFromContractsWithCustomers", "RevenueAndOperatingIncome", "RevenueFromRenderingOfTelecommunicationServices"],
           "us-gaap": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "RevenueFromContractWithCustomerIncludingAssessedTax"]}
INTEREST = {"ifrs-full": "InterestRevenueExpense", "us-gaap": "InterestIncomeExpenseNet"}
SALES, RENT = ["RevenueFromSaleOfGoods", "RevenueFromSaleOfGold"], ["RentalIncomeFromInvestmentProperty"]
PROFIT = {"ifrs-full": ["ProfitLossAttributableToOwnersOfParent", "ProfitLoss", "ProfitLossAttributableToOrdinaryEquityHoldersOfParentEntity"],
          "us-gaap": ["NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"]}
EPS = {"ifrs-full": ["DilutedEarningsLossPerShare", "BasicEarningsLossPerShare", "BasicAndDilutedEarningsLossPerShare",
                     "DilutedEarningsLossPerShareFromContinuingOperations", "BasicEarningsLossPerShareFromContinuingOperations"],
       "us-gaap": ["EarningsPerShareDiluted", "EarningsPerShareBasic", "EarningsPerShareBasicAndDiluted"]}
KEEP = re.compile(r"Revenue|ProfitLoss|NetIncomeLoss|EarningsLoss|EarningsPerShare|InterestIncomeExpenseNet|^InterestExpense$|RentalIncomeFromInvestmentProperty$")


# ---------- reading ----------
def at_sec(number):
    return number.isdigit() and len(number) < 11  # a Spanish identifier can be all digits too, but has 20 of them


def get(url, ua, pause=2):
    for i in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=120) as r:
                b = r.read()
            return json.loads(gzip.decompress(b) if b[:2] == b"\x1f\x8b" else b)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(pause * 10 * (i + 1))
        except (OSError, ValueError):
            time.sleep(pause * (i + 1))
    return None


def cached(name, make, days=None):
    """What is in the cache under this name, or what make() gives, which is then kept."""
    p = os.path.join(CACHE, name)
    if os.path.exists(p) and (OFFLINE or days is None or time.time() - os.path.getmtime(p) < days * 86400):
        return json.load(open(p, encoding="utf8"))
    v = None if OFFLINE else make()
    if v is None:
        return json.load(open(p, encoding="utf8")) if os.path.exists(p) else None
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(v, open(p + ".new", "w", encoding="utf8"))
    os.replace(p + ".new", p)
    return v


_sec, _last = threading.Lock(), [0.0]


def sec(url):
    with _sec:  # the SEC allows 10 requests a second
        time.sleep(max(0, _last[0] + .13 - time.time()))
        _last[0] = time.time()
    return get(url, SEC_UA)


def from_sec(cik):
    """(figures, filings) of a company at the SEC. Figures: {name: {unit: [[year end, value, filed], ...]}}, for each set of names."""
    def facts():
        j, out = sec(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"), {}
        for names in REVENUE:
            for tag, v in ((j or {}).get("facts", {}).get(names) or {}).items():
                for unit, rows in v["units"].items():
                    r = [(x["end"], x["val"], x["filed"]) for x in rows if KEEP.search(tag) and "start" in x and x["end"] > "2018-06"
                         and 340 <= (D(x["end"]) - D(x["start"])).days <= 385 and x["form"][:4] in ("20-F", "40-F", "10-K", "6-K")]
                    if r:
                        out.setdefault(names, {}).setdefault(tag, {})[unit] = r
        return out or None

    def filings():
        j = sec(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
        r = j and j["filings"]["recent"]
        return j and [[r[k][i] for k in ("form", "filingDate", "reportDate", "accessionNumber", "primaryDocument")]
                      for i in range(len(r["form"])) if r["form"][i] in ("20-F", "40-F", "20-F/A", "40-F/A", "10-K", "10-Q")]
    f = cached(f"sec/{cik}.json", facts, 3) or {}
    s = cached(f"sec/{cik}-filings.json", filings, 3) or []
    out = {}  # the first yearly report for each year, not a later correction
    for form, filed, end, acc, doc in sorted(s, key=lambda x: (x[0].endswith("/A"), x[1])):
        if form[:4] in ("20-F", "40-F") and end:
            out.setdefault(end, [end, filed, 0, f"{cik}/{acc.replace('-', '')}/{doc}"])
    return f, sorted(out.values())


def index():
    """All reports in the index, by company: {LEI: [attributes, ...]}"""
    out = {}
    for y in range(2021, dt.date.today().year + 1):
        j = cached(f"esef/filings-{y}.json", lambda: get(f"{ESEF}/indexes/filings-{y}.json", ESEF_UA, 10), 7 if y >= dt.date.today().year - 2 else None)
        ids = {x["id"]: x["attributes"]["identifier"] for x in j["included"] if x["type"] == "entity"}
        for f in j["data"]:
            out.setdefault(ids[f["relationships"]["entity"]["data"]["id"]], []).append(f["attributes"])
    return out


def facts_at(lei, e, a):
    def facts():
        time.sleep(.5)
        j = get(ESEF + urllib.parse.quote(a["json_url"]), ESEF_UA, 10)
        return j and {"f": main_figures(j)}
    return (cached(f"esef/facts/{lei}_{e}.json", facts) or {}).get("f") or {}


def yearly(lei, filings):
    """Companies in Denmark file their quarterly reports as well. This leaves only the ones for a whole year."""
    ends = sorted({a["period_end"] for a in filings if a["period_end"] <= TODAY})
    if not any((D(b) - D(a)).days < 200 for a, b in zip(ends, ends[1:])):
        return filings
    new = max((a for a in filings if a["json_url"] and a["period_end"] <= TODAY), key=lambda a: a["period_end"], default=None)
    spans = [(D(end) - D(start), start) for units in (facts_at(lei, new["period_end"], new) if new else {}).values() for r in units.values()
             for start, end, _ in r if (D(end) - D(start)).days <= 385]
    if not spans:
        return filings
    month = (D(max(spans)[1]) - dt.timedelta(days=1)).month  # the longest period in it starts where the last year ended
    return [a for a in filings if int(a["period_end"][5:7]) == month]


def choose(filings):
    """One filing for each year, and the three to read: each has two years of figures."""
    by = {}
    for a in filings:
        e = a["period_end"]
        if e > TODAY:  # some are filed under the coming year by mistake
            e = f"{int(e[:4]) - 1}{e[4:]}"
        rank = (bool(a["json_url"]), -(a["error_count"] or 0), a["date_added"] or "")
        if e not in by or rank > by[e][0]:
            by[e] = (rank, a)
    read, want = [], None
    for e in sorted(by, reverse=True):
        m = int(e[:4]) * 12 + int(e[5:7])
        if by[e][1]["json_url"] and (want is None or m <= want + 1) and len(read) < 3:
            read.append((e, by[e][1]))
            want = m - 24
    return by, read


def from_esef(lei, filings):
    by, read = choose(yearly(lei, filings))
    out, rows = {}, []
    for e, a in reversed(read):
        f = facts_at(lei, e, a)
        days = {(D(end) - D(start)).days for units in f.values() for r in units.values() for start, end, _ in r}
        for tag, units in f.items():
            for unit, r in units.items():
                for start, end, v in r:
                    n = (D(end) - D(start)).days  # an end there is the day after
                    if 340 <= n <= 385 or days == {1}:  # a few give the last day of the year instead of the whole year
                        out.setdefault(tag, {}).setdefault(unit, []).append([(D(end) - dt.timedelta(days=1)).isoformat(), v, e])
    for e, (_, a) in by.items():
        day, sure = (a["published"] or "")[:10], 0
        if not day:  # some countries give no day: then it's the one the report came into the index, if that was soon enough
            day, sure = (a["date_added"] or "")[:10], 1
            if not day or not 20 <= (D(day) - D(e)).days <= 150:
                day = ""
        rows.append([e, day, sure, (a["viewer_url"] or a["report_url"] or "").strip("/").removesuffix("/reports/ixbrlviewer.html")])
    return {"ifrs-full": out}, sorted(rows)


def main_figures(j):
    """The figures of a whole company (no segments) from a report's xBRL-JSON file."""
    out = {}
    for f in j["facts"].values():
        d = f["dimensions"]
        if set(d) - {"concept", "entity", "period", "unit", "language"} or "unit" not in d or "/" not in d["period"] or f["value"] is None:
            continue
        if d["concept"].startswith("ifrs-full:") and KEEP.search(d["concept"]) and re.fullmatch(r"-?[\d.]+([eE][-+]?\d+)?", str(f["value"])):  # some hold an error message
            unit = d["unit"].replace("iso4217:", "").replace("xbrli:", "")
            out.setdefault(d["concept"][10:], {}).setdefault(unit, []).append([*(p[:10] for p in d["period"].split("/")), float(f["value"])])
    return out


# ---------- the figures of a company ----------
def rows(f, tag, unit):
    """{year end: value}, from the newest report that has it."""
    return {r[0]: r[1] for r in sorted(f.get(tag, {}).get(unit, []), key=lambda r: r[2])}


def at(o, end):
    """The value for a year; the same year's end can be a few days off in another report."""
    return o[end] if end in o else next((v for e, v in o.items() if abs((D(e) - D(end)).days) <= 10), None)


def currency(f, tags):
    """The currency of its own accounts: some give dollars next to it for a year or two."""
    n = {}
    for t in tags:
        for unit, r in f.get(t, {}).items():
            if len(unit) == 3:
                last, years = max(x[0] for x in r), len({x[0] for x in r})
                n[unit] = max(n.get(unit, ("", 0)), (last, years))
    if not n:
        return None
    last = max(v[0] for v in n.values())
    n = {c: v for c, v in n.items() if (D(last) - D(v[0])).days < 200}
    most = max(v[1] for v in n.values())
    return max(n, key=lambda c: (n[c][1] >= min(3, most), c != "USD", n[c][1]))


def figures(facts):
    best = None
    for names, f in facts.items():
        cur = currency(f, PROFIT[names] + REVENUE[names])
        if not cur:
            continue
        ends = sorted({e for t in PROFIT[names] + REVENUE[names] for e in rows(f, t, cur)})
        ends = [e for e in ends if not any(0 < (D(x) - D(e)).days <= 10 for x in ends)]
        if not best or ends[-1] > best[3][-1]:
            best = names, f, cur, ends
    if not best:
        return None
    names, f, cur, ends = best
    last = ends[-1]
    ends = [e for e in ends[-YEARS - 1:] if (D(last) - D(e)).days % 365.25 < 12 or (D(last) - D(e)).days % 365.25 > 353]
    if cur in ("ARS", "TRY"):  # every report restates older years for inflation, so only the years in the newest one compare
        new = max(r[2] for t in PROFIT[names] for r in f.get(t, {}).get(cur, []))
        ends = [e for e in ends if any(r[0] == e and r[2] == new for t in PROFIT[names] for r in f.get(t, {}).get(cur, []))]

    def series(tags, main=None):
        """One figure over the years. Another name fills a gap only where both say the same in the years that have both."""
        S = [rows(f, t, cur) for t in tags]
        have = [(at(o, last), o) for o in S if at(o, last) is not None]
        if not have:
            return [None] * len(ends)
        o = main(have) if main else have[0][1]
        out = [at(o, e) for e in ends]
        for p in S:
            both = [(a, at(p, e)) for a, e in zip(out, ends) if a and at(p, e)]
            if p is not o and both and all(abs(b / a - 1) < .02 for a, b in both):
                out = [at(p, e) if a is None else a for a, e in zip(out, ends)]
        for p in S:  # or where the name changed from one report to the next and the figure stayed about as large
            i = next((i for i, v in enumerate(out) if v), 0)
            if i and p is not o and not any(at(p, e) for e in ends[i:]) and (v := at(p, ends[i - 1])) and .4 < v / out[i] < 2.5:
                out = [at(p, e) if n < i else a for n, (a, e) in enumerate(zip(out, ends))]
        return out
    largest = lambda have: max(have, key=lambda x: x[0])[1]
    # What stands for its revenue (see KINDS in index.html): 0 revenue, 1 net interest income, 2 insurance revenue, 3 sales, 4 rental income
    ni, rev, kind = series(PROFIT[names]), series(REVENUE[names], largest), 0
    earned, paid, net, cover = (series([t]) for t in ("RevenueFromInterest", "InterestExpense", INTEREST[names], "InsuranceRevenue"))
    if net[-1] is None and earned[-1] and paid[-1]:
        net = [a - abs(b) if a and b else None for a, b in zip(earned, paid)]
    sold, what = next(((x, k) for k, t in ((3, SALES), (4, RENT)) if (x := series(t, largest))[-1]), (rev, 0))
    if cover[-1] and cover[-1] > max(rev[-1] or 0, net[-1] or 0, (earned[-1] or 0) / 2, 2 * abs(ni[-1] or 0)):  # a bank can sell a little insurance too
        rev, kind = cover, 2
    elif not rev[-1] and sold[-1] and sold[-1] > (net[-1] or 0):
        rev, kind = sold, what
    elif net[-1] and net[-1] > 0 and (not rev[-1] or rev[-1] < net[-1] or any(v is not None and v <= 0 for v in rev)):
        rev, kind = net, 1  # a bank without a figure for its total revenue
    rev = [v if v and v > 0 else None for v in rev]
    eps = per_share(f, EPS[names], cur, ends, ni)
    for i, e in enumerate(ends):  # a loss with a profit per share: one of the two has the wrong sign in the filing
        if ni[i] and eps[i] and ni[i] < 0 < eps[i]:
            other = next((v for t in PROFIT[names] if (v := at(rows(f, t, cur), e)) and v > 0 and .7 < v / -ni[i] < 1.4), None)
            ni[i], eps[i] = (other, eps[i]) if other else (ni[i], None)
    return {"cur": cur, "kind": kind, "years": [list(x) for x in zip(ends, rev, ni, eps)]}


def per_share(f, tags, cur, ends, ni):
    unit = cur + "/shares"
    tag = max(tags, key=lambda t: (at(rows(f, t, unit), ends[-1]) is not None, sum(at(rows(f, t, unit), e) is not None for e in ends) >= len(ends) - 1, -tags.index(t)))
    out = [at(rows(f, tag, unit), e) for e in ends]
    if out[-1] is None:
        return [None] * len(ends)
    # A share split, or a report that counts in pennies: seen in the number of shares that the profit and EPS add up to.
    by = {}
    for e, v, filed in sorted(f[tag].get(unit, []), key=lambda r: r[2]):
        by.setdefault(e, []).append(v)
    steps = {b / a for r in by.values() for a, b in zip(r, r[1:]) if a and b and b / a > 0 and not .67 < b / a < 1.5}
    shares = lambda i: ni[i] / out[i] if ni[i] and out[i] and ni[i] / out[i] > 0 else None
    ref = shares(len(ends) - 1)
    for i in range(len(ends) - 2, -1, -1):
        n = shares(i)
        if not n:
            continue
        if ref:
            x = math.log(n / ref)
            for s in sorted(steps | {.01, 100, .001, 1000}, key=lambda s: abs(x - math.log(s))):
                if abs(x - math.log(s)) < .3 < abs(x):
                    out[i] *= s
                break
        ref = shares(i) or ref
    for i in range(len(ends) - 1, 0, -1):  # before a jump that nothing explains, the old figures don't compare
        if shares(i) and shares(i - 1) and not 1 / 30 < shares(i) / shares(i - 1) < 30:
            return [None] * i + out[i:]
    return out


# ---------- the file ----------
def short(v, n=5):
    if v is None:
        return None
    v = float(f"{v:.{n}g}")
    return int(v) if v == int(v) else v


def coming(filed, end):
    """When the next report is expected: a year after the last one, on the same weekday. (year end, day)"""
    day, e = D(filed) + dt.timedelta(days=364), D(end)
    while True:
        y = e.year + 1
        e = e.replace(year=y, day=28 if (e.month, e.day) == (2, 29) else e.day)
        if day.isoformat() >= TODAY or (D(TODAY) - day).days < 45:
            break
        day += dt.timedelta(days=364)
    if e.month == 2 and e.day == 28 and y % 4 == 0:
        e = e.replace(day=29)
    while day.weekday() > 4:
        day -= dt.timedelta(days=1)
    return [e.isoformat(), day.isoformat()]


def tidy(g, few):
    """Nobody checks the numbers in the European filings. This leaves out the ones that can't be right."""
    years = g["years"]
    edges = [i for i in range(len(years) - 1, 0, -1) if (len(years) - i) % 2 == 0]  # where the next filing starts: each has two years
    for i in edges:
        a, b = years[i - 1][1], years[i][1]
        if a and b and 300 < a / b < 3000:  # thousands instead of millions
            for y in years[i:]:
                y[1:3] = [v and v * 1000 for v in y[1:3]]
    n = sorted(abs(y[2] / y[3]) for y in years if y[2] and y[3])
    for y in years:  # one year in cents, or a loss written as a profit: the number of shares shows it
        if y[2] and y[3] and y[2] > 0 > y[3] and abs(abs(y[2] / y[3]) * 100 / n[len(n) // 2] - 1) < .1:
            y[2], y[3] = -y[2], y[3] / 100
    for y in years:
        _, rev, ni, eps = y
        if g["kind"] == 0 and rev and ni and 0 < rev < ni * .02:  # sales in the wrong unit
            y[1] = None
        if ni and eps and abs(ni / eps) < 2.5e6 and not few:  # so few shares: the profit per share is in the wrong unit
            y[3] = None
    split, ref = 1, None
    for y in reversed(years):  # a share split that no filing shows both ways, but the number of shares does
        n = y[2] / y[3] if y[2] and y[3] and y[2] / y[3] > 0 else None
        if n and ref:
            s = next((s for s, t in ((1 / 3, .03), (1 / 4, .03), (1 / 5, .03), (1 / 10, .03), (1 / 20, .03), (5, .06), (10, .06)) if abs(math.log(n / ref / s)) < t), 1)
            split *= s
        ref = n or ref
        y[3] = y[3] and y[3] * split
    for i in edges:  # after such a jump the older figures count something else
        a, b = years[i - 1][1], years[i][1]
        if a and b and not 1 / 8 < a / b < 8:
            for y in years[:i]:
                y[1] = None


def company(line, idx):
    key, name, site, country, number = line.split("|")
    facts, filings = from_sec(int(number)) if at_sec(number) else from_esef(number, idx.get(number, []))
    g = figures(facts)
    if not g or not filings:
        return key, None, "no figures" if not g else "no filings"
    out, used = [], set()
    if not at_sec(number):
        tidy(g, key == "LOTB.BR")  # Lotus Bakeries really has only 0.8 million shares
    ends = [y[0] for y in g["years"]]
    for e, rev, ni, eps in g["years"]:
        r = next((r for r in filings if abs((D(r[0]) - D(e)).days) <= 16), None)
        out.append([e, *(r[1:] if r else ["", 0, ""]), short(rev and rev / 1e6), short(ni and ni / 1e6), short(eps)])
    out += [[r[0], *r[1:], None, None, None] for r in filings if r[0] > ends[0] and all(abs((D(r[0]) - D(e)).days) > 300 for e in ends)]  # out, but without figures
    return key, entry([name, site, country, g["cur"], g["kind"], int(at_sec(number)), sorted(out, key=lambda r: r[0])[-YEARS:], None]), ""


def entry(v):
    """A company's entry with the day its next report is expected."""
    dated = [r for r in v[6] if r[1]]
    return [*v[:7], coming(dated[-1][1], dated[-1][0]) if dated and (D(TODAY) - D(dated[-1][1])).days < 760 else None]


def size(v):
    lead = next((r for r in reversed(v[6]) if r[4] or r[5]), None)
    return max(lead[4] or 0, 4 * abs(lead[5] or 0)) * RATES.get(v[3], 0) if lead else 0


def main():
    lines = [l.strip() for l in open(os.path.join(HERE, "reports.txt"), encoding="utf8") if "|" in l and not l.startswith("#")]
    num = lambda l: l.rsplit("|", 1)[1]
    old = json.load(open(OUT, encoding="utf8"))["co"] if ONLY_SEC else {}
    idx = {} if ONLY_SEC else index()
    if not OFFLINE:  # both sources side by side, the slow one with two files at a time
        a, b = [num(l) for l in lines if at_sec(num(l))], [num(l) for l in lines if not at_sec(num(l)) and not ONLY_SEC]
        with concurrent.futures.ThreadPoolExecutor(6) as x, concurrent.futures.ThreadPoolExecutor(2) as y:
            list(x.map(lambda n: from_sec(int(n)), a)), list(y.map(lambda n: from_esef(n, idx.get(n, [])), b))
    got, no = {}, []
    for l in lines:
        k = l.split("|", 1)[0]
        if ONLY_SEC and not at_sec(num(l)):
            v, why = (entry(old[k]), "") if k in old else (None, "not read yet")
        else:
            _, v, why = company(l, idx)
            if not v and k in old:  # the SEC didn't answer
                v = entry(old[k])
        if v:
            got[k] = v
        else:
            no.append(f"{k} ({why})")
    order = sorted(got, key=lambda k: -size(got[k]))
    json.dump({"built": TODAY, "co": {k: got[k] for k in order}}, open(OUT, "w", encoding="ascii"), separators=(",", ":"))
    print(len(order), "companies,", os.path.getsize(OUT) // 1024, "KB. Without:", ", ".join(no) or "none")


if __name__ == "__main__":
    main()
