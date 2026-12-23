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
  fig     what the figure measures, where the title doesn't say (see FIGURES)
  approx  true when the source fixes only the day; the time is the source's usual one
A release's figure stays as it was first shown, also when the source revises that period later: the
revised one shows as the next release's prev.
There are no forecasts: official sources don't publish consensus forecasts.

Central bank meeting dates and the BLS release dates are typed in below from each source's own schedule
page, because those pages turn scripts away. Add the next year's dates when the source publishes them
(usually in the summer or autumn). The other calendars, and all the figures, are read automatically.
"""
import csv, html, io, json, re, sys, zipfile, datetime as dt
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
            "credit": "Source: Reserve Bank of Australia, CC BY 4.0. Rate read from the BIS central bank policy rates.", "lic": "https://www.rba.gov.au/copyright/"},
    "abs": {"short": "ABS", "name": "Australian Bureau of Statistics", "url": "https://www.abs.gov.au/release-calendar/future-releases",
            "credit": "Source: Australian Bureau of Statistics, CC BY 4.0.", "lic": "https://www.abs.gov.au/website-privacy-copyright-and-disclaimer"},
    "snb": {"short": "SNB", "name": "Swiss National Bank", "url": "https://www.snb.ch/en/",
            "credit": "Source: Swiss National Bank (SNB).", "lic": "https://www.snb.ch/en/srv/disclaimer_copyright"},
    "rbnz": {"short": "RBNZ", "name": "Reserve Bank of New Zealand", "url": "https://www.rbnz.govt.nz/",
             "credit": "Source: Reserve Bank of New Zealand, CC BY 4.0. Rate read from the BIS central bank policy rates.",
             "lic": "https://www.rbnz.govt.nz/about-us/website-terms-of-use"},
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
     "https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm", "boj",
     "2026-10-30 2026-12-18 2027-01-22 2027-03-18 2027-04-28 2027-06-11 2027-07-22 2027-09-22 2027-10-29 2027-12-17"),
    ("boc", "CAD", "BoC rate decision", TOR, "09:45", False,
     "https://www.bankofcanada.ca/2026/07/bank-canada-publishes-2027-schedule-policy-interest-rate-announcements-other-major-publications/", "boc",
     "2026-10-28 2026-12-09 2027-01-27 2027-03-03 2027-04-28 2027-06-02 2027-07-21 2027-09-08 2027-10-27 2027-12-08"),
    ("rba", "AUD", "RBA cash rate decision", SYD, "14:30", False,
     "https://www.rba.gov.au/schedules-events/board-meeting-schedules.html", "rba",
     "2026-11-03 2026-12-08 2027-02-09 2027-03-23 2027-05-04 2027-06-22 2027-08-10 2027-09-28 2027-11-02 2027-12-14"),
    ("snb", "CHF", "SNB policy rate decision", ZRH, "09:30", False,
     "https://www.snb.ch/en/services-events/digital-services/event-schedule", "snb",
     "2026-09-24 2026-12-10 2027-03-18 2027-06-24 2027-09-23 2027-12-16"),
    ("rbnz", "NZD", "RBNZ OCR decision", WLG, "14:00", False,
     "https://www.rbnz.govt.nz/news-and-events/how-we-release-information/ocr-decision-dates-and-financial-stability-report-dates-to-feb-2028", "rbnz",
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
BEA_PICK = [(r"^(Gross Domestic Product|GDP).*Advance", "GDP, advance estimate", "High", "us_gdp"),
            (r"^(Gross Domestic Product|GDP).*Second", "GDP, second estimate", "Medium", "us_gdp"),
            (r"^(Gross Domestic Product|GDP).*Third", "GDP, third estimate", "Medium", "us_gdp"),
            (r"^Personal Income and Outlays", "PCE price index and spending", "High", "us_pce"),
            (r"^U\.S\. International Trade in Goods and Services, (January|February|March|April|May|June|July|August|"
             r"September|October|November|December) \d{4}$", "Trade balance", "Low", "us_trade")]
CENSUS_PICK = [(r"^Advance Monthly Sales for Retail", "Retail sales", "Medium", "us_retail"),
               (r"^Advance Report on Durable Goods", "Durable goods orders", "Medium", "us_durable"),
               (r"^New Residential Construction", "Housing starts and permits", "Low", "us_housing"),
               (r"^New Residential Sales", "New home sales", "Low", "us_newhome")]
ONS_PICK = [(r"^Consumer price inflation, UK: ", "CPI y/y", "High", "uk_cpi"),
            (r"^Labour market statistics time series: ", "Unemployment rate (3 months)", "High", "uk_unemp"),
            (r"^GDP monthly estimate, UK: ", "GDP, monthly estimate", "Medium", "gb_gdpm"),
            (r"^GDP first quarterly estimate, UK: ", "GDP, first quarterly estimate", "Medium", "gb_gdpq"),
            (r"^Retail sales, Great Britain: ", "Retail sales", "Medium", "gb_retail")]
STATCAN_PICK = [(r"^Consumer Price Index$", "CPI y/y", "High", "ca_cpi"),
                (r"^Labour Force Survey$", "Unemployment rate", "High", "ca_unemp"),
                (r"^Gross domestic product by industry$", "GDP, monthly", "Medium", "can_gdpm"),
                (r"^Gross domestic product, income and expenditure$", "GDP, quarterly", "Medium", "can_gdpq"),
                (r"^Retail trade$", "Retail trade", "Medium", "can_retail"),
                (r"^Canadian international merchandise trade$", "Trade balance", "Low", "can_trade")]
EUROSTAT_PICK = [(r"^Flash estimate inflation euro area", "Inflation, flash estimate", "High", "eu_hicp"),
                 (r"^Inflation \(HICP\)", "Inflation, final", "Medium", "eu_hicp"),
                 (r"^Unemployment$", "Unemployment rate", "Medium", "eu_unemp"),
                 (r"^Preliminary flash estimate GDP", "GDP, preliminary flash", "Medium", "eu_gdp"),
                 (r"^Flash estimate GDP and employment", "GDP, flash estimate", "Low", "eu_gdp"),
                 (r"^Retail trade$", "Retail trade", "Low", "eu_retail"),
                 (r"^Industrial production$", "Industrial production", "Low", "eu_ip")]
ABS_PICK = [(r"^Consumer Price Index, Australia", "CPI", "High", "au_cpi"),
            (r"^Labour Force, Australia$", "Labour force", "High", "au_jobs"),
            (r"^Australian National Accounts: National Income, Expenditure and Product", "GDP", "High", "au_gdp"),
            (r"^Wage Price Index", "Wage price index", "Medium", "au_wpi"),
            (r"^Monthly Household Spending Indicator", "Household spending", "Medium", "au_spend"),
            (r"^International Trade in Goods$", "Trade balance", "Low", "au_trade")]

# What the figure is, for the releases whose title doesn't say it. Shown in the event's details.
FIGURES = {"us_gdp": "Real GDP, change from the quarter before at an annual rate",
           "us_pce": "PCE price index, change from a year earlier",
           "us_trade": "Goods and services, billions of US dollars",
           "us_retail": "Shops and restaurants, sales in dollars, change from the month before",
           "us_durable": "New orders in dollars, change from the month before",
           "us_housing": "Housing starts, number at an annual rate",
           "us_newhome": "Number sold, at an annual rate",
           "au_cpi": "Change from a year earlier", "au_jobs": "Unemployment rate",
           "au_gdp": "Real GDP, change from the quarter before", "au_wpi": "Change from the quarter before",
           "au_spend": "In dollars, change from the month before", "au_trade": "Goods only, billions of Australian dollars",
           "eu_hicp": "Euro area consumer prices (HICP), change from a year earlier",
           "eu_unemp": "Euro area, share of the labour force",
           "eu_retail": "Euro area sales volume, change from the month before",
           "eu_ip": "Euro area output, change from the month before",
           "eu_gdp": "Euro area real GDP, change from the quarter before",
           "gb_gdpm": "Real GDP, change from the month before", "gb_gdpq": "Real GDP, change from the quarter before",
           "gb_retail": "Sales volume including fuel, change from the month before",
           "can_gdpm": "Real GDP by industry, change from the month before",
           "can_gdpq": "Real GDP, change from the quarter before at an annual rate",
           "can_retail": "Retail sales in dollars, change from the month before",
           "can_trade": "Goods only, billions of Canadian dollars"}
# Figures of the releases from before this site read these sources, typed in from each release itself on 23 Dec 2026:
# (source, title, day): (actual, previous). They can go once the days have left the calendar.
PAST = {
    ("eurostat", "Inflation, flash estimate", "2026-11-04"): ("4.0%", "3.8%"),
    ("eurostat", "Retail trade", "2026-11-06"): ("-0.7%", "0.4%"),
    ("eurostat", "GDP, flash estimate", "2026-11-13"): ("0.4%", "0.6%"),
    ("eurostat", "Industrial production", "2026-11-16"): ("0.2%", "-0.5%"),
    ("eurostat", "Inflation, final", "2026-11-18"): ("4.0%", "3.8%"),
    ("eurostat", "Inflation, flash estimate", "2026-12-01"): ("3.7%", "4.0%"),
    ("eurostat", "Unemployment rate", "2026-12-02"): ("6.6%", "6.5%"),
    ("eurostat", "Retail trade", "2026-12-04"): ("0.4%", "-0.7%"),
    ("eurostat", "Industrial production", "2026-12-15"): ("0.2%", "0.3%"),
    ("eurostat", "Inflation, final", "2026-12-17"): ("3.7%", "4.0%"),
    ("bea", "GDP, second estimate", "2026-11-25"): ("4.3%", "2.2%"),
    ("ons", "GDP, monthly estimate", "2026-11-12"): ("0.2%", "0.0%"),
    ("ons", "GDP, first quarterly estimate", "2026-11-12"): ("0.7%", "0.5%"),
    ("ons", "GDP, monthly estimate", "2026-12-11"): ("0.0%", "0.2%"),
    ("ons", "Retail sales", "2026-11-20"): ("0.7%", "-0.6%"),
    ("ons", "Retail sales", "2026-12-18"): ("0.3%", "0.6%"),
    ("statcan", "Trade balance", "2026-11-04"): ("C$5.4B", "C$5.0B"),
    ("statcan", "GDP, monthly", "2026-11-30"): ("-0.3%", "0.0%"),
    ("statcan", "GDP, quarterly", "2026-11-30"): ("2.2%", "4.1%"),
    ("statcan", "Trade balance", "2026-12-08"): ("C$4.5B", "C$5.7B"),
    ("statcan", "Retail trade", "2026-11-20"): ("0.8%", ""),
    ("statcan", "Retail trade", "2026-12-18"): ("-1.0%", "0.7%"),
    ("statcan", "GDP, monthly", "2026-12-23"): ("0.2%", "-0.3%"),
}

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


def before(key):
    """The period before: '2026-11' -> '2026-10', '2026-Q1' -> '2025-Q4'."""
    if "Q" not in key:
        return shift(key, -1)
    y, q = key.split("-Q")
    return f"{y}-Q{int(q) - 1}" if q != "1" else f"{int(y) - 1}-Q4"


def label(key):
    """'2026-11' -> 'Nov 2026'."""
    y, m = key.split("-")
    return MONTHS[int(m) - 1][:3] + " " + y


def ev(t, cur, title, impact, src, url, key="", pk="", per="", approx=False):
    e = {"t": t.astimezone(UTC).isoformat(), "cur": cur, "title": title, "impact": impact, "src": src, "url": url,
         "per": per or (label(pk) if re.fullmatch(r"\d{4}-\d\d", pk or "") else ""), "act": "", "prev": "",
         "k": key, "pk": pk}
    if key in FIGURES:
        e["fig"] = FIGURES[key]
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
                          pk=f"{q.group(2)}-Q{q.group(1)} {p[0].split()[1]}" if q else month_key(f["SUMMARY"]) or "",
                          per=q and f"Q{q.group(1)} {q.group(2)}"))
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
                          "census", url or SOURCES["census"]["url"], p[2], pk=month_key(cells[3]) or ""))
    return out


def eurostat_period(key, day):
    """The period a euro indicator released on day is for; the calendar feed doesn't say it."""
    ym = f"{day:%Y-%m}"
    if key == "eu_gdp":  # 30 and 45 days after the quarter
        y, q = day.year, (day.month - 1) // 3
        return f"{y}-Q{q}" if q else f"{y - 1}-Q4"
    if key == "eu_hicp":  # the flash can come out on the last days of its own month
        return ym if day.day >= 27 else shift(ym, -1)
    return shift(ym, -1 if day.day >= 27 else -2)


