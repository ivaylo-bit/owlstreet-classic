# Owlstreet Classic

A plain, table-first economic calendar with news and market prices, in Owlstreet's own look.
Live at https://ivaylo-bit.github.io/owlstreet-classic/

- `docs/index.html` is the whole site (one page: Calendar, News, Market and Settings).
- `docs/data.js` is the data snapshot, rebuilt by `build_data.py` (with `calendar_sources.py`).
- Sources: central banks and statistics offices for the calendar, SEC EDGAR for company filings, the ECB and
  FRED for daily prices, and CoinGecko (credited on the page) for crypto, gold, silver and the 5-minute
  currency lines. No forecasts and no broker data. No API keys are used.
