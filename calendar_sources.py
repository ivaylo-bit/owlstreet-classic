"""Economic calendar from official sources only: central banks and national statistics agencies.

build(get, old) returns {"events": [...], "groups": {...}, "values": {...}}. Each event:
  t       release time, ISO 8601 in UTC
  cur     the currency it matters for (USD, EUR, GBP, JPY, CAD, AUD, CHF, NZD)
  title   our short name
  impact  High, Medium or Low: our own rating, set below, not copied from anyone
  src     key in SOURCES, for the credit and the link
  url     the source's page for the release or its schedule
  per     the period the numbers are for, such as "Nov 2026" (rate decisions have none)
  act     the official value once published, prev the value for the period before ("" when not known)
  approx  true when the source fixes only the day; the time is the source's usual one
There are no forecasts: official sources don't publish consensus forecasts.

Central bank meeting dates and the BLS release dates are typed in below from each source's own schedule
page, because those pages turn scripts away. Add the next year's dates when the source publishes them
(usually in the summer or autumn). The other calendars are read automatically.
"""
import csv, html, io, json, re, sys, datetime as dt
from zoneinfo import ZoneInfo

UTC = dt.timezone.utc
NY, LON, FRA, TOK, TOR, SYD, ZRH, WLG, LUX = (ZoneInfo(z) for z in (
    "America/New_York", "Europe/London", "Europe/Berlin", "Asia/Tokyo", "America/Toronto",
    "Australia/Sydney", "Europe/Zurich", "Pacific/Auckland", "Europe/Luxembourg"))

