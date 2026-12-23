# Owlstreet

A plain, table-first economic calendar with news and market prices, in Owlstreet's own look.
Live at https://owlstreet.net/ (the old address, ivaylo-bit.github.io/owlstreet-classic/, sends visitors there)

- `docs/index.html` is the whole site (one page: Calendar, Companies, News, Market and Settings).
- `docs/data.js` is the data snapshot, rebuilt by `build_data.py` (with `calendar_sources.py`).
- `docs/earnings.json` and `docs/co/` hold the rest of the 1,000 US companies on the Companies page (Earnings), from SEC filings. The page loads the first after it has opened, and a company's own file when it is picked. `build_data.py` refreshes the ones with new filings, up to 150 a run.
- `docs/reports.json` holds the yearly reports of large companies from outside the US (Companies page, Reports). It is made by
  `build_reports.py` from the list in `reports.txt`, with figures from the SEC (20-F and 40-F filings) and
  [filings.xbrl.org](https://filings.xbrl.org/) (European yearly reports, XBRL International). The page loads it when Reports is opened.
- The IPOs on the Companies page are in `docs/data.js`. `ipos()` in `build_data.py` finds them in SEC filings (S-1 and F-1 registrations of the last 180 days, no key) and refreshes them every 6 hours.
- `logos.txt` has the websites of those companies, which their logos are found by.
- `docs/stocks.json` is a list of stocks and their names from Wikidata (CC0). `build_data.py` makes it and takes company names from it. The page doesn't load it.
- The site installs as an app: `docs/manifest.webmanifest` (name, icons in `docs/app/`) and `docs/sw.js` (the saved copy
  for opening without a connection, and clicks on alerts). Alerts come from the server in
  `push/`, also when the site is closed; where that can't work, from the page while it is open.
- `docs/pics/` has the news pictures: photos of the sources and speakers (credited on the page, list in `PICS` in
  `build_data.py`), and in `news/` the ones that came with a headline. Resizing those needs Pillow (`pip install pillow`).
- Sources: central banks and statistics offices for the calendar; those and the US, UK and EU governments' own feeds
  for news (headlines that link to the source); hedge funds' and prop firms' own posts (`FIRMS` in `build_data.py`, last 60 days); SEC EDGAR for company filings and earnings (coming report dates are our own estimates), filings.xbrl.org for European yearly reports, the ECB for daily
  currency prices, the US Treasury for its yields, and CoinGecko (credited on the page) for crypto, gold, silver and the 5-minute
  currency lines. Charts are our own (`owlChart` in `docs/index.html`), with no chart library or widget. No forecasts and no broker data in the calendar. The data needs no API keys.
- Signing in is optional. It uses Google Firebase's free plan (project `owlstreet-8d328`): Google sign-in, and one Firestore record for each
  person with their colours, time zone, clock, chosen name and picture colours. `FB` in `docs/index.html` has its public web settings. The access rules are in
  `firebase/firestore.rules`; after a change, run `npx firebase-tools deploy --only firestore --project owlstreet-8d328` in that folder.