def eurostat(get):
    """Euro indicators. The feed gives days only; Eurostat publishes euro indicators at 11:00 Luxembourg time."""
    raw = get("https://ec.europa.eu/eurostat/o/calendars/eventsIcal?theme=0&category=2", tries=2).decode("utf-8", "replace")
    out = []
    for f in ics(raw):
        p = pick(EUROSTAT_PICK, f.get("SUMMARY", ""))
        if p and re.fullmatch(r"\d{8}", f.get("DTSTART", "")):
            day = dt.datetime.strptime(f["DTSTART"], "%Y%m%d").date()
            d, pk = day.isoformat(), eurostat_period(p[2], day)
            out.append(ev(at(d, "11:00", LUX), "EUR", p[0], p[1], "eurostat",
                          "https://ec.europa.eu/eurostat/web/main/news/euro-indicators", p[2], pk,
                          per="Q" in pk and f"{pk[5:]} {pk[:4]}", approx=True))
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
            elif pk and p[2] == "gb_gdpq":  # named by its last month
                pk = f"{pk[:4]}-Q{int(pk[5:]) // 3}"
                per = f"{pk[5:]} {pk[:4]}"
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
            q = q and (q.group(2), "First Second Third Fourth".split().index(q.group(1)) + 1)
            out.append(ev(at(r["date"][:10], "08:30", TOR), "CAD", p[0], p[1], "statcan", url, p[2],
                          f"{q[0]}-Q{q[1]}" if q else month_key(r.get("description", "")) or "", q and f"Q{q[1]} {q[0]}"))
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
                                  SOURCES["abs"]["url"], p[2], month_key(per.group(1)) or "" if per else "",
                                  per.group(1).strip() if per else ""))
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
    try:  # SNB data portal, SNB policy rate (cube snbgwdzid, code LZ), daily, updated every few days
        text = get(f"https://data.snb.ch/api/cube/snbgwdzid/data/csv/en?fromDate={y}-01-01", tries=2).decode("utf-8-sig")
        rows = [(r[0], float(r[2])) for r in csv.reader(io.StringIO(text), delimiter=";") if len(r) == 3 and r[1] == "LZ" and r[2]]
        out["snb"] = decisions(bank["snb"], rows, 1)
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


