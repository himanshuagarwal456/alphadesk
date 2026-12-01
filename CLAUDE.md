# alphadesk

Orison upstream: /home/himanshu/alphadesk main

## Build, run and check

Python 3.10+ (3.12 recommended), in a virtualenv.

- Install: `pip install -e ".[server,dev,ui]"`
- Migrate: `alembic upgrade head` (SQLite under `~/.tradingagents/` by default;
  set `ALPHADESK_DATABASE_URL` for Postgres, then migrate again)
- Run: `alphadesk-api` (app at http://127.0.0.1:8000/app/, API under `/v1`)
- Test: `pytest`. API tests carry the `server` marker (`pytest -m server` runs
  only those; they need the `[server]` extra). Tests never touch the network:
  patch the downloader instead (e.g. `stockstats_utils.load_ohlcv`).
- Lint: `ruff check`

Factor risk prices: `ALPHADESK_FACTOR_PRICE_SOURCE` = `auto` (default: live
yfinance, falling back to illustrative fixture prices), `live` or `fixture`
(offline demo). `python -m tradingagents.factor_intelligence.prices` prints a
summary of what the risk model would load.
