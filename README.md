# Stock Analysis Desk · Stock Analysis

**English** | [简体中文](README.zh-CN.md)

> On-demand short-term research report generator for A-share ETFs / stocks / the broad market / boards / themes (default horizon: 5 trading days).
> On-demand A-share research desk: multi-source public market data → SQLite → deterministic rule engine + historical backtest engine + optional evidence-bound AI assistant → Word/PDF report. No future-return claims, **not investment advice**.

Data comes from the public market-data endpoints of Eastmoney / Tencent / Sina and is stored locally in SQLite; the rule engine outputs a "leaning / conditions for it to hold / counter-evidence risks", which does not constitute investment advice. The default interface is the CLI, plus an optional local-only web research interface (standard-library HTTP server and vanilla JS, no new dependencies) and locally controlled, off-by-default automation tasks and monitoring (Stage 8); there is no third-party database, and the only dependencies remain `python-docx` and `Pillow`.

## Features

- **Eight target types**: `etf:159801` (ETF), `stock:600584` (individual stock), `idx:sh000001` (index), `market` (broad market), `sector:网络安全` (industry/concept board; 网络安全 = cybersecurity), `theme:量子科技` (theme, multi-board coverage; 量子科技 = quantum technology), `portfolio` (holdings look-through), `compare:etf:159801` (peer comparison)
- **Three depth levels**: `quick` (local database only, ~5 seconds) / `standard` (+ live order book / fund flows / announcements, ~15-75 seconds) / `deep` (+ limit-up/limit-down pools / similar patterns / historical statistics, ~2-4 minutes)
- **Speedups and budgets**: parallel network assembly (limit-up/limit-down pools ∥ external indices, 3-way target quotes, 5 threads for the five broad-based indices, 4 threads for theme boards after deduplication); 60-second order-book cache; path-level circuit breaking + mirror-host rotation + exponential backoff in the shared network layer (`common/http.py`); `run`/`facts` support `--budget SECONDS` (defaults quick=15 / standard=30 / deep=45), degrading quickly once the budget is exhausted. Measured market deep cold start: 100.6s → 23.1s
- **Report contents**: conclusion card (conclusion + score / supporting evidence / risk factors / conditions for it to hold / counter-evidence risks / data quality / basis = cutoff · benchmark · source) → market temperature (sentiment gauge + gain/loss distribution, intraday turnover scaled to a full-day basis) → market regime (uptrend/downtrend/range/high volatility, interpretable rules) → five-factor scores (trend/momentum/volume/fund flow/risk, equal-weight Z-scores) → index panorama / market structure (broad market) → target quotes and technicals (order book, MA/RSI/MACD/BOLL/KDJ, candlestick chart) → board panorama + constituent structure (board/theme) → theme-board relative strength → fund flows → latest announcements → event timeline (event-store matching + post-event theme performance) → peer comparison → external markets (broad market) → historical similar-pattern statistics (deep) → holdings look-through (portfolio) → basis footnotes → disclaimer
- **Screener** (`screen`): filters within a board by budget / board access / one-lot amount / liquidity, ranks by a 3-factor composite momentum (today×0.2 + 5-day×0.5 + 20-day×0.3; today's value substitutes for a missing 5-day value, a missing 20-day value counts as 0), and displays RSI14, turnover rate, PE, total market cap, main-force net inflow and other indicators (these 5 are currently display-only and do not participate in scoring; 8-factor scoring is not yet implemented and is listed as a known limitation). Cost basis = one lot of 100 shares + commission (0.025%, minimum CNY 5) + transfer fee; can output JSON/CSV/screener-report docx
- **Event layer** (`event`): registers/queries events (idempotent); reports automatically match related events from the last 90 days and backtest the theme board's post-event 5-day performance
- **News and sentiment (optional external tool)**: `run`/`facts` can call an external news CLI implementing the `newsfeed/1` JSON contract (the `news` node in `config.json`); the report shows a "News and Sentiment" section with ≤8 items; `--news FILE|-` manually injects and overrides the automatic call, `--no-news` disables it, and the `quick` depth never calls it; a missing/failing/empty external tool always degrades (grey note), never interrupts, and never enters rule scoring. **Off by default** (`news.enabled=false` in `config.example.json`)
- **Event linkage** (`event from-news`): registers a chosen item from news output (`newsfeed/1` JSON) into the event store, reusing event idempotency (deduplicated by ts+title)
- **Rule calibration** (`calibrate`): the ledger settles at the settlement-date close (not the latest price at review time), distinguishing six states — not triggered / triggered-correct / triggered-wrong / not yet due / data missing / undeterminable; the hit-rate denominator includes misses and does not treat unsettled entries as failures; results are grouped by market regime at decision time; Beta(4,4) prior with n0=8 Bayesian shrinkage, low-sample results flagged; `--apply` writes only rule weights with sample size n>=8, and does not overwrite the config when no rule is applicable. See `docs/quant-calibration.md`
- **AI research assistant** (`ai/`, Stage 6, optional): extractive news summarization and event classification, announcement analysis, announcement-body/structured financial-indicator extraction (8 key indicators, missing values never filled with 0), company-profile organization, research-report writing assistance; offline by default, read-only over facts/news/announcements/financials/profile, never writes the market database or changes rule conclusions; external AI is enabled only with `--provider env` and `STOCK_AI_*` environment variables configured, and its output must pass evidence-ID + verbatim-quote verification — invalid output, failures, or trading instructions are automatically rejected/degraded; standalone `desk.py ai` report, see `docs/quant-ai.md`
- **Local visual research desk** (`web/`, Stage 7, optional): `desk.py web` starts a local interface listening only on `127.0.0.1`, with 10 views — market overview / stock search / stock analysis / technical-indicator charts / multi-factor scores / market environment / watchlist / holdings analysis / strategy backtesting / historical reports; all analysis uniformly calls the existing `compose.collect`, `core.indicators`, `backtest` and other modules without reimplementing algorithms; it does not call `run`/the ledger, watchlist and holdings edits write only `config.json`, and it does not call AI/news external tools; see `docs/quant-web.md`
- **Automation and monitoring** (`automation/`, Stage 8, off by default): local `desk.py automate` supports post-close daily market-data updates, scheduled watchlist analysis, data-source health checks, data-anomaly notifications, automatic analysis-report generation, and backtest job-queue management; an independent SQLite state store records runs, mutex locks, the notification outbox, and backtest jobs, with failure retries, logging, run-key deduplication, and `--dry-run`; notifications write only to the local outbox (`dry_run`), it never auto-installs system timers, never sends real external notifications, and performs no trading actions of any kind; see `docs/quant-automation.md`
- **Cross-asset comparison** (`cross`): gold/silver and gold/BTC ratios with 20-day correlation, US dollar index, US 10Y Treasury yield (explicit degradation when Eastmoney is unavailable)
- **Data layer** (`data/`): three data-source adapters (Eastmoney/Tencent/Sina) → gateway multi-source degradation (explicit states `ok / ok_fallback / empty / failed / format_error` with attempt traces) → unified normalization → SQLite storage/migration → quality checks. Candlesticks uniformly carry `source / adjustment / fetched_at` (forward-adjusted qfq by default; clear the old series before switching basis, different bases are never mixed in calculations); missing values stay None, never filled with 0; old databases migrate automatically (`PRAGMA user_version`)
- **Data quality** (`data/quality.py`): an explicit 0–100 formula (completeness 35 + timeliness 20 + consistency 25 + source reliability 20), covering missing data, OHLC relationships, abnormal price moves, abnormal volume, date continuity, source conflicts, and update times; scores and issues are stored in `quality_reports`, degradations/source switches in `fetch_log`, and surfaced explicitly in facts.errors and the report's "Data Quality and Sources" section; low quality (C/D) never silently enters analysis
- **Basis markers** (`core/quality.py`): all facts carry asof/source/basis markers; intraday turnover is scaled to a full-day basis
- **Technical indicators and statistics** (`core/indicators.py`): MA / EMA / MACD / RSI (Wilder) / BOLL (population standard deviation) / KDJ / ATR / ADX (+DI/-DI) / OBV / VWAP / ROC / daily returns / historical volatility / maximum drawdown and drawdown series; all pure functions, returning None (never 0) when the window contains missing values or insufficient data; formulas and initialization conventions are in `docs/quant-methods.md`
- **Five factors** (`core/factors.py`): trend / momentum / volume / fund flow / risk, `S=Σ(w_i×Z_i)`; equal weights initially, missing factors are not scored and weights are split evenly among available factors, Z-scores are computed over the recent window and winsorized at ±3; outputs each factor's raw value/formula/source/period/direction/missing-value handling/normalization/coverage, plus factor correlations and high-correlation warnings (to avoid double counting); **dynamic weights are not enabled and may only be adjusted after historical validation**
- **Market regime** (`core/regime.py`): interpretable rules using MA20/MA60, ADX14, +DI/-DI, HV20, and ATR% to identify uptrend / downtrend / ranging market / high-volatility market (fewer than 60 bars = insufficient data); no machine learning
- **Historical backtest engine** (`backtest/`, Stage 4): daily bars, single instrument, long only; signal at day-T close, execution at the T+1 trading day's open; supports configurable commission/stamp duty/transfer fee (by asset type and effective date), slippage, whole lots, insufficient funds, volume participation rate, T+1, limit-up/limit-down and suspension constraints; supports time-series splits and walk-forward out-of-sample validation (training-segment warm-up, validation-segment parameter selection, test folds never participate), and generates a fixed 14-section backtest report; see `docs/quant-backtest.md` and `docs/BACKTEST_GUIDE.md`
- **Ledger review**: every run automatically registers its judgment (leaning + conditions + rule details + reference price + settlement date + market regime at decision time); `review` settles at the settlement-date close when due, and missing prices stay `open/data_missing` awaiting backfill; the six-state results are compatible with legacy Chinese ledgers and feed `calibrate` backtesting; **the ledger is stored only in local SQLite and is not distributed with the repository**
- **Data persistence**: candlesticks / daily full-market snapshots / order books / board daily bars / board constituents / concept tags / events / screener records are stored in SQLite (`data/market.db`, created automatically on first run)

## Architecture

```text
User command / local browser / local scheduled entry (no timer installed by default)
                    │
        ┌───────────┼────────────────┐
        ▼           ▼                ▼
     desk.py CLI  web/server.py   automation/runner.py
        └───────────┼────────────────┘
                    ▼
       core.compose collection assembly + deterministic rule engine
       core/indicators · factors · regime · analysis · screen · events · calibrate
                    │
        ┌───────────┼──────────────────────┐
        ▼           ▼                      ▼
  common/http → data/ data layer      backtest/ backtesting & out-of-sample validation
  Eastmoney/Tencent/Sina  normalization·quality·storage   ai/ optional, evidence-bound
        │           │                      │
        │           ▼                      ├── render/ charts → docx
        │      data/market.db              └── automation/ state store data/automation.db
```

- **Entry layer**: `desk.py` provides research, facts, backtest, AI, web, automation and other subcommands; `web/` is the local-only research desk; `automation/` provides rehearsable scheduled tasks and a backtest queue, off by default.
- **Core analysis layer**: `core/compose.py` chains data assembly and rule judgments; indicators, factors, market regime, board relative strength, screener, events, and calibration are all testable deterministic modules. Indicator formulas, scoring bases, and evidence boundaries are in `docs/quant-methods.md` and `docs/quant-calibration.md`.
- **Data layer**: `common/http.py` provides retries/circuit breaking/rate limiting/budgets; `data/` handles the multi-source gateway, field normalization, quality scoring, and SQLite storage and migration. The market database is `data/market.db`; automation state is stored separately in `data/automation.db`.
- **Backtest and validation layer**: `backtest/` contains the strategy protocol, next-open execution, fees, portfolio, performance metrics, out-of-sample splits, and the backtest report; AI, web, and automation never reimplement its formulas.
- **Output and isolation**: `render/` generates charts with Pillow and writes Word reports; AI is only an optional assistant and must pass evidence back-checking; automation notifications write only to the local outbox by default, with no trading capability.

See `docs/ARCHITECTURE.md` (module responsibilities and data flow) and `docs/DATA_DICTIONARY.md` (database tables, config keys, and field conventions).

## Requirements

- **Python**: 3.10 or above; the local verification environment is 3.12, and CI covers 3.10 / 3.11 / 3.12.
- **Third-party dependencies**: only `python-docx>=1.1` and `Pillow>=10.0` (see `requirements.txt`); no pytest, database service, or front-end build chain.
- **Operating systems**: macOS / Windows / Linux; Chinese text in charts depends on system fonts, falling back to Pillow's default font when missing.
- **Optional capabilities**: PDF export requires a local LibreOffice/WPS or an external conversion tool; external AI requires explicitly configured `STOCK_AI_*` environment variables; live market data requires network access to the public endpoints.
- **Local safety boundary**: the web interface listens only on `127.0.0.1`/`localhost`; notifications write only to the local database by default; there is no real trading interface or order-placement capability of any kind.

## Installation

```bash
# 1. Dependencies: Python 3.10+ (development environment 3.12), only two third-party libraries
pip install -r requirements.txt

# 2. Create the local config (the repository contains no personal config; copy before first launch)
cp config.example.json config.json
# Edit config.json's watchlist / portfolio / theme_board_map as needed
```

The first run creates local data and artifacts under `data/`, `reports/`, `logs/` and similar directories as needed; the repository contains no personal config, secrets, or databases.

## Usage

```bash
# 1. On first use, archive a full-market snapshot (~10 minutes, needs network; afterwards once daily after the close)
python3 desk.py archive

# 2. Generate a research report (docx output to reports/)
python3 desk.py run --target etf:159801 --depth standard --horizon 5 [--budget 30]
python3 desk.py run --target market --depth deep
python3 desk.py run --target sector:网络安全 --depth deep
python3 desk.py run --target theme:量子科技 --depth deep

# 3. Structured data (for external-tool integration, unified v2 contract)
python3 desk.py facts --target sector:网络安全 --depth standard --pretty

# 4. Screener (budget 2000, main-board access, top 8)
python3 desk.py screen --sector 网络安全 --budget 2000 --boards main --topn 8 --csv out.csv

# 5. Event store
python3 desk.py event add --ts "2026-12-03 09:00" --title "AI 密码学事件" --themes "网络安全,量子科技" --polarity 1
python3 desk.py event list --date 2026-12-03
python3 desk.py event from-news --file news.json --index 0 --themes "网络安全" --polarity -1

# 6. Rule calibration (run review to settle first; --apply writes only rule weights with n>=8)
python3 desk.py review
python3 desk.py calibrate --apply

# 7. Cross-asset comparison / ledger settlement / data probing
python3 desk.py cross --json
python3 desk.py review
python3 desk.py probe --target etf:159801

# 8. News injection (automatic calls off by default; optional override)
python3 desk.py run --target stock:600584 --news /tmp/news.json   # Specify a newsfeed/1 file (- for stdin)
python3 desk.py run --target stock:600584 --no-news               # Fully disable

# 9. Stage 4 historical backtest (add --no-fetch when candlesticks already exist locally)
python3 desk.py backtest --target etf:510300 --n 500 \
  --strategy ma_cross --fast 5 --slow 20 \
  --validation walk_forward --train-size 120 --test-size 20 --validation-size 20 \
  --out reports/回测-510300.docx

# 10. Stage 6 AI assistant (offline by default; external AI enabled only via environment variables)
python3 desk.py facts --target stock:600519 --depth standard --no-news --out reports/facts-600519.json
python3 desk.py ai --facts reports/facts-600519.json --news reports/news.json \
  --out reports/AI-600519.md --json-out reports/AI-600519.json
# Optional external AI: export STOCK_AI_API_KEY=... STOCK_AI_BASE_URL=https://example.invalid/v1 STOCK_AI_MODEL=...
python3 desk.py ai --facts reports/facts-600519.json --provider env --out reports/AI-600519.md

# 11. Stage 7 local visual research desk (local access only; Ctrl+C to stop)
python3 desk.py web --port 8765
# Open http://127.0.0.1:8765/ in your browser

# 12. Stage 8 automation (all off by default; preview before executing)
python3 desk.py automate list
python3 desk.py automate tick --dry-run --now "2026-12-16 16:30"
python3 desk.py automate run market_update --run-key 2026-12-16
python3 desk.py automate backtest submit --target etf:510300 --n 500
python3 desk.py automate cron-template --platform all   # Prints templates only, never auto-installs

# 13. Unified offline tests (158 existing tests in eight suites + 38 layered tests = 196, no pytest needed)
python3 tests/run_all.py
```

PDF delivery: after generating the docx, export PDF with LibreOffice (`soffice --headless --convert-to pdf`) or WPS.

## Local Visual Research Desk (Stage 7)

`desk.py web` starts a local research interface listening only on `127.0.0.1` (default port 8765; `--host` accepts only `127.0.0.1`/`localhost`):

- **10 views**: market overview, stock search, stock analysis, technical-indicator charts, multi-factor scores, market environment, watchlist, holdings analysis, strategy backtesting, historical reports.
- **Unified analysis chain**: page analysis requests call `core.compose.collect`, `core.indicators`, the existing `factors`/`regime` outputs, and the `backtest` engine directly; the web layer does not reimplement indicator, factor, rule, or backtest formulas, and does not modify rule scores.
- **Write boundary**: the service does not call `run`/the ledger/calibration; the analysis chain still reads or refreshes local data per the existing data-layer cache policy; watchlist and holdings edits write only `config.json`; it does not call AI/news external tools.
- **No new dependencies**: Python standard-library `http.server`, vanilla HTML/CSS/JS, and browser Canvas charting; no Streamlit/Plotly/front-end build chain.
- **Local safety boundary**: loopback-only listening, static-file allowlist, report-download path validation, CSP and HTML escaping; single-user, no login, no TLS — do not expose it to the public internet through a reverse proxy.
- **Quick verification**: `tests/test_web.py` covers config writes, unified analysis calls, the backtest endpoint, report-path safety, and HTTP routing; full details in `docs/quant-web.md`.

## Automation and Monitoring (Stage 8)

`desk.py automate` provides a local, off-by-default scheduled-task framework; state is stored separately in `data/automation.db` without modifying the market database schema:

- **Six task types**: `market_update` (force-refresh index and watchlist candlesticks after the close), `watchlist_analysis` (analyze the watchlist and persist JSON/index), `data_health` (gateway probes and data freshness), `anomaly_alert` (anomalies into the local outbox, deduplicated by record), `report_generation` (read the analysis index and generate docx + Markdown), `backtest_dispatch` (run the local backtest queue).
- **Reliable execution**: deduplication by `run_key`, task mutex locks, 2 failure retries by default (30-second backoff), every run's status and summary stored, line-by-line append logging to `logs/automation/`; supports `--dry-run`, `--force`, and `--retry-failed`.
- **Local notifications**: `notify.mode` supports only `dry_run`; anomalies and health issues are written to the local `outbox` table; no email/IM/webhook is sent, and configuring any other mode errors explicitly.
- **Backtest queue**: `automate backtest submit/list/run/cancel` validates and normalizes parameters, deduplicates by fingerprint, and invokes the existing `desk.py backtest` via subprocess; no jobs are submitted over the network.
- **Timer boundary**: `automate cron-template` only prints crontab / launchd templates; the program never installs system timers; confirm the config manually and install it yourself before enabling. Under the default config, both the master switch and all six tasks are off.
- **No trading**: Stage 8 contains no trading interface or order-placement logic of any kind.

## CLI Reference

| Command | Purpose |
| --- | --- |
| `desk.py archive` | Archive a full-market snapshot (first run / daily after the close) |
| `desk.py run --target T --depth D [--horizon N] [--budget S] [--news F \| --no-news] [--out DIR]` | Generate a research-report docx (default `reports/`) |
| `desk.py facts --target T --depth D [--pretty] [--out FILE]` | Output structured facts JSON (same collection/assembly chain) |
| `desk.py probe --target T` | Raw data probing (troubleshoot data sources/fields) |
| `desk.py screen --sector S --budget B [--boards main,chinext,star,bse] [--topn N] [--json] [--csv FILE] [--report FILE.docx]` | Screener |
| `desk.py event add\|list\|from-news ...` | Event store: register/query/import from news |
| `desk.py calibrate [--apply] [--as-of DATE] [--min-ts TS] [--json]` | Six-state rule calibration, Bayesian shrinkage, and suggested weights; `--apply` writes only applicable rules with n>=8 |
| `desk.py review [--target T] [--as-of DATE] [--refresh]` | Settle due ledger entries at the settlement-date close; missing prices stay pending backfill, local-only by default |
| `desk.py cross [--pair ...] [--json]` | Cross-asset comparison |
| `desk.py backtest --target T [--strategy ma_cross\|buy_hold] [--fast N] [--slow N] [--validation none\|time_series\|walk_forward] [--out FILE]` | Stage 4 historical backtest, out-of-sample validation, and backtest report (tradable `etf:`/`stock:` targets only) |
| `desk.py ai --facts FILE [--news FILE] [--announcements FILE] [--financials FILE] [--profile FILE] [--provider offline\|env] [--out FILE] [--json-out FILE]` | Stage 6 optional AI assistant report; offline by default, reads input JSON only, never writes the market database or generates buy/sell instructions |
| `desk.py web [--host 127.0.0.1\|localhost] [--port 8765]` | Stage 7 local visual research desk; local access only, analysis uniformly calls existing core modules |
| `desk.py automate list \| tick [--dry-run] \| run TASK [--run-key K] [--force] [--retry-failed] \| history \| outbox \| cron-template [--platform cron\|launchd\|all]` | Stage 8 task listing/due execution/single-task execution/history/local outbox/timer templates (never auto-installed) |
| `desk.py automate backtest submit \| list \| run \| cancel ...` | Stage 8 local backtest job queue: parameter validation, fingerprint deduplication, subprocess execution, result recording |

`--target` values: `etf:<code>`, `stock:<code>`, `idx:<sh000001>`, `market`, `sector:<name>`, `theme:<name>`, `portfolio`, `compare:<typ>:<code>`; `--depth` values: `quick|standard|deep`.

## Directory Structure

```
.
├── desk.py                 # CLI entry point
├── VERSION                 # Version number (2.0.0)
├── CHANGELOG.md            # Version changelog
├── config.example.json     # Config template (copy to config.json to use)
├── requirements.txt        # python-docx / Pillow
├── common/                 # Shared HTTP layer (retries/circuit breaking/rate limiting/encoding handling)
├── data/                   # Data layer (new in Stage 2)
│   ├── providers/          # Data-source adapters (eastmoney/tencent/sina/util) and the gateway
│   ├── normalization.py    # Field/price-adjustment/date unification and missing-value handling
│   ├── database.py         # SQLite schema/migration/connections/cache
│   ├── repository.py       # Candlestick/order-book/snapshot I/O, quality reports and fetch traces
│   └── quality.py          # Data-quality checks and 0–100 scoring
├── core/
│   ├── webutil.py          # Eastmoney endpoint wrapper (mirror hosts/retries)
│   ├── sources.py          # Data-source adapters (quotes/candlesticks/fund flows/limit-up-down/announcements/boards/constituents/external/NAV)
│   ├── store.py            # SQLite storage layer (migration/cache/metadata)
│   ├── data.py             # Persistence/reads/ledger
│   ├── indicators.py       # Technical indicators and statistics (MA/EMA/MACD/RSI/BOLL/KDJ/ATR/ADX/OBV/VWAP/ROC/HV/drawdown)
│   ├── factors.py          # Five factors (trend/momentum/volume/fund flow/risk, equal-weight Z-scores)
│   ├── regime.py           # Market-regime detection (interpretable rules)
│   ├── analysis.py         # Market temperature/board RS/historical statistics
│   ├── compose.py          # Orchestration: facts assembly + rule engine judge/judge_market/judge_sector
│   ├── screen.py           # Screener
│   ├── events.py           # Event layer
│   ├── newsclient.py       # Optional external news CLI client (newsfeed/1, degrades on failure)
│   ├── quality.py          # Basis markers/unit checks/turnover scaling
│   ├── calibrate.py        # Rule backtesting and low-sample shrinkage
│   └── cross.py            # Cross-asset comparison
├── backtest/               # Historical backtest engine (Stage 4)
│   ├── engine.py           # Candlestick cleaning, backtest main loop, benchmark alignment, run_backtest
│   ├── strategy.py         # Strategy protocol and buy_hold / ma_cross examples
│   ├── portfolio.py        # Cash, positions, T+1 freezing, closing records
│   ├── execution.py        # Next-open execution, whole lots/funds/limit-up-down/suspension/liquidity
│   ├── costs.py            # Commission/stamp duty/transfer fee (configurable by asset and effective date)
│   ├── metrics.py          # Returns, annualized, Sharpe, drawdown, win rate, profit factor, turnover, excess
│   ├── validation.py       # Time-series/walk-forward splits and train+validation parameter selection
│   └── report.py           # Backtest report docx
├── ai/                     # Optional AI research assistant (Stage 6)
│   ├── evidence.py         # Evidence set, quote back-checking, claims validation, safe degradation
│   ├── provider.py         # STOCK_AI_* environment variables and a minimal OpenAI-compatible client
│   ├── prompts.py          # System guardrails and news/announcement/report prompts
│   ├── news_analyzer.py    # Extractive news summarization and event classification
│   ├── announcement_analyzer.py  # Announcement analysis, financial-indicator extraction/structuring
│   └── report_assistant.py # Layered facts report and writing-assistance drafts
├── web/                    # Local visual research desk (Stage 7)
│   ├── service.py          # JSON service over the unified analysis chain and config.json watchlist/holdings I/O
│   ├── server.py           # Standard-library HTTP service, routing, static assets and report downloads
│   └── static/             # index.html / style.css / app.js (vanilla JS + Canvas)
├── automation/             # Automation and monitoring (Stage 8, off by default)
│   ├── config.py           # Default config, deep merge, path resolution and safe filenames
│   ├── schedule.py         # Time parsing, due checks, run keys, cron/launchd templates
│   ├── store.py            # Independent state store: runs / locks / outbox / backtest_jobs
│   ├── notify.py           # Local notification outbox (dry_run)
│   ├── runner.py           # Executor: claiming, retries, logging, mutex and tick
│   ├── tasks.py            # Six built-in tasks
│   └── backtest_jobs.py    # Backtest parameter validation, enqueue deduplication and queue execution
├── render/
│   ├── charts.py           # Pillow charts (candlesticks/distribution/gauge/bars/columns/multi-series lines)
│   └── docx_builder.py     # docx rendering
├── scripts/                # Helper scripts (warm-up/board snapshots)
├── tests/                  # Eight existing suites (158 tests) + layered tests (unit 20 / integration 2 / regression 10 / backtest 6); unified entry point run_all.py
├── docs/                   # Architecture, data dictionary, backtest/validation guides, development notes, stage notes, testing, audit and freeze plan
├── data/                   # Local SQLite (.gitignore; auto-created on first run; automation state data/automation.db)
├── logs/                   # Automation task logs (.gitignore)
└── reports/                # Research reports and automation artifacts output (.gitignore)
```

## Configuration (`config.json`)

- `watchlist.etf` / `watchlist.stock`: watch pool; elements are `{code, name, theme}`; `theme` is used for news query terms and board mapping
- `watchlist.compare`: comparison groups, e.g. `{"etf:510300": ["510500"]}`
- `portfolio`: holdings list `[{code, name, cost, shares, note}]` (used for the `portfolio` target look-through and ledger review)
- `news`: external news CLI config (default `enabled=false`); `cli` is the executable script path, which must support `newsfeed/1` JSON output
- `theme_board_map`: theme name → list of Eastmoney board codes (used by the report's theme-board relative strength)
- `rule_weights`: applicable rule weights written by `calibrate --apply` (only rules with n>=8; low-sample rules are never auto-written); can be adjusted manually
- `horizon_default` / `depth_default`: default horizon and depth
- `automation`: Stage 8 automation config, default `enabled=false` with all six tasks off; `state_db`/`log_dir`/`out_dir`, `retries`, `retry_backoff_seconds`, `lock_ttl_seconds`, `backtest_timeout_seconds`, `notify` (`dry_run` only) and `tasks.*` `at`/`days`/`interval_minutes`/`limit` etc. are all adjustable; missing keys in legacy configs are auto-filled with defaults

## Data Sources and Compliance Statement

- Market/fund-flow/announcement data comes from the **public web endpoints** of Eastmoney, Tencent, and Sina (not official APIs) and may change, be rate-limited, or break at any time; the tool has built-in degradation and explicit errors but does not guarantee timeliness or accuracy.
- Tokens appearing in the code are public Eastmoney web-page fields (not personal credentials); the repository contains no personal secrets, account credentials, holdings, or local databases.
- This project is **for learning and research use only and does not constitute investment advice of any kind**. Trade at your own risk.
- Please comply with the data providers' terms of use, keep request rates in check, and do not use it for commercial redistribution or large-scale scraping.

## Testing

The unified entry point is recommended (no pytest dependency, no network needed):

```bash
python3 tests/run_all.py
```

- **158 existing Stage 1–8 tests**: `test_v2.py` (21), `test_data_layer.py` (15), `test_indicators_v3.py` (32), `test_backtest.py` (26), `test_calibration_v5.py` (19), `test_ai_assist.py` (16), `test_web.py` (12), `test_automation.py` (17). The unified entry point runs each suite in an independent subprocess, preserving its original assertions and output format.
- **32 Stage 9 layered tests** (standard-library `unittest`): `tests/unit` (14, analysis/events/config), `tests/integration` (2, temporary SQLite → collect → docx), `tests/regression` (10, targets/CLI, charts, docx numbering), `tests/backtest` (6, metrics/candlestick cleaning/fee config).
- **6 Stage 10 documentation and version checks**: `tests/unit/test_docs.py` checks the eight designated documents (README, CHANGELOG, and 6 docs files), the README's nine content items and document index, minimum document content, `VERSION` consistency with `CHANGELOG.md`/the web service version, and core terminology in the architecture/data dictionary.
- **Isolation principles**: `tests/_bootstrap.py` and `tests/run_all.py` force `config.example.json` via `STOCK_CONFIG`, avoiding reads/writes of the developer's local config; integration tests use a temporary database and a mock gateway, never access market endpoints, send notifications, or install timers.
- **196 tests in total**. `.github/workflows/ci.yml` installs dependencies on the Python 3.10 / 3.11 / 3.12 matrix, runs the `compileall` syntax check first, then explicitly runs the documentation/version checks and the unified entry point (without accessing market endpoints). Tests do not require network access; generating research and backtest reports requires network access or an existing local data cache.

## Known Limitations

- Eastmoney endpoints are occasionally rate-limited (empty responses/disconnects, sometimes lasting tens of minutes): when quotes/candlesticks/boards/limit-up-limit-down pools fail, it automatically degrades to Tencent endpoints; fund flows have no alternative source, and the report omits that section when missing
- Fast failure on connection-level errors: after 2 consecutive failures on the same host it switches to a mirror host and degrades; Eastmoney applies "per-path blocking": when the order book and fund flows are disconnected, other endpoints still work
- Full-market snapshots are available only from Eastmoney (explicit error after one retry on failure, `archive` exit code 2); board quotes are also Eastmoney-only, and failures appear in the report's "Data Quality and Sources" section and errors
- Board lists and constituents depend on Eastmoney (`sector:`/`theme:`/`screen` need to wait for recovery or cache board data via `archive` first)
- Full-market snapshots are intraday values: broad-market report turnover is scaled to a full-day basis by elapsed trading minutes (noted in the report); historical snapshots cannot be backfilled
- The ledger settlement date is the h-th trading day after creation (index calendar preferred, otherwise weekends are skipped); entries are not settled before they are due; when the settlement-date close is missing at maturity, entries stay `open/data_missing` and can be retried; `review` does not use live prices — backfilling candlesticks requires explicitly adding `--refresh`
- The rule engine is deterministic threshold rules and does not replace fundamental research; `calibrate` results come only from this tool's own ledger samples — n<8 results are only flagged and shrunk, never auto-applied; currently only board/theme `judge_sector` produces rule details, and rule-level calibration for other targets is not covered
- The five factors are currently equal-weight Z-score rule scoring without dynamic weights; correlations are only flagged, never auto-merged or deduplicated, and the fund-flow factor's sample is short due to its 10-day window
- Standard depth fetches only 60 target candlesticks: trend/risk factors need 60 bars of warm-up plus 20 Z samples, so at standard depth usually only momentum/volume can be scored (2/5 coverage); `deep` depth (120 bars) is needed to cover trend/risk; missing factors split weights evenly among available ones and are explicitly flagged — raising the standard-depth history length could be considered later
- Market regime uses threshold rules rather than machine learning, and thresholds have not been calibrated on large samples; the "share of up moves" in conclusions is only a historical sample frequency, scores are not future-return probabilities, and no success probability is output without calibration
- Backtesting is a daily-bar, single-instrument, long-only approximation: limit-up/limit-down is judged by the open price, suspensions are approximated by missing bars/zero volume; it does not simulate intraday limit breaks, queuing, order-book depth, impact costs, margin trading/short selling; it relies on forward-adjusted prices and does not reconstruct dividends/bonus issues, rights issues, ST status changes, suspension/resumption, or regime switches event by event
- Backtest fees cover dates after 2015-01-01 by default; earlier dates or a broker's actual rates must be provided explicitly via `--fee-config`; default commission is 0.025% with a CNY 5 minimum, stamp duty and transfer fees switch by historical effective ranges, and T+1/whole lots/volume participation are all daily-bar approximations
- Time-series / walk-forward out-of-sample validation reduces parameter leakage and overfitting, but sample sizes are limited and no statistical-significance or multiple-testing correction is performed; backtest returns are not future-return probabilities and do not constitute an investment guarantee
- The backtest CLI refreshes candlesticks/benchmarks over the network by default; network failures warn explicitly and try to fall back to the local cache; for offline reproduction use `--no-fetch` and ensure the Stage 2 local database contains the required range
- The AI assistant is offline by default; external AI is called only when `STOCK_AI_*` environment variables and `--provider env` are explicitly set; no real model service was configured in local testing, and the external provider path was verified only through test doubles for its safety shell and degradation, which says nothing about any specific model's actual quality
- AI summarization/event classification/financial-indicator extraction are offline rule and regex heuristics that may miss or misclassify; they process input text only, do not auto-fetch complete announcements, and do not perform accounting-grade unit/period verification — output must be reviewed manually
- AI output passes only the "quotes can be back-checked verbatim in the input evidence" check, which cannot prove the input evidence is true, complete, or non-misleading; `desk.py ai` is a standalone assistant report that does not modify the deterministic `run` report and does not write the market database, ledger, or rule scores
- The web research desk is a local single-user tool: no login/permissions, no TLS; the service may bind only to `127.0.0.1`/`localhost` — do not expose it to the public internet through a reverse proxy; the browser accesses same-origin resources only
- Web analysis reuses the existing `compose`/data-cache path, and even `quick` may refresh the cache per the Stage 2 data-layer policy, so the web desk is not an offline guarantee; the pages themselves do not call `run`/ledger settlement/calibration and add no market-database write logic
- Web stock search covers only `config.json`, local `quote`/`snapshot`/`kline` caches, and built-in indices — it is not a real-time full-market search; entering a 6-digit code goes straight to analysis
- Web technical-indicator charts show MA/RSI/MACD drawn with front-end Canvas (the API also returns BOLL series); there is no drag zoom, crosshair, or intraday chart; when quotes are insufficient/missing the chart breaks and shows gaps, never filling 0
- Web backtest walk-forward performs train+validation fold parameter selection only when `fast_grid`/`slow_grid` are filled in and parameter selection is checked; without grids it runs fixed-parameter rolling tests with explicit labeling, and insufficient samples return a clear error
- Chinese text in charts depends on system fonts (common macOS/Windows/Linux fonts are auto-detected; when missing it falls back to Pillow's default font, which may show boxes)
- Automation trading-day detection approximates Monday–Friday and does not recognize statutory holidays; running on holidays may fail or produce stale data due to no new data, so run history needs manual checking
- Automation is off by default and installs no system timers; `automate cron-template` only outputs templates — confirm the config manually and install crontab/launchd yourself
- The local notification outbox does not push proactively; Stage 8 supports only `dry_run`, real external notifications are not enabled, and configuring other modes errors explicitly
- `watchlist_analysis` reuses the existing `compose.collect` and may access public market endpoints at higher depths; `report_generation` depends on an existing analysis index; `data_health` freshness is based on the maximum `idx:sh000001` candlestick date
- The backtest queue executes sequentially in a single process, with no distributed concurrency or resource quotas; the automation module contains no trading interface or order-placement logic
- Config isolation via `STOCK_CONFIG` is effective in the data layer and test chain, but `calibrate --apply` still writes back to the root `config.json`, and `core/newsclient` and the web default path also still read the root `config.json`; keep these entry points in mind when using a custom config path
- The `facts.data_quality` quality summary covers only the current run's time window (quality_reports/fetch_log written after `facts.meta.ts`) and does not include historical quality trends
- Section 3 of the backtest report always prints the statement "training/validation/test sets use strict chronological order", even with `--validation none`; whether out-of-sample validation was performed should be judged by the command parameters and JSON summary

## Risk Disclaimer

- **Not investment advice**: this project is a personal learning and research tool; all model conclusions, scores, research reports, and backtest results do not constitute investment advice, nor any promise or guarantee of future returns; trade at your own risk.
- **Data risk**: quotes, fund flows, announcements, and news come from third-party public endpoints and may be delayed, missing, rate-limited, basis-changed, or erroneous; built-in degradation and quality markers only reduce risk and cannot guarantee data is real-time or accurate.
- **Model and backtest risk**: rules, factors, market regime, AI summaries, and backtests are based on historical samples and limited assumptions, with risks of overfitting, survivorship bias, look-ahead bias, and being overturned by market-structure changes; "tests pass" and "backtest returns" do not mean a strategy is effective or will be profitable in the future.
- **Automation and AI risk**: automation is off by default and installs no system timers; local notifications are not sent externally proactively; AI output must pass evidence back-checking and manual review; under no circumstances does this tool contain a real trading interface or order-placement logic.
- **Security and compliance risk**: do not expose the local web interface to the public internet through a reverse proxy; the external script pointed to by `news.cli` has local user privileges, so assess its source yourself; comply with data providers' terms, keep request rates in check, and do not use it for commercial redistribution or large-scale scraping.

## Documentation

- `docs/ARCHITECTURE.md`: system layering, module responsibilities, key data flows, storage and extension boundaries
- `docs/DATA_DICTIONARY.md`: SQLite tables/fields, config keys, data objects and file-output conventions
- `docs/BACKTEST_GUIDE.md`: backtest commands/API, data and trading assumptions, fees, metrics, report interpretation and limitations
- `docs/STRATEGY_VALIDATION.md`: out-of-sample splits, walk-forward, parameter calibration, robustness checks and strategy promotion process
- `docs/DEVELOPMENT.md`: environment, running, testing, CI, config isolation, extension approaches and version release process
- `docs/PROJECT_AUDIT.md`: Stage 1 source-audit original record and Stage 10 review closure
- `docs/v2.0-冻结方案.md` (with PDF): v2.0 design bases, data structures and frozen decision records
- `docs/quant-methods.md`: technical-indicator formulas and initialization conventions, five-factor definitions/normalization/missing-value handling, market-regime rules, conclusion elements
- `docs/quant-backtest.md`: Stage 4 backtest timing and bias prevention, A-share trading constraints, fee effective rules, performance-metric formulas, out-of-sample/walk-forward, report and CLI, test coverage and known limitations
- `docs/quant-calibration.md`: Stage 5 ledger fields and lifecycle, settlement timing, six states, accuracy denominator, rule direction, Beta(4,4) shrinkage, application thresholds, legacy-data compatibility, tests and known limitations
- `docs/quant-ai.md`: Stage 6 AI assistant evidence model/quote verification, news and announcement classification, financial indicators, report layering, provider environment variables and degradation, CLI, tests and known limitations
- `docs/quant-web.md`: Stage 7 local research desk design choices, module structure, 10 views, JSON endpoints, unified analysis chain, config write boundaries, security headers, tests and known limitations
- `docs/quant-automation.md`: Stage 8 automation boundaries, module structure, six task types, retries/logging/duplicate-execution protection, backtest queue, CLI, config examples, timer installation policy, tests and known limitations
- `docs/testing.md`: Stage 9–10 test system (layered structure, unified entry point, config isolation, case coverage, defect regression, documentation and version checks, CI matrix and known test limitations)
- `CHANGELOG.md`: v2.0.0 upgrade record relative to v1.x and version changes

## Version and Changelog

- Current version: **v2.0.0** (2026-12-16); the machine-readable version number is in `VERSION`.
- See `CHANGELOG.md` for the change record; the suggested versioning approach: v1.x was maintained as the original version, v2.0 completed the major architecture and core-capability upgrade, and future new requirements go into v2.x/the next version with the changelog and this file updated in sync.

## License

MIT License (see [LICENSE](LICENSE)).