def change(m, key):
    """The change from the period before as text, from levels."""
    a, b = m.get(key), m.get(before(key))
    return one((a / b - 1) * 100) if a and b else None


def one(v):
    return pct(round(float(v), 1) + 0.0)  # + 0.0 turns -0.0 into 0.0


def money(v, sign):
    return f"{'-' if round(v, 1) < 0 else ''}{sign}{abs(v):.1f}B"


def v_ons_activity(get):
    out = {}
    for key, path, part in [("gb_gdpm", "economy/grossdomesticproductgdp/timeseries/ecyx/mgdp", "months"),
                            ("gb_gdpq", "economy/grossdomesticproductgdp/timeseries/ihyq/pn2", "quarters"),
                            ("gb_retail", "businessindustryandtrade/retailindustry/timeseries/j5ec/drsi", "months")]:
        out[key] = {}
        for m in json.loads(get(f"https://www.ons.gov.uk/{path}/data", tries=2))[part]:
            if m["year"] >= "2025" and m["value"]:
                pk = f'{m["year"]}-{m["quarter"]}' if part == "quarters" else f'{m["year"]}-{MONTHS.index(m["month"]) + 1:02d}'
                out[key][pk] = one(m["value"])
    return out


def v_statcan_activity(get):
    ids = {65201210: "gdpm", 62305752: "gdpq", 1446859483: "retail", 87008984: "trade"}
    body = json.dumps([{"vectorId": v, "latestN": 14} for v in ids]).encode()
    r = json.loads(get("https://www150.statcan.gc.ca/t1/wds/rest/getDataFromVectorsAndLatestNPeriods", tries=2,
                       data=body, ctype="application/json"))
    s = {ids[x["object"]["vectorId"]]: {p["refPer"][:7]: float(p["value"]) for p in x["object"]["vectorDataPoint"] if p["value"] is not None}
         for x in r}
    q = {f"{k[:4]}-Q{(int(k[5:]) + 2) // 3}": v for k, v in s["gdpq"].items()}
    return {"can_gdpm": monthly(s["gdpm"], change), "can_retail": monthly(s["retail"], change),
            "can_gdpq": {k: one(((v / q[before(k)]) ** 4 - 1) * 100) for k, v in q.items() if before(k) in q},
            "can_trade": {k: money(v / 1000, "C$") for k, v in s["trade"].items()}}