# Shown on the site. short labels each event, credit is the wording each source's terms ask for, lic links to those terms.
SOURCES = {
    "fed": {"short": "Fed", "name": "Federal Reserve Board", "url": "https://www.federalreserve.gov/",
            "credit": "Source: Board of Governors of the Federal Reserve System. Public domain.",
            "lic": "https://www.federalreserve.gov/disclaimer.htm"},
    "bls": {"short": "BLS", "name": "U.S. Bureau of Labor Statistics", "url": "https://www.bls.gov/",
            "credit": "Source: U.S. Bureau of Labor Statistics. Public domain.",
            "lic": "https://www.bls.gov/opub/copyright-information.htm"},
    "bea": {"short": "BEA", "name": "U.S. Bureau of Economic Analysis", "url": "https://www.bea.gov/",
            "credit": "Source: U.S. Bureau of Economic Analysis. Public domain.",
            "lic": "https://www.bea.gov/help/guidelines-for-citing-bea"},
    "census": {"short": "Census", "name": "U.S. Census Bureau", "url": "https://www.census.gov/economic-indicators/",
               "credit": "Source: U.S. Census Bureau. Public domain.",
               "lic": "https://www.census.gov/about/policies/citation.html"},
    "ecb": {"short": "ECB", "name": "European Central Bank", "url": "https://www.ecb.europa.eu/",
            "credit": "Source: European Central Bank. Reuse allowed with the source acknowledged.",
            "lic": "https://www.ecb.europa.eu/services/disclaimer/html/index.en.html"},
    "eurostat": {"short": "Eurostat", "name": "Eurostat", "url": "https://ec.europa.eu/eurostat/web/main/news/release-calendar",
                 "credit": "Source: Eurostat. © European Union, reuse authorised with the source acknowledged.",
                 "lic": "https://ec.europa.eu/eurostat/help/copyright-notice"},
    "boe": {"short": "BoE", "name": "Bank of England", "url": "https://www.bankofengland.co.uk/",
            "credit": "Source: Bank of England. Database data under the Open Government Licence v3.0.",
            "lic": "https://www.bankofengland.co.uk/legal"},
    "ons": {"short": "ONS", "name": "Office for National Statistics", "url": "https://www.ons.gov.uk/releasecalendar",
            "credit": "Source: Office for National Statistics, licensed under the Open Government Licence v3.0.",
            "lic": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"},
    "boj": {"short": "BoJ", "name": "Bank of Japan", "url": "https://www.boj.or.jp/en/",
            "credit": "Source: Bank of Japan.", "lic": "https://www.boj.or.jp/en/copyright.htm"},
    "boc": {"short": "BoC", "name": "Bank of Canada", "url": "https://www.bankofcanada.ca/",
            "credit": "Source: Bank of Canada. Free to use; available without charge on bankofcanada.ca.",
            "lic": "https://www.bankofcanada.ca/terms/"},
    "statcan": {"short": "StatCan", "name": "Statistics Canada", "url": "https://www150.statcan.gc.ca/n1/dai-quo/cal2-eng.htm",
                "credit": "Adapted from Statistics Canada. This does not constitute an endorsement by Statistics Canada of this product.",
                "lic": "https://www.statcan.gc.ca/en/reference/licence"},
    "rba": {"short": "RBA", "name": "Reserve Bank of Australia", "url": "https://www.rba.gov.au/",
            "credit": "Source: Reserve Bank of Australia, CC BY 4.0.", "lic": "https://www.rba.gov.au/copyright/"},
    "abs": {"short": "ABS", "name": "Australian Bureau of Statistics", "url": "https://www.abs.gov.au/release-calendar/future-releases",
            "credit": "Source: Australian Bureau of Statistics, CC BY 4.0.", "lic": "https://www.abs.gov.au/website-privacy-copyright-and-disclaimer"},
    "snb": {"short": "SNB", "name": "Swiss National Bank", "url": "https://www.snb.ch/en/",
            "credit": "Source: Swiss National Bank (SNB).", "lic": "https://www.snb.ch/en/srv/disclaimer_copyright"},
    "rbnz": {"short": "RBNZ", "name": "Reserve Bank of New Zealand", "url": "https://www.rbnz.govt.nz/",
             "credit": "Source: Reserve Bank of New Zealand, CC BY 4.0.", "lic": "https://www.rbnz.govt.nz/about-us/website-terms-of-use"},
}

# Rate decisions: (source, currency, title, time zone, local time, approximate?, schedule page, value key, dates).
# Dates are the announcement days, typed in from each bank's schedule on 18 Dec 2026. The first date of
# each list is the meeting before the calendar's window, kept so its rate can show as "previous".
BANKS = [
    ("fed", "USD", "Fed interest rate decision", NY, "14:00", False,
     "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", "fed",
     "2026-10-28 2026-12-09 2027-01-27 2027-03-17 2027-04-28 2027-06-09 2027-07-28 2027-09-15 2027-10-27 2027-11-17"),
    ("ecb", "EUR", "ECB interest rate decision", FRA, "14:15", False,
     "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html", "ecb",
     "2026-12-17 2027-02-04 2027-03-18 2027-04-29 2027-06-10 2027-07-22 2027-09-09 2027-10-28 2027-12-16"),
    ("boe", "GBP", "BoE Bank Rate decision", LON, "12:00", False,
     "https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates", "boe",
     "2026-11-05 2026-12-17 2027-02-04 2027-03-18 2027-04-29 2027-06-17 2027-07-29 2027-09-16 2027-11-04 2027-12-16"),
    ("boj", "JPY", "BoJ policy rate decision", TOK, "12:00", True,
     "https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm", "",
     "2026-12-18 2027-01-22 2027-03-18 2027-04-28 2027-06-11 2027-07-22 2027-09-22 2027-10-29 2027-12-17"),
    ("boc", "CAD", "BoC rate decision", TOR, "09:45", False,
     "https://www.bankofcanada.ca/2026/07/bank-canada-publishes-2027-schedule-policy-interest-rate-announcements-other-major-publications/", "boc",
     "2026-10-28 2026-12-09 2027-01-27 2027-03-03 2027-04-28 2027-06-02 2027-07-21 2027-09-08 2027-10-27 2027-12-08"),
    ("rba", "AUD", "RBA cash rate decision", SYD, "14:30", False,
     "https://www.rba.gov.au/schedules-events/board-meeting-schedules.html", "",
     "2026-11-03 2026-12-08 2027-02-09 2027-03-23 2027-05-04 2027-06-22 2027-08-10 2027-09-28 2027-11-02 2027-12-14"),
    ("snb", "CHF", "SNB policy rate decision", ZRH, "09:30", False,
     "https://www.snb.ch/en/services-events/digital-services/event-schedule", "snb",
     "2026-09-24 2026-12-10 2027-03-18 2027-06-24 2027-09-23 2027-12-16"),
    ("rbnz", "NZD", "RBNZ OCR decision", WLG, "14:00", False,
     "https://www.rbnz.govt.nz/news-and-events/how-we-release-information/ocr-decision-dates-and-financial-stability-report-dates-to-feb-2028", "",
     "2026-10-28 2026-12-09 2027-02-10 2027-03-17 2027-05-05 2027-06-16 2027-08-04 2027-09-15 2027-10-27 2027-12-08"),
]
# Press conferences after the decision: (bank, local time).
PRESS = {"fed": "14:30", "ecb": "14:45"}

# BLS release dates, typed in from https://www.bls.gov/schedule/news_release/ on 18 Dec 2026:
# reference month and release day. Times are Washington time.
BLS = {
    "cpi": ("08:30", "https://www.bls.gov/news.release/cpi.toc.htm",
            "2026-10 2026-11-10, 2026-11 2026-12-10, 2026-12 2027-01-13, 2027-01 2027-02-11, 2027-02 2027-03-10, "
            "2027-03 2027-04-13, 2027-04 2027-05-12, 2027-05 2027-06-10, 2027-06 2027-07-14, 2027-07 2027-08-11, "
            "2027-08 2027-09-14, 2027-09 2027-10-14, 2027-10 2027-11-10, 2027-11 2027-12-10"),
    "empsit": ("08:30", "https://www.bls.gov/news.release/empsit.toc.htm",
               "2026-10 2026-11-06, 2026-11 2026-12-04, 2026-12 2027-01-08, 2027-01 2027-02-05, 2027-02 2027-03-05, "
               "2027-03 2027-04-02, 2027-04 2027-05-07, 2027-05 2027-06-04, 2027-06 2027-07-02, 2027-07 2027-08-06, "
               "2027-08 2027-09-03, 2027-09 2027-10-08, 2027-10 2027-11-05, 2027-11 2027-12-03"),
    "ppi": ("08:30", "https://www.bls.gov/news.release/ppi.toc.htm",
            "2026-10 2026-11-13, 2026-11 2026-12-15, 2026-12 2027-01-14, 2027-01 2027-02-12, 2027-02 2027-03-12, "
            "2027-03 2027-04-14, 2027-04 2027-05-13, 2027-05 2027-06-11, 2027-06 2027-07-15, 2027-07 2027-08-10, "
            "2027-08 2027-09-10, 2027-09 2027-10-15, 2027-10 2027-11-12, 2027-11 2027-12-15"),
    "jolts": ("10:00", "https://www.bls.gov/news.release/jolts.toc.htm",
              "2026-10 2026-12-01, 2026-11 2027-01-05, 2026-12 2027-02-02, 2027-01 2027-03-09, 2027-02 2027-03-30, "
              "2027-03 2027-05-04, 2027-04 2027-06-02, 2027-05 2027-06-29, 2027-06 2027-08-03, 2027-07 2027-08-31, "
              "2027-08 2027-10-05, 2027-09 2027-11-02, 2027-10 2027-12-01"),
}
# Each BLS release becomes one or two events: (title, impact, value key).
BLS_EVENTS = {"cpi": [("CPI y/y", "High", "us_cpi"), ("Core CPI y/y", "High", "us_core")],
              "empsit": [("Nonfarm payrolls", "High", "us_nfp"), ("Unemployment rate", "High", "us_unemp")],
              "ppi": [("PPI m/m", "Medium", "us_ppi")], "jolts": [("JOLTS job openings", "Medium", "us_jolts")]}

# Releases read from the automatic calendars: (pattern on the source's title, our title, impact, value key).
BEA_PICK = [(r"^(Gross Domestic Product|GDP).*Advance", "GDP, advance estimate", "High", ""),
            (r"^(Gross Domestic Product|GDP).*Second", "GDP, second estimate", "Medium", ""),
            (r"^(Gross Domestic Product|GDP).*Third", "GDP, third estimate", "Medium", ""),
            (r"^Personal Income and Outlays", "PCE price index and spending", "High", ""),
            (r"^U\.S\. International Trade in Goods and Services, (January|February|March|April|May|June|July|August|"
             r"September|October|November|December) \d{4}$", "Trade balance", "Low", "")]
CENSUS_PICK = [(r"^Advance Monthly Sales for Retail", "Retail sales", "Medium", ""),
               (r"^Advance Report on Durable Goods", "Durable goods orders", "Medium", ""),
               (r"^New Residential Construction", "Housing starts and permits", "Low", ""),
               (r"^New Residential Sales", "New home sales", "Low", "")]
ONS_PICK = [(r"^Consumer price inflation, UK: ", "CPI y/y", "High", "uk_cpi"),
            (r"^Labour market statistics time series: ", "Unemployment rate (3 months)", "High", "uk_unemp"),
            (r"^GDP monthly estimate, UK: ", "GDP, monthly estimate", "Medium", ""),
            (r"^GDP first quarterly estimate, UK: ", "GDP, first quarterly estimate", "Medium", ""),
            (r"^Retail sales, Great Britain: ", "Retail sales", "Medium", "")]
STATCAN_PICK = [(r"^Consumer Price Index$", "CPI y/y", "High", "ca_cpi"),
                (r"^Labour Force Survey$", "Unemployment rate", "High", "ca_unemp"),
                (r"^Gross domestic product by industry$", "GDP, monthly", "Medium", ""),
                (r"^Gross domestic product, income and expenditure$", "GDP, quarterly", "Medium", ""),
                (r"^Retail trade$", "Retail trade", "Medium", ""),
                (r"^Canadian international merchandise trade$", "Trade balance", "Low", "")]
EUROSTAT_PICK = [(r"^Flash estimate inflation euro area", "Inflation, flash estimate", "High", ""),
                 (r"^Inflation \(HICP\)", "Inflation, final", "Medium", ""),
                 (r"^Unemployment$", "Unemployment rate", "Medium", ""),
                 (r"^Preliminary flash estimate GDP", "GDP, preliminary flash", "Medium", ""),
                 (r"^Flash estimate GDP and employment", "GDP, flash estimate", "Low", ""),
                 (r"^Retail trade$", "Retail trade", "Low", ""),
                 (r"^Industrial production$", "Industrial production", "Low", "")]
ABS_PICK = [(r"^Consumer Price Index, Australia", "CPI", "High", ""),
            (r"^Labour Force, Australia$", "Labour force", "High", ""),
            (r"^Australian National Accounts: National Income, Expenditure and Product", "GDP", "High", ""),
            (r"^Wage Price Index", "Wage price index", "Medium", ""),
            (r"^Monthly Household Spending Indicator", "Household spending", "Medium", ""),
            (r"^International Trade in Goods$", "Trade balance", "Low", "")]

MONTHS = "January February March April May June July August September October November December".split()


def pick(rules, title):
    for pat, name, impact, key in rules:
        if re.search(pat, title):
            return name, impact, key
    return None


def at(day, hhmm, tz):
    """A local day and clock time as an aware datetime."""
    return dt.datetime.fromisoformat(f"{day}T{hhmm}").replace(tzinfo=tz)


def month_key(text):
    """'November 2026' anywhere in text -> '2026-11'."""
    m = re.search(r"(" + "|".join(MONTHS) + r") (\d{4})", text)
    return m and f"{m.group(2)}-{MONTHS.index(m.group(1)) + 1:02d}"


def shift(key, n):
    y, m = map(int, key.split("-"))
    m += n
    return f"{y + (m - 1) // 12}-{(m - 1) % 12 + 1:02d}"


def label(key):
    """'2026-11' -> 'Nov 2026'."""
    y, m = key.split("-")
    return MONTHS[int(m) - 1][:3] + " " + y


def ev(t, cur, title, impact, src, url, key="", pk="", per="", approx=False):
    e = {"t": t.astimezone(UTC).isoformat(), "cur": cur, "title": title, "impact": impact, "src": src, "url": url,
         "per": per or (label(pk) if re.fullmatch(r"\d{4}-\d\d", pk or "") else ""), "act": "", "prev": "",
         "k": key, "pk": pk}
    if approx:
        e["approx"] = True
    return e


def ics(text):
    """Events of an iCalendar file as dicts of their fields."""
    text = text.replace("\r\n", "\n").replace("\n ", "").replace("\n\t", "")
    out = []
    for block in text.split("BEGIN:VEVENT")[1:]:
        f = {}
        for line in block.split("\n"):
            if ":" in line:
                k, v = line.split(":", 1)
                f[k.split(";")[0]] = v.replace("\\,", ",").replace("\\;", ";").strip()
        out.append(f)
    return out


# ---- the calendars ------------------------------------------------------------------------------------

def banks(get):
    out = []
    for src, cur, title, tz, hhmm, approx, url, key, dates in BANKS:
        for d in dates.split():
            out.append(ev(at(d, hhmm, tz), cur, title, "High", src, url, key, d, approx=approx))
            if src in PRESS:
                out.append(ev(at(d, PRESS[src], tz), cur, ("Fed" if src == "fed" else "ECB") + " press conference",
                              "Medium", src, url))
    return out


def bls(get):
    out = []
    for rel, (hhmm, url, rows) in BLS.items():
        for row in rows.split(", "):
            pk, d = row.split()
            for title, impact, key in BLS_EVENTS[rel]:
                out.append(ev(at(d, hhmm, NY), "USD", title, impact, "bls", url, key, pk))
    return out


def bea(get):
    out = []
    for f in ics(get("https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics", tries=2).decode("utf-8")):
        p = pick(BEA_PICK, f.get("SUMMARY", ""))
        if p:
            t = dt.datetime.strptime(f["DTSTART"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            q = re.search(r"(\d)(?:st|nd|rd|th) Quarter(?: and Year)? (\d{4})", f["SUMMARY"])
            out.append(ev(t, "USD", p[0], p[1], "bea", "https://www.bea.gov/news/schedule", p[2],
                          pk=month_key(f["SUMMARY"]) or "", per=q and f"Q{q.group(1)} {q.group(2)}"))
    return out


def census(get):
    page = get("https://www.census.gov/economic-indicators/calendar-listview.html", tries=2).decode("utf-8", "replace")
    out = []
    for row in re.findall(r"<tr.*?</tr>", page, re.S):
        cells = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        if len(cells) < 6:
            continue
        p = pick(CENSUS_PICK, cells[0])
        stamp = re.fullmatch(r"A(\d{12})", cells[4])
        if p and stamp:
            link = re.search(r'href="([^"]+)"', row)
            url = link and ("https://www.census.gov" + link.group(1) if link.group(1).startswith("/") else link.group(1))
            out.append(ev(dt.datetime.strptime(stamp.group(1), "%Y%m%d%H%M").replace(tzinfo=NY), "USD", p[0], p[1],
                          "census", url or SOURCES["census"]["url"], pk=month_key(cells[3]) or ""))
    return out


def eurostat(get):
    """Euro indicators. The feed gives days only; Eurostat publishes euro indicators at 11:00 Luxembourg time."""
    raw = get("https://ec.europa.eu/eurostat/o/calendars/eventsIcal?theme=0&category=2", tries=2).decode("utf-8", "replace")
    out = []
    for f in ics(raw):
        p = pick(EUROSTAT_PICK, f.get("SUMMARY", ""))
        if p and re.fullmatch(r"\d{8}", f.get("DTSTART", "")):
            d = dt.datetime.strptime(f["DTSTART"], "%Y%m%d").date().isoformat()
            out.append(ev(at(d, "11:00", LUX), "EUR", p[0], p[1], "eurostat",
                          "https://ec.europa.eu/eurostat/web/main/news/euro-indicators", approx=True))
    return out


def ons(get):
    out = []
    for kind in ("type-upcoming", "type-published"):
        url = f"https://api.beta.ons.gov.uk/v1/search/releases?limit=1000&release-type={kind}"
        if kind == "type-published":
            url = f"https://api.beta.ons.gov.uk/v1/search/releases?limit=300&release-type={kind}&sort=release_date_desc"
        for r in json.loads(get(url, tries=2))["releases"]:
            d = r["description"]
            if d.get("cancelled") or "time series" in d["title"].replace("statistics time series", ""):
                continue
            p = pick(ONS_PICK, d["title"])
            if not p:
                continue
            t = dt.datetime.fromisoformat(d["release_date"].replace("Z", "+00:00"))
            pk = month_key(d["title"].split(": ", 1)[-1]) or ""
            per = d["title"].split(": ", 1)[-1]
            if p[2] == "uk_unemp" and pk:  # the release of month M has the three months to M-2
                pk = shift(pk, -3)
                per = f"{label(shift(pk, -1))[:3]}–{label(shift(pk, 1))}"
            elif pk:
                per = label(pk)
            out.append(ev(t, "GBP", p[0], p[1], "ons", "https://www.ons.gov.uk" + r["uri"], p[2], pk, per,
                          approx=not d.get("finalised", True)))
    return out


def statcan(get):
    """Statistics Canada publishes The Daily at 8:30 Ottawa time; the feed gives the day."""
    out = []
    for r in json.loads(get("https://www150.statcan.gc.ca/n1/dai-quo/ssi/homepage/schedule-key_indicators-eng.json", tries=2)):
        p = pick(STATCAN_PICK, r["title"])
        if p and r["date"][:4] >= str(dt.date.today().year - 1):
            url = r.get("url") or ""
            url = ("https://www150.statcan.gc.ca/n1" + url) if url.startswith("/") else ("https:" + url if url.startswith("//") else
                                                                                         SOURCES["statcan"]["url"])
            q = re.search(r"(First|Second|Third|Fourth) quarter (\d{4})", r.get("description", ""))
            out.append(ev(at(r["date"][:10], "08:30", TOR), "CAD", p[0], p[1], "statcan", url, p[2],
                          month_key(r.get("description", "")) or "",
                          q and f"Q{'First Second Third Fourth'.split().index(q.group(1)) + 1} {q.group(2)}"))
    return out


def abs_(get):
    """The ABS calendar is a set of web pages, one a month and topic, with the release time in each entry."""
    out, seen, now = [], set(), dt.date.today()
    for i in range(13):
        ym = f"{now.year + (now.month - 1 + i) // 12}{(now.month - 1 + i) % 12 + 1:02d}"
        for topic in ("rcc_economy", "rcc_labour"):
            page = get(f"https://www.abs.gov.au/release-calendar/future-releases/{ym}/{topic}", tries=2).decode("utf-8", "replace")
            for item in page.split('<time datetime="')[1:]:
                name = re.search(r'event-name">\s*([^<]+?)\s*</h3>', item)
                p = name and pick(ABS_PICK, html.unescape(name.group(1)))
                if p and (item[:20], p[0]) not in seen:  # a release can be listed under both topics
                    seen.add((item[:20], p[0]))
                    per = re.search(r'reference-period-value">([^<]*)<', item)
                    out.append(ev(dt.datetime.fromisoformat(item[:20].replace("Z", "+00:00")), "AUD", p[0], p[1], "abs",
                                  SOURCES["abs"]["url"], per=per.group(1).strip() if per else ""))
    return out


GROUPS = [("banks", banks, 0), ("bls", bls, 0), ("bea", bea, 6), ("census", census, 6), ("eurostat", eurostat, 6),
          ("ons", ons, 3), ("statcan", statcan, 6), ("abs", abs_, 24)]


# ---- the numbers --------------------------------------------------------------------------------------

def pct(v, d=1):
    return f"{v:.{d}f}%"


def yoy(m, key):
    a, b = m.get(key), m.get(shift(key, -12))
    return pct(round((a / b - 1) * 100, 1)) if a and b else None


def mom(m, key):
    a, b = m.get(key), m.get(shift(key, -1))
    return pct(round((a / b - 1) * 100, 1)) if a and b else None


def monthly(m, fmt):
    """Values for every month of m: {month: text}."""
    return {k: v for k in m for v in [fmt(m, k)] if v}


def v_bls(get):
    ids = {"CUUR0000SA0": "cpi", "CUUR0000SA0L1E": "core", "LNS14000000": "unemp", "CES0000000001": "nfp",
           "WPSFD4": "ppi", "JTS000000000000000JOL": "jolts"}
    y = dt.date.today().year
    body = json.dumps({"seriesid": list(ids), "startyear": str(y - 2), "endyear": str(y)}).encode()
    r = json.loads(get("https://api.bls.gov/publicAPI/v1/timeseries/data/", tries=2, data=body, ctype="application/json"))
    if r.get("status") != "REQUEST_SUCCEEDED":
        raise RuntimeError(r.get("message"))
    s = {ids[x["seriesID"]]: {f'{d["year"]}-{d["period"][1:]}': float(d["value"]) for d in x["data"]
                              if re.fullmatch(r"M(0[1-9]|1[0-2])", d["period"]) and d["value"] not in ("-", "")}
         for x in r["Results"]["series"]}
    return {"us_cpi": monthly(s["cpi"], yoy), "us_core": monthly(s["core"], yoy),
            "us_unemp": {k: pct(v) for k, v in s["unemp"].items()},
            "us_nfp": {k: f"{s['nfp'][k] - s['nfp'][shift(k, -1)]:+,.0f}K" for k in s["nfp"] if shift(k, -1) in s["nfp"]},
            "us_ppi": monthly(s["ppi"], mom),
            "us_jolts": {k: f"{v / 1000:.2f}M" for k, v in s["jolts"].items()}}


def fraction(text):
    """'3-1/2' -> 3.5, '4' -> 4.0, as written in Fed statements."""
    m = re.fullmatch(r"(\d+)(?:-(\d)/(\d))?", text)
    return int(m.group(1)) + (int(m.group(2)) / int(m.group(3)) if m.group(2) else 0)


def v_fed(get, old):
    """The target range from each FOMC statement. Statements don't change, so each is read once."""
    out = dict(old.get("fed") or {})
    for d in BANKS[0][8].split():
        if d in out or not (dt.date.today() - dt.timedelta(days=60)).isoformat() <= d <= dt.date.today().isoformat():
            continue
        try:
            page = get(f"https://www.federalreserve.gov/newsevents/pressreleases/monetary{d.replace('-', '')}a.htm", tries=1).decode("utf-8", "replace")
        except Exception:
            continue  # not published yet
        m = re.search(r"target range for the federal funds rate (?:by \S+ percentage points? )?(?:at|to)\s+(\S+)\s+to\s+(\S+)\s+percent", page.replace(" ", " "))
        if m:
            out[d] = f"{fraction(m.group(1)):.2f}–{fraction(m.group(2)):.2f}%"
    return out


def decisions(dates, series, lag, changes_only=False):
    """For each decision day, [rate after it, rate before it] from a series [(day, value)].
    Daily series: the rate after is the first value from lag days on, empty until it is published.
    changes_only: the series lists only the days a new rate starts. A new rate shows up within 10 days;
    with none after a week, the rate was kept."""
    out, today = {}, dt.date.today()
    for d in dates.split():
        day0 = dt.date.fromisoformat(d)
        before = [v for day, v in series if day < d]
        if changes_only:
            new = [v for day, v in series if d < day <= (day0 + dt.timedelta(days=10)).isoformat()]
            after = new or (before[-1:] if today >= day0 + dt.timedelta(days=7) else [])
        else:
            after = [v for day, v in series if day >= (day0 + dt.timedelta(days=lag)).isoformat()]
        out[d] = [pct(after[0], 2) if after else "", pct(before[-1], 2) if before else ""]
    return out


def v_rates(get):
    bank = {b[0]: b[8] for b in BANKS}
    y = dt.date.today().year - 1
    out = {}
    try:  # ECB deposit facility rate, listed on the day a new rate starts (about a week after the decision)
        rows = csv.DictReader(io.StringIO(get(f"https://data-api.ecb.europa.eu/service/data/FM/B.U2.EUR.4F.KR.DFR.LEV?startPeriod={y}-01-01&format=csvdata", tries=2).decode()))
        out["ecb"] = decisions(bank["ecb"], [(r["TIME_PERIOD"], float(r["OBS_VALUE"])) for r in rows if r["OBS_VALUE"]], 0, True)
    except Exception as e:
        print("  ECB rate", e, file=sys.stderr)
    try:  # Bank of England database, Bank Rate (IUDBEDR), applies the same day
        text = get(f"https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp?csv.x=yes&Datefrom=01/Jan/{y}"
                   "&Dateto=now&SeriesCodes=IUDBEDR&CSVF=TN&UsingCodes=Y&VPD=Y&VFD=N", tries=2).decode()
        rows = [(dt.datetime.strptime(r["DATE"], "%d %b %Y").date().isoformat(), float(r["IUDBEDR"])) for r in csv.DictReader(io.StringIO(text))]
        out["boe"] = decisions(bank["boe"], rows, 0)
    except Exception as e:
        print("  BoE rate", e, file=sys.stderr)
    try:  # Bank of Canada Valet, target for the overnight rate (V39079)
        obs = json.loads(get(f"https://www.bankofcanada.ca/valet/observations/V39079/json?start_date={y}-01-01", tries=2))["observations"]
        out["boc"] = decisions(bank["boc"], [(o["d"], float(o["V39079"]["v"])) for o in obs if o.get("V39079", {}).get("v")], 1)
    except Exception as e:
        print("  BoC rate", e, file=sys.stderr)
    try:  # SNB data portal, SNB policy rate (cube snboffzisa, code LZ), monthly
        text = get("https://data.snb.ch/api/cube/snboffzisa/data/csv/en", tries=2).decode("utf-8-sig")
        m = {r[0]: float(r[2]) for r in csv.reader(io.StringIO(text), delimiter=";") if len(r) == 3 and r[1] == "LZ" and r[2]}
        out["snb"] = {}
        for d in bank["snb"].split():
            before = [m[k] for k in sorted(m) if k < d[:7]]
            out["snb"][d] = [pct(m[d[:7]], 2) if d[:7] in m else "", pct(before[-1], 2) if before else ""]
    except Exception as e:
        print("  SNB rate", e, file=sys.stderr)
    return out


def v_ons(get):
    out = {}
    for key, path in [("uk_cpi", "economy/inflationandpriceindices/timeseries/d7g7/mm23"),
                      ("uk_unemp", "employmentandlabourmarket/peoplenotinwork/unemployment/timeseries/mgsx/lms")]:
        months = json.loads(get(f"https://www.ons.gov.uk/{path}/data", tries=2))["months"]
        out[key] = {f'{m["year"]}-{MONTHS.index(m["month"]) + 1:02d}': pct(float(m["value"])) for m in months
                    if m["year"] >= "2024" and m["value"]}
    return out


def v_statcan(get):
    body = json.dumps([{"vectorId": 41690973, "latestN": 40}, {"vectorId": 2062815, "latestN": 24}]).encode()
    r = json.loads(get("https://www150.statcan.gc.ca/t1/wds/rest/getDataFromVectorsAndLatestNPeriods", tries=2,
                       data=body, ctype="application/json"))
    s = {x["object"]["vectorId"]: {p["refPer"][:7]: float(p["value"]) for p in x["object"]["vectorDataPoint"]} for x in r}
    return {"ca_cpi": monthly(s[41690973], yoy), "ca_unemp": {k: pct(v) for k, v in s[2062815].items()}}


VALUES = [("bls", v_bls, ["us_"]), ("rates", v_rates, ["ecb", "boe", "boc", "snb"]), ("ons", v_ons, ["uk_"]),
          ("statcan", v_statcan, ["ca_"])]


# ---- putting it together ------------------------------------------------------------------------------

def build(get, old):
    """old: what this returned last time, or None. A calendar or a set of numbers that fails this time is
    taken from old, so one source being down doesn't empty the calendar."""
    old = old or {}
    now = dt.datetime.now(UTC)
    groups, values = dict(old.get("groups") or {}), dict(old.get("values") or {})

    for name, fn, max_age_h in GROUPS:
        g = groups.get(name)
        if g and max_age_h and now - dt.datetime.fromisoformat(g["at"]) < dt.timedelta(hours=max_age_h):
            continue
        try:
            evs, seen = [], set()
            for e in fn(get):  # the same release listed twice by a source is kept once
                if (e["src"], e["title"], e["t"]) not in seen:
                    seen.add((e["src"], e["title"], e["t"]))
                    evs.append(e)
            if not evs or not all(e["t"] and e["src"] and e["title"] for e in evs):
                raise ValueError(f"{len(evs)} events, or one without a time, title or source")
            groups[name] = {"at": now.isoformat(timespec="minutes"), "events": evs}
        except Exception as e:
            print("  calendar", name, "FAILED:", e, "- keeping the last good copy", file=sys.stderr)

    events = [e for g in groups.values() for e in g["events"]]
    # Fetch a set of numbers when a release it covers has just happened, or every 6 hours anyway.
    for name, fn, prefixes in VALUES:
        last = values.get(name)
        since = dt.datetime.fromisoformat(last["at"]) if last else None
        due = not since or now - since > dt.timedelta(hours=6) or any(
            since <= dt.datetime.fromisoformat(e["t"]) <= now for e in events if e["k"] and e["k"].startswith(tuple(prefixes)))
        if due:
            try:
                values[name] = {"at": now.isoformat(timespec="minutes"), "v": fn(get)}
            except Exception as e:
                print("  numbers", name, "FAILED:", e, file=sys.stderr)
    try:
        fed = v_fed(get, (values.get("fed") or {}).get("v") or {})
        values["fed"] = {"at": now.isoformat(timespec="minutes"), "v": {"fed": fed}}
    except Exception as e:
        print("  numbers fed FAILED:", e, file=sys.stderr)
    known = {k: v for x in values.values() for k, v in x["v"].items()}

    start = now.replace(day=1) - dt.timedelta(days=1)
    start = start.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = now.replace(year=now.year + 1, month=12, day=31) if now.month > 6 else now.replace(month=12, day=31)
    out = []
    for e in sorted(events, key=lambda e: e["t"]):
        t = dt.datetime.fromisoformat(e["t"])
        e = dict(e)
        k, pk = e.pop("k"), e.pop("pk")
        if k in known and pk:
            v = known[k]
            if k == "fed":
                dates = BANKS[0][8].split()
                i = dates.index(pk) if pk in dates else -1
                e["act"], e["prev"] = v.get(pk, ""), v.get(dates[i - 1], "") if i > 0 else ""
            elif isinstance(v.get(pk), list):
                e["act"], e["prev"] = v[pk]
            else:
                e["act"], e["prev"] = v.get(pk, ""), v.get(shift(pk, -1), "")
            if t > now:
                e["act"] = ""
        if start <= t <= end:
            out.append(e)
    return {"events": out, "groups": groups, "values": values}
