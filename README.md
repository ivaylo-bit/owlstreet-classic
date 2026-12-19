# Owlstreet

A plain, table-first economic calendar with news and market prices, in Owlstreet's own look.
Live at https://ivaylo-bit.github.io/owlstreet-classic/

- `docs/index.html` is the whole site (one page: Calendar, News, Market and Settings).
- `docs/data.js` is the data snapshot, rebuilt by `build_data.py` (with `calendar_sources.py`).
- The site installs as an app: `docs/manifest.webmanifest` (name, icons in `docs/app/`) and `docs/sw.js` (the saved copy
  for opening without a connection, and clicks on alerts). Alerts come from the page, so only while it is open.
- `docs/pics/` has the news pictures: photos of the sources and speakers (credited on the page, list in `PICS` in
  `build_data.py`), and in `news/` the ones that came with a headline. Resizing those needs Pillow (`pip install pillow`).
- Sources: central banks and statistics offices for the calendar; those and the US, UK and EU governments' own feeds
  for news (headlines that link to the source); SEC EDGAR for company filings, the ECB and
  FRED for daily prices, and CoinGecko (credited on the page) for crypto, gold, silver and the 5-minute
  currency lines. The stock indexes are TradingView's free widget,
  with its logo and links kept on it. No forecasts and no broker data in the calendar. No API keys are used.