CENSUS = {"us_retail": ("MARTS", "44X72", "MPCSM", one), "us_durable": ("M3ADV", "MDM", "MPCNO", one),
          "us_housing": ("RESCONST", "ASTARTS", "TOTAL", lambda v: f"{float(v) / 1000:.2f}M"),
          "us_newhome": ("RESSALES", "ASOLD", "TOTAL", lambda v: f"{float(v):.0f}K")}


def v_census(get):
    """The Census Bureau's data files, one per report: tables of codes, then the data. Seasonally adjusted, whole US."""
    out = {}
    for key, (report, cat, kind, fmt) in CENSUS.items():
        z = zipfile.ZipFile(io.BytesIO(get(f"https://www.census.gov/econ_getzippedfile/?programCode={report}", tries=2)))
        text = z.read(next(n for n in z.namelist() if n.endswith(".csv"))).decode("utf-8", "replace").replace("\r", "")
        part = {}
        for block in re.split(r"\n\s*\n", text):
            head, _, rows = block.strip().partition("\n")
            part[head.strip()] = list(csv.DictReader(io.StringIO(rows)))
        c = next(x["cat_idx"] for x in part["CATEGORIES"] if x["cat_code"] == cat)
        d = next(x["dt_idx"] for x in part["DATA TYPES"] if x["dt_code"] == kind)
        g = next(x["geo_idx"] for x in part["GEO LEVELS"] if x["geo_code"] == "US")
        month = {x["per_idx"]: f"{dt.datetime.strptime(x['per_name'], '%b-%Y'):%Y-%m}" for x in part["TIME PERIODS"]}
        out[key] = {month[x["per_idx"]]: fmt(x["val"]) for x in part["DATA"]
                    if (x["cat_idx"], x["dt_idx"], x["geo_idx"], x["is_adj"]) == (c, d, g, "1")
                    and month[x["per_idx"]] >= str(dt.date.today().year - 1) and re.fullmatch(r"-?[\d.]+", x["val"])}
        if not out[key]:
            raise ValueError(f"{key}: no figures")
    return out


