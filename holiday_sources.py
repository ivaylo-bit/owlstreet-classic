"""Bank holidays for the economic calendar's eight currencies, from official sources only.

Two come from official lists read on every build:
  GBP  GOV.UK bank holidays for England and Wales (https://www.gov.uk/bank-holidays.json)
  JPY  the Cabinet Office's list of national holidays (syukujitsu.csv), plus 31 December to 3 January,
       when the Bank of Japan and Japan's banks are closed (Bank of Japan holiday schedule)

The others follow the rules each official body publishes, worked out here for this year and next:
  USD  Federal Reserve holidays (K.8). One on a Sunday moves to Monday; on a Saturday the Reserve
       Banks stay open on the Friday before, so no weekday is lost.
  EUR  TARGET closing days set by the ECB: 1 January, Good Friday, Easter Monday, 1 May, 25 and 26 December.
  CAD  Bank of Canada holiday schedule: the national holidays, plus Family Day and the Civic Holiday
       that Ontario (Toronto's banks) keeps.
  AUD  New South Wales public holidays and the NSW bank holiday (Sydney's banks).
  NZD  New Zealand public holidays. Matariki's date is set by law each year and typed in below.
  CHF  SIX's trading currency holiday calendar for the Swiss franc (Zurich).

Only weekdays are kept: a holiday on a Saturday or Sunday closes nothing extra.
Each holiday is {"d": "YYYY-MM-DD", "cur": "USD", "title": "...", "src": key in SOURCES}.
"""
import csv
import datetime as dt
import io
import json

D = dt.date
DAY = dt.timedelta(days=1)