EUROSTAT = {"eu_hicp": "prc_hicp_minr?coicop18=TOTAL&unit=RCH_A",
            "eu_unemp": "une_rt_m?s_adj=SA&age=TOTAL&sex=T&unit=PC_ACT",
            "eu_retail": "sts_trtu_m?indic_bt=VOL_SLS&nace_r2=G47&s_adj=SCA&unit=PCH_PRE",
            "eu_ip": "sts_inpr_m?indic_bt=PRD&nace_r2=B-D&s_adj=SCA&unit=PCH_PRE",
            "eu_gdp": "namq_10_gdp?na_item=B1GQ&s_adj=SCA&unit=CLV_PCH_PRE"}


def v_eurostat(get):
    """Euro area of 21 countries (since January 2026). updated: when each dataset last changed, so that a final
    figure isn't taken from a dataset that still has the flash."""
    out, y = {"updated": {}}, dt.date.today().year - 1
    for key, q in EUROSTAT.items():
        since = f"{y}-Q1" if key == "eu_gdp" else f"{y}-06"
        r = json.loads(get("https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/"
                           f"{q}&geo=EA21&sinceTimePeriod={since}", tries=2))
        if any(n != 1 for name, n in zip(r["id"], r["size"]) if name != "time"):
            raise ValueError(f"{key}: more than one series")
        out[key] = {k: one(r["value"][str(i)]) for k, i in r["dimension"]["time"]["category"]["index"].items() if str(i) in r["value"]}
        out["updated"][key] = r["updated"]
    return out


def words(page):
    """A web page as plain text."""
    page = re.sub(r"(?s)<(script|style).*?</\1>", " ", page.decode("utf-8", "replace"))
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page)))


def recent(day, days=60):
    return (dt.date.today() - dt.timedelta(days=days)).isoformat() <= day <= dt.date.today().isoformat()


def v_bea(get, old, events):
    """Read from BEA's releases themselves, which name the month or the estimate they are for. Each is read once:
    {key: {period: [actual, previous]}}."""
    out = {k: dict(old.get(k) or {}) for k in ("us_gdp", "us_pce", "us_trade")}
    now = dt.datetime.now(UTC)
    todo = [e for e in events if e["src"] == "bea" and e["pk"] and e["pk"] not in out.get(e["k"], {e["pk"]: 0})
            and now - dt.timedelta(days=60) < dt.datetime.fromisoformat(e["t"]) <= now]
    newest = max((e["t"] for e in events if e["k"] == "us_gdp" and dt.datetime.fromisoformat(e["t"]) <= now), default="")
    todo = [e for e in todo if e["k"] != "us_gdp" or e["t"] == newest]  # an older estimate is no longer on the GDP page
    ud = {"increased": 1, "rose": 1, "decreased": -1, "fell": -1, "declined": -1}
    updown, num = "(" + "|".join(ud) + ")", r"(\d+\.\d+)"
    pages = {}

    def page(url):
        if url not in pages:
            pages[url] = words(get("https://www.bea.gov/" + url, tries=1))
        return pages[url]

    for e in todo:
        k, pk = e["k"], e["pk"]
        try:
            if k == "us_gdp":  # the GDP page has the newest estimate only
                m = re.search(rf"GDP ?\) {updown} at an annual rate of {num} percent in the (first|second|third|fourth) quarter of (\d{{4}}).{{0,60}}?"
                              rf"according to the (\w+) estimate.{{0,120}}?In the (?:first|second|third|fourth) quarter(?: of \d{{4}})?, real GDP {updown} {num} percent",
                              page("data/gdp/gross-domestic-product"))
                if m and pk == f"{m[4]}-Q{'first second third fourth'.split().index(m[3]) + 1} {m[5]}":
                    out[k][pk] = [one(ud[m[1]] * float(m[2])), one(ud[m[6]] * float(m[7]))]
                continue
            month = MONTHS[int(pk[5:]) - 1]
            last = MONTHS[int(before(pk)[5:]) - 1]
            slug = f"{month.lower()}-{pk[:4]}"
            year = e["t"][:4]
            if k == "us_pce":
                m = re.search(rf"From the same month one year ago, the PCE price index for {month} {updown} {num} percent",
                              page(f"news/{year}/personal-income-and-outlays-{slug}"))
                p = re.search(rf"{last} {before(pk)[:4]} ([+-]?\d+\.\d+)\s?%", page("data/personal-consumption-expenditures-price-index"))
                if m:
                    out[k][pk] = [one(ud[m[1]] * float(m[2])), one(p[1]) if p else ""]
            else:
                m = re.search(rf"goods and services (deficit|surplus) was \${num} billion in {month}, (?:up|down) \$[\d.]+ billion from \${num} billion in {last}",
                              page(f"news/{year}/us-international-trade-goods-and-services-{slug}"))
                if m:
                    sign = -1 if m[1] == "deficit" else 1
                    out[k][pk] = [money(sign * float(m[2]), "$"), money(sign * float(m[3]), "$")]
        except Exception as x:
            print("  BEA", k, pk, x, file=sys.stderr)
    return out


ABS = {"au_cpi": "economy/price-indexes-and-inflation/consumer-price-index-australia",
       "au_jobs": "labour/employment-and-unemployment/labour-force-australia",
       "au_gdp": "economy/national-accounts/australian-national-accounts-national-income-expenditure-and-product",
       "au_wpi": "economy/price-indexes-and-inflation/wage-price-index-australia",
       "au_spend": "economy/finance/monthly-household-spending-indicator",
       "au_trade": "economy/international-trade/international-trade-goods"}


def step(key):
    return -3 if key in ("au_gdp", "au_wpi") else -1  # quarters are named by their last month


def abs_figures(key, pk, text):
    """[actual, previous] from the words of the ABS release for the month pk, or None."""
    def name(k, form):  # "%b-%y": Nov-26
        return dt.date(int(k[:4]), int(k[5:]), 1).strftime(form)

    last, n = shift(pk, step(key)), r"(-?[\d,]+(?:\.\d+)?)"
    if key == "au_cpi":
        m = re.search(rf"12 months to {name(pk, '%B %Y')}: The Consumer Price Index \(CPI\) (rose|fell) {n}%"
                      rf"(?:, (?:up|down) from {n}% in the 12 months to {name(last, '%B %Y')})?", text)
        return m and [one(float(m[2]) * (1 if m[1] == "rose" else -1)), one(m[3]) if m[3] else ""]
    if key == "au_jobs":
        m = re.search(rf"Seasonally adjusted {name(last, '%b-%y')} {name(pk, '%b-%y')} .{{0,600}}?Unemployment rate {n}% {n}%", text)
        return m and [one(m[2]), one(m[1])]
    if key == "au_gdp":  # five quarters, then the year; "-" is nil or rounded to zero
        m = re.search(rf"to {name(last, '%b %y')} {name(last, '%b %y')} to {name(pk, '%b %y')} Through the year.{{0,80}}?"
                      r" GDP((?: -?\d+\.\d| -){6}) ", text)
        v = m and ["0" if x == "-" else x for x in m[1].split()]
        return m and [one(v[4]), one(v[3])]
    if key in ("au_wpi", "au_spend"):
        form = "%b-%y" if key == "au_wpi" else "%b-%Y"
        start = "All sector WPI, quarterly" if key == "au_wpi" else "Household spending, current price, seasonally adjusted"
        m = re.search(rf"{start}.{{0,6000}}? {name(last, form)} {n} {n} {name(pk, form)} {n} {n}", text)
        return m and [one(m[3]), one(m[1])]
    m = re.search(rf"seasonally adjusted \S+ \d\d \(\$m\) {name(last, '%b %y')} \(\$m\) {name(pk, '%b %y')} \(\$m\).{{0,80}}?"
                  rf"Balance on goods {n} {n} {n} ", text)
    return m and [money(float(m[i].replace(",", "")) / 1000, "A$") for i in (3, 2)]