SOURCES = {
    "hol_fed": {"short": "Fed", "name": "Federal Reserve holidays (K.8)",
                "url": "https://www.federalreserve.gov/aboutthefed/k8.htm",
                "credit": "Source: Board of Governors of the Federal Reserve System. Public domain.",
                "lic": "https://www.federalreserve.gov/disclaimer.htm"},
    "hol_ecb": {"short": "ECB", "name": "TARGET closing days (European Central Bank)",
                "url": "https://www.ecb.europa.eu/press/pr/date/2000/html/pr001214_4.en.html",
                "credit": "Source: European Central Bank. Reuse allowed with the source acknowledged.",
                "lic": "https://www.ecb.europa.eu/services/disclaimer/html/index.en.html"},
    "hol_uk": {"short": "GOV.UK", "name": "UK bank holidays (GOV.UK)",
               "url": "https://www.gov.uk/bank-holidays",
               "credit": "Contains public sector information licensed under the Open Government Licence v3.0.",
               "lic": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"},
    "hol_jp": {"short": "BoJ", "name": "Bank of Japan holiday schedule and the Cabinet Office's national holidays",
               "url": "https://www.boj.or.jp/en/about/outline/holi.htm",
               "credit": "Source: Cabinet Office, Government of Japan (national holidays); Bank of Japan.",
               "lic": "https://www.cao.go.jp/notice/rules.html"},
    "hol_ca": {"short": "BoC", "name": "Bank of Canada holiday schedule",
               "url": "https://www.bankofcanada.ca/press/upcoming-events/bank-of-canada-holiday-schedule/",
               "credit": "Source: Bank of Canada.",
               "lic": "https://www.bankofcanada.ca/terms/"},
    "hol_au": {"short": "NSW Gov", "name": "NSW public holidays (New South Wales Government)",
               "url": "https://www.nsw.gov.au/about-nsw/public-holidays",
               "credit": "Source: NSW Government.",
               "lic": "https://www.nsw.gov.au/nsw-government/copyright"},
    "hol_nz": {"short": "Employment NZ", "name": "New Zealand public holidays (Employment New Zealand)",
               "url": "https://www.employment.govt.nz/leave-and-holidays/public-holidays/public-holidays-and-anniversary-dates",
               "credit": "Source: Employment New Zealand, Ministry of Business, Innovation and Employment.",
               "lic": "https://www.employment.govt.nz/about/copyright"},
    "hol_ch": {"short": "SIX", "name": "SIX trading currency holiday calendar (CHF)",
               "url": "https://www.six-group.com/en/market-data/news-tools/trading-currency-holiday-calendar.html",
               "credit": "Source: SIX Group.",
               "lic": "https://www.six-group.com/en/legal-notice.html"},
}

# Matariki, set by the Te Kahui o Matariki Public Holiday Act 2022 (Schedule 1).
MATARIKI = {2026: D(2026, 7, 10), 2027: D(2027, 6, 25), 2028: D(2028, 7, 14), 2029: D(2029, 7, 6),
            2030: D(2030, 6, 21)}

# Japanese names in the Cabinet Office list, in English.
JP_NAMES = {"元日": "New Year's Day", "成人の日": "Coming of Age Day", "建国記念の日": "National Foundation Day",
            "天皇誕生日": "Emperor's Birthday", "春分の日": "Vernal Equinox Day", "昭和の日": "Showa Day",
            "憲法記念日": "Constitution Memorial Day", "みどりの日": "Greenery Day", "こどもの日": "Children's Day",
            "海の日": "Marine Day", "山の日": "Mountain Day", "敬老の日": "Respect for the Aged Day",
            "秋分の日": "Autumnal Equinox Day", "スポーツの日": "Sports Day", "体育の日": "Health and Sports Day",
            "文化の日": "Culture Day", "勤労感謝の日": "Labour Thanksgiving Day", "休日": "Substitute holiday",
            "国民の休日": "Citizens' Holiday"}


def easter(y):
    """Easter Sunday (Gregorian calendar)."""
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    return D(y, (h + l - 7 * m + 114) // 31, (h + l - 7 * m + 114) % 31 + 1)


def nth(y, month, wd, n):
    """The n-th weekday wd (Monday 0) of a month; n=-1 for the last."""
    if n > 0:
        d = D(y, month, 1)
        return d + ((wd - d.weekday()) % 7 + 7 * (n - 1)) * DAY
    d = D(y, month + 1, 1) - DAY if month < 12 else D(y, 12, 31)
    return d - ((d.weekday() - wd) % 7) * DAY


def monday_if_weekend(d):
    return d + (7 - d.weekday()) % 7 * DAY if d.weekday() >= 5 else d


def pair(d1, n1, n2):
    """Two holidays on consecutive days (25 and 26 December, 1 and 2 January), each moved to the next
    free weekday when it falls on a weekend, as the UK, Canada, NSW and New Zealand do."""
    out, taken = [], set()
    for d, n in ((d1, n1), (d1 + DAY, n2)):
        if d.weekday() < 5:
            out.append((d, n)); taken.add(d)
    for d, n in ((d1, n1), (d1 + DAY, n2)):
        if d.weekday() >= 5:
            x = d
            while x.weekday() >= 5 or x in taken:
                x += DAY
            out.append((x, n + " (observed)")); taken.add(x)
    return out


def us(y):
    hs = [(D(y, 1, 1), "New Year's Day"), (nth(y, 1, 0, 3), "Martin Luther King Jr. Day"),
          (nth(y, 2, 0, 3), "Washington's Birthday"), (nth(y, 5, 0, -1), "Memorial Day"),
          (D(y, 6, 19), "Juneteenth"), (D(y, 7, 4), "Independence Day"), (nth(y, 9, 0, 1), "Labor Day"),
          (nth(y, 10, 0, 2), "Columbus Day"), (D(y, 11, 11), "Veterans Day"),
          (nth(y, 11, 3, 4), "Thanksgiving Day"), (D(y, 12, 25), "Christmas Day")]
    # Sunday: closed the Monday after. Saturday: the Reserve Banks are open the Friday before.
    return [(d + DAY, n + " (observed)") if d.weekday() == 6 else (d, n) for d, n in hs]


def target(y):
    e = easter(y)
    return [(D(y, 1, 1), "New Year's Day"), (e - 2 * DAY, "Good Friday"), (e + DAY, "Easter Monday"),
            (D(y, 5, 1), "Labour Day"), (D(y, 12, 25), "Christmas Day"), (D(y, 12, 26), "Boxing Day")]


def canada(y):
    e, may24 = easter(y), D(y, 5, 24)
    hs = [(monday_if_weekend(D(y, 1, 1)), "New Year's Day"), (nth(y, 2, 0, 3), "Family Day (Ontario)"),
          (e - 2 * DAY, "Good Friday"), (may24 - may24.weekday() * DAY, "Victoria Day"),
          (monday_if_weekend(D(y, 7, 1)), "Canada Day"), (nth(y, 8, 0, 1), "Civic Holiday (Ontario)"),
          (nth(y, 9, 0, 1), "Labour Day"),
          (monday_if_weekend(D(y, 9, 30)), "National Day for Truth and Reconciliation"),
          (nth(y, 10, 0, 2), "Thanksgiving Day"), (monday_if_weekend(D(y, 11, 11)), "Remembrance Day")]
    return hs + pair(D(y, 12, 25), "Christmas Day", "Boxing Day")


def nsw(y):
    e = easter(y)
    hs = [(D(y, 1, 1), "New Year's Day"), (monday_if_weekend(D(y, 1, 26)), "Australia Day"),
          (e - 2 * DAY, "Good Friday"), (e + DAY, "Easter Monday"), (D(y, 4, 25), "Anzac Day"),
          (nth(y, 6, 0, 2), "King's Birthday"), (nth(y, 8, 0, 1), "Bank Holiday (NSW)"),
          (nth(y, 10, 0, 1), "Labour Day")]
    if D(y, 1, 1).weekday() >= 5:  # an extra day on the Monday after; Anzac Day gets none in NSW
        hs.append((monday_if_weekend(D(y, 1, 1)), "New Year's Day (observed)"))
    return hs + pair(D(y, 12, 25), "Christmas Day", "Boxing Day")


def nz(y):
    e = easter(y)
    hs = pair(D(y, 1, 1), "New Year's Day", "Day after New Year's Day") + [
        (monday_if_weekend(D(y, 2, 6)), "Waitangi Day"), (e - 2 * DAY, "Good Friday"),
        (e + DAY, "Easter Monday"), (monday_if_weekend(D(y, 4, 25)), "Anzac Day"),
        (nth(y, 6, 0, 1), "King's Birthday"), (nth(y, 10, 0, 4), "Labour Day")]
    if y in MATARIKI:
        hs.append((MATARIKI[y], "Matariki"))
    return hs + pair(D(y, 12, 25), "Christmas Day", "Boxing Day")


def swiss(y):
    e = easter(y)
    return [(D(y, 1, 1), "New Year's Day"), (D(y, 1, 2), "Berchtold's Day"), (e - 2 * DAY, "Good Friday"),
            (e + DAY, "Easter Monday"), (D(y, 5, 1), "Labour Day"), (e + 39 * DAY, "Ascension Day"),
            (e + 50 * DAY, "Whit Monday"), (D(y, 8, 1), "Swiss National Day"),
            (D(y, 12, 25), "Christmas Day"), (D(y, 12, 26), "St Stephen's Day")]


def uk(get):
    ev = json.loads(get("https://www.gov.uk/bank-holidays.json"))["england-and-wales"]["events"]
    return [(D.fromisoformat(e["date"]), e["title"].replace("’", "'")) for e in ev]


def japan(get, years):
    raw = get("https://www8.cao.go.jp/chosei/shukujitsu/syukujitsu.csv")
    text = raw.decode("cp932") if isinstance(raw, bytes) else raw
    hs = []
    for row in list(csv.reader(io.StringIO(text)))[1:]:
        if len(row) >= 2 and row[0].strip():
            y, m, d = map(int, row[0].split("/"))
            hs.append((D(y, m, d), JP_NAMES.get(row[1].strip(), "National holiday")))
    for y in years:  # banks close from 31 December to 3 January
        hs += [(D(y, 1, 2), "New Year bank closure"), (D(y, 1, 3), "New Year bank closure"),
               (D(y, 12, 31), "Year-end bank closure")]
    return hs


def build(get, today=None):
    today = today or dt.date.today()
    years = (today.year, today.year + 1)
    lo, hi = today - 60 * DAY, D(today.year + 1, 12, 31)
    out = []

    def add(cur, src, hs):
        for d, n in hs:
            if lo <= d <= hi and d.weekday() < 5:
                out.append({"d": d.isoformat(), "cur": cur, "title": n, "src": src})

    for y in years:
        add("USD", "hol_fed", us(y))
        add("EUR", "hol_ecb", target(y))
        add("CAD", "hol_ca", canada(y))
        add("AUD", "hol_au", nsw(y))
        add("NZD", "hol_nz", nz(y))
        add("CHF", "hol_ch", swiss(y))
    for cur, src, fn in (("GBP", "hol_uk", lambda: uk(get)), ("JPY", "hol_jp", lambda: japan(get, years))):
        try:
            add(cur, src, fn())
        except Exception as e:  # one list failing leaves the others
            print("  holidays:", cur, "failed:", e)
    seen, res = set(), []
    for h in sorted(out, key=lambda h: (h["d"], h["cur"])):
        if (h["d"], h["cur"]) not in seen:
            seen.add((h["d"], h["cur"])); res.append(h)
    if not any(h["cur"] == "GBP" for h in res) or not any(h["cur"] == "JPY" for h in res):
        raise RuntimeError("an official holiday list could not be read")
    return res