def v_abs(get, old, events):
    """Read from the ABS releases, each at an address with its month. Each is read once, and the one before the next
    release too, for its "previous"."""
    out, now, todo = {k: dict(old.get(k) or {}) for k in ABS}, dt.datetime.now(UTC), []
    for key in ABS:
        mine = sorted((dt.datetime.fromisoformat(e["t"]), e["pk"]) for e in events if e["k"] == key and e["pk"])
        todo += [(key, pk) for t, pk in mine if now - dt.timedelta(days=60) < t <= now]
        todo += [(key, shift(pk, step(key))) for t, pk in mine if t > now][:1]
    for key, pk in dict.fromkeys(todo):
        if pk in out[key]:
            continue
        try:
            slug = f"{MONTHS[int(pk[5:]) - 1][:3].lower()}-{pk[:4]}"
            v = abs_figures(key, pk, words(get(f"https://www.abs.gov.au/statistics/{ABS[key]}/{slug}", tries=1)))
            if v:
                out[key][pk] = v
            else:
                print("  ABS", key, pk, "figure not found on the page", file=sys.stderr)
        except Exception as x:
            print("  ABS", key, pk, x, file=sys.stderr)
    return out


def v_boj(get, old, events):
    """The target for the overnight call rate, from the statement (PDF) of each meeting. Read once."""
    out = dict(old.get("boj") or {})
    for d in next(b[8] for b in BANKS if b[0] == "boj").split():
        if d in out or not recent(d, 90):
            continue
        try:
            import pypdf
            pdf = get(f"https://www.boj.or.jp/en/mopo/mpmdeci/mpr_{d[:4]}/k{d[2:].replace('-', '')}a.pdf", tries=1)
            text = re.sub(r"\s+", " ", pypdf.PdfReader(io.BytesIO(pdf)).pages[0].extract_text())
        except Exception as x:
            print("  BoJ", d, x, file=sys.stderr)
            continue
        m = re.search(r"overnight call rate to remain at around (\d+(?: ?\. ?\d+)?) ?percent", text)
        if m:
            out[d] = pct(float(m.group(1).replace(" ", "")), 2)
    return {"boj": out}


def v_bis(get, old, events):
    """The RBA's and RBNZ's rates from the Bank for International Settlements, whose daily list comes from the central
    banks: their own sites turn scripts away. The file is updated about once a week, and is read only while a
    decision still has no rate."""
    out = {k: dict(old.get(k) or {}) for k in ("rba", "rbnz")}
    bank = {b[0]: b[8] for b in BANKS}
    if not any(recent(d) and not (out[k].get(d) or [""])[0] for k in out for d in bank[k].split()):
        return out
    z = zipfile.ZipFile(io.BytesIO(get("https://data.bis.org/static/bulk/WS_CBPOL_csv_flat.zip", tries=1)))
    rows = {"AU": [], "NZ": []}
    since = (dt.date.today() - dt.timedelta(days=150)).isoformat()
    with z.open(z.namelist()[0]) as f:
        for r in csv.DictReader(io.TextIOWrapper(f, "utf-8-sig")):
            a, day, v = r["REF_AREA:Reference area"][:2], r["TIME_PERIOD:Time period or range"], r["OBS_VALUE:Observation Value"]
            if a in rows and r["FREQ:Frequency"][:1] == "D" and day >= since and v not in ("", "NaN"):
                rows[a].append((day, float(v)))
    for k, a in (("rba", "AU"), ("rbnz", "NZ")):  # a new rate starts the day after the decision
        found = decisions(bank[k], sorted(rows[a]), 1)
        out[k].update({d: v for d, v in found.items() if recent(d) and v[0]})
    return out


VALUES = [("bls", v_bls, ["us_cpi", "us_core", "us_nfp", "us_unemp", "us_ppi", "us_jolts"]), ("rates", v_rates, ["ecb", "boe", "boc", "snb"]), ("ons", v_ons, ["uk_"]),
          ("statcan", v_statcan, ["ca_"]), ("ons_activity", v_ons_activity, ["gb_"]),
          ("statcan_activity", v_statcan_activity, ["can_"]), ("eurostat", v_eurostat, ["eu_"]),
          ("census", v_census, list(CENSUS))]
# Sources read release by release: each keeps what it has and looks only for what is missing, on every run.
RELEASES = [("bea", v_bea), ("abs", v_abs), ("boj", v_boj), ("bis", v_bis)]
FORMAT = 3  # raise it when the events get new fields, so calendars saved before are read again


# ---- putting it together ------------------------------------------------------------------------------

def build(get, old):
    """old: what this returned last time, or None. A calendar or a set of numbers that fails this time is
    taken from old, so one source being down doesn't empty the calendar."""
    old = old or {}
    now = dt.datetime.now(UTC)
    groups, values = dict(old.get("groups") or {}), dict(old.get("values") or {})

    for name, fn, max_age_h in GROUPS:
        g = groups.get(name)
        if g and g.get("format") == FORMAT and max_age_h and now - dt.datetime.fromisoformat(g["at"]) < dt.timedelta(hours=max_age_h):
            continue
        try:
            evs, seen = [], set()
            for e in fn(get):  # the same release listed twice by a source is kept once
                if (e["src"], e["title"], e["t"]) not in seen:
                    seen.add((e["src"], e["title"], e["t"]))
                    evs.append(e)
            if not evs or not all(e["t"] and e["src"] and e["title"] for e in evs):
                raise ValueError(f"{len(evs)} events, or one without a time, title or source")
            if name in ("census", "abs"):  # their calendars list only what is still to come, so what has passed is kept
                listed = {(e["title"], e["pk"]) for e in evs}
                evs = [e for e in (g or {}).get("events") or [] if (e["title"], e["pk"]) not in listed
                       and now - dt.timedelta(days=100) < dt.datetime.fromisoformat(e["t"]) <= now] + evs
            groups[name] = {"at": now.isoformat(timespec="minutes"), "format": FORMAT, "events": evs}
        except Exception as e:
            print("  calendar", name, "FAILED:", e, "- keeping the last good copy", file=sys.stderr)

    events = [e for g in groups.values() for e in g["events"]]
    # Fetch a set of numbers when a release it covers has just happened, or every 6 hours anyway. The activity
    # figures are also fetched again on every run for two days while a release's own figure isn't there yet.
    for name, fn, prefixes in VALUES:
        last = values.get(name)
        since = dt.datetime.fromisoformat(last["at"]) if last else None
        due = not since or now - since > dt.timedelta(hours=6) or any(
            since <= dt.datetime.fromisoformat(e["t"]) <= now for e in events if e["k"] and e["k"].startswith(tuple(prefixes)))
        if not due and name in ("ons_activity", "statcan_activity", "eurostat", "census"):
            due = any(e["k"].startswith(tuple(prefixes)) and now - dt.timedelta(days=2) < dt.datetime.fromisoformat(e["t"]) <= now
                      and (e["pk"] not in (last["v"].get(e["k"]) or {})
                           or dt.datetime.fromisoformat((last["v"].get("updated") or {}).get(e["k"], e["t"])) < dt.datetime.fromisoformat(e["t"]))
                      for e in events)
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
    for name, fn in RELEASES:
        try:
            values[name] = {"at": now.isoformat(timespec="minutes"), "v": fn(get, (values.get(name) or {}).get("v") or {}, events)}
        except Exception as e:
            print("  numbers", name, "FAILED:", e, file=sys.stderr)
    known = {k: v for x in values.values() for k, v in x["v"].items()}
    updated = known.pop("updated", {})
    shown = {(e["src"], e["title"], e["t"]): (e["act"], e["prev"]) for e in old.get("events") or [] if e.get("act") and e.get("fig")}
    passed = {}  # the newest release so far of each figure's period: a flash and a final share one
    for e in events:
        if e["k"] in FIGURES and dt.datetime.fromisoformat(e["t"]) <= now:
            passed[e["k"], e["pk"]] = max(e["t"], passed.get((e["k"], e["pk"]), ""))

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
            if k in ("fed", "boj"):
                dates = next(b[8] for b in BANKS if b[0] == k).split()
                i = dates.index(pk) if pk in dates else -1
                e["act"], e["prev"] = v.get(pk, ""), v.get(dates[i - 1], "") if i > 0 else ""
            elif isinstance(v.get(pk), list):
                e["act"], e["prev"] = v[pk]
            elif k in ABS:
                e["prev"] = (v.get(shift(pk, step(k))) or [""])[0]
            elif k in ("us_gdp", "us_pce", "us_trade"):  # not out yet, or not read: the last figure of the period before
                last = before(pk.split()[0])
                e["prev"] = next((v[x][0] for x in (last, last + " third", last + " second", last + " advance") if x in v), "")
            else:
                e["act"], e["prev"] = v.get(pk, ""), v.get(before(pk), "") if re.fullmatch(r"\d{4}-(\d\d|Q\d)", pk) else ""
                late = k in updated and dt.datetime.fromisoformat(updated[k]) < t  # not updated since this release
                if k in FIGURES and t <= now and (late or passed[k, pk] > e["t"]):  # another estimate's figure
                    e["act"] = ""
            if t > now:
                e["act"] = ""
        if k in FIGURES and t <= now:
            e["act"], e["prev"] = PAST.get((e["src"], e["title"], e["t"][:10])) or shown.get((e["src"], e["title"], e["t"])) or (e["act"], e["prev"])
        if start <= t <= end:
            out.append(e)
    return {"events": out, "groups": groups, "values": values}
