# Market Support & Boundaries

## Strategy lab and BTC/USD

**Backtests → Strategy lab** loads 240 closed BTC-USD daily bars on entry. Report backtests still evaluate saved analyses. Lab results do not create trades, portfolio entries or exchange orders. Equities use the existing provider chain and exchange calendars for daily bars. In the lab, `BTC`, `XBT`, `BTC/USD` and `比特币` mean `BTC-USD` spot. No stablecoin conversion, leverage, derivatives or tokenized equities are implied.

| Public venue | ID | Maximum closed bars per request | Scope |
| --- | --- | ---: | --- |
| [Coinbase Exchange](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-candles) | `coinbase` | 300 | [Trade matches](https://docs.cdp.coinbase.com/exchange/websocket-feed/channels) invert maker side to aggressor side. Initial snapshots are ignored |
| [Kraken](https://docs.kraken.com/api-reference/market-data/get-ohlc-data) | `kraken` | 719 | Discards the last uncommitted bar. REST ticker time is unknown. [WebSocket v2](https://docs.kraken.com/exchange/api-reference/spot-websocket-v2/trade) carries trade timestamps |
| [Bitstamp](https://www.bitstamp.net/api/) | `bitstamp` | 1,000 | Excludes the current bar. Live trades have microsecond times, REST trade history has whole seconds |

All three support `1m / 5m / 15m / 1h / 1d` without trading credentials. Check local access, rate limits, licensing and redistribution terms before use. Public feeds may lag, fail or miss trades. `auto` tries eligible venues in table order and can retry on poor data quality. Check `source`, `fallback_from` and `quality`. A series never combines venues. Selecting a venue pins the request.

### Data contract

All paths below use `/api/v1/quant` and the existing Web session policy. See the server's `/docs` for schemas. Fields and query names use snake case.

| Path | Purpose |
| --- | --- |
| `GET /providers` and `GET /strategies` | Capabilities, supported intervals, bar limits and defaults |
| `GET /quote?symbol=BTC-USD&provider=bitstamp` | Price, top of book, volume window, event and fetch times. Fetch time never replaces an unknown source time |
| `GET /depth?symbol=BTC&provider=coinbase&levels=10&quantity=0.1` | Aggregated book, spread, midpoint, depth imbalance and simulated sweeps. 1–50 levels per side, quantity in BTC |
| `GET /bars?symbol=BTC-USD&interval=1h&limit=240` | Closed OHLCV and gap count. UTC, start inclusive and end exclusive. Volume in BTC or shares, unknown values remain null |
| `GET /news?symbol=BTC&limit=5` | Deduplicated headlines, timestamps, sources, links and topic tags. Default Yahoo Finance with [CoinDesk RSS](https://www.coindesk.com/coindesk-news/2021/09/17/coindesk-rss) fallback for Bitcoin. Only explicit `provider=configured` uses the configured search chain, which may incur charges |
| `POST /research` | Example request `{"symbol":"BTC-USD","provider":"auto","interval":"1h","limit":240,"plan":{"strategy":"walk_forward","costs":{"fee_bps":10,"slippage_bps":5}}}` |
| `POST /research/replay` | Submit `history` and `plan` from a study for offline reproduction. The caller is responsible for data authenticity |
| `POST /screen` | Example `{"symbols":["AAPL","MSFT","BTC-USD"],"target":"long"}`. Up to ten symbols ranked by holdout excess return. Exclusions include reasons. Trading calendars and dates can differ |
| `GET /trades?symbol=BTC&provider=auto&limit=300` | One venue, oldest first. Returns `ticks`, actual time `resolution` and requested count (1–1,000). The available sample can be smaller. |
| `GET /stream?symbol=BTC-USD&provider=auto&bucket_seconds=5` | SSE with 1, 5, 15 or 60 second buckets. Events include `session`, `tick`, `filtered`, `heartbeat`, `reconnecting` and `end` |
| `POST /replay` | Offline input `{"ticks":[{"symbol":"BTC-USD","source":"sample","trade_id":"1","event_time":"2025-01-01T00:00:00Z","price":100,"size":0.2,"side":"buy"}]}`. Up to 10,000 trades with an optional `plan`. Side is aggressor buy, sell or unknown. Optional bid and ask must be paired |

### Reproduce and compare

- BTC quantities display up to eight decimals. One satoshi appears as `0.00000001`. A smaller positive amount, such as a simulated residual, appears as `<0.00000001`. Sample data, metrics and API values retain their original precision.
- Choose **Track quote** to see the latest quote alongside the historical close. BTC stays on the study venue. Stocks use the real-time quote chain and disclose the actual source. Polling waits 30 seconds after each request, pauses when hidden and stops when disabled or switching instruments. Quotes over 60 seconds old or flagged by the source are stale. Missing market timestamps show the fetch time and unknown age. Quotes never affect signals, fills or the backtest. Tracking is disabled during historical replay.
- `price_adjustment` carries the provider's `forward`, `backward` or `unadjusted` basis. Spot prices are unadjusted. Legacy samples and undeclared equity data use `unknown`. The lab applies no further adjustments or cash flows for splits and dividends. Compare like bases. Missing volume stays null even when the provider supplies a numeric placeholder. A genuine zero stays zero. The lab rejects a window with provider-marked synthetic opens, highs or lows to avoid spurious fills and stops.
- Selecting a strategy in the comparison reuses the recorded bars and costs. Running a fresh study requests new data. Export a JSON sample containing only `history` and `plan`. Import that format (up to 2 MiB and 1,000 bars) to replay on the application server. Parameters remain editable. News, live books and tape are disabled until exit. Check calendars, time zones, adjustments, provenance, gaps and permissions for custom data.
- Batch screening uses the current strategy, windows, costs and history length with automatically selected daily feeds for up to ten symbols. Returns, excess, drawdown and Sharpe refer to each holdout. Compare dates before comparing results across stock and Bitcoin calendars. Selecting a row requests a fresh daily study for that symbol.
- The book panel requests ten visible levels per side at the selected venue. [Coinbase](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-book) returns aggregated Level 2 sizes. Do not multiply by order count. [Kraken](https://docs.kraken.com/api-reference/market-data/get-order-book) per-level update times do not establish an overall snapshot time. [Bitstamp](https://www.bitstamp.net/api/) supplies microseconds. The display flags snapshots over ten seconds old. Crossed, duplicate, unsorted and empty ladders are rejected. HTTP latency and venue updates affect freshness.
- Imbalance is visible bid size minus ask size divided by total size. A hypothetical buy consumes asks and a sell consumes bids. Impact is the absolute difference from the best same-side execution price in basis points. Insufficient depth returns covered quantity and shortfall without a full-size VWAP. These estimates exclude cancellations, latency and fees and are independent of historical or streaming simulation. Set `FeedSpec.depth=True` and implement `DepthFeed.book` to supply a single-venue `OrderBook`.

Implement `data_provider.market_feed.MarketFeed` and register a unique `FeedSpec` in `MarketFeedService` to add a feed. Clients select IDs, never arbitrary gateway URLs. Spot `source` must match the venue ID. Stock chains may name the actual upstream. History must echo `interval` and `requested` even when `bars` has fewer records. A mismatched series cannot win automatic selection. Raise `FeedUnavailable` for transport errors. Unsupported input or unverified gaps return 422. Exhausted sources return 503. Install `websockets` via `requirements.txt` and rebuild Docker or desktop distributions. No environment change is required.

### Historical trade replay

Choose **Replay trades** and **Fetch recent trades** to load up to 300 prints from the selected venue. Adjust latency, fees per side and slippage, then **Replay same sample**. Export `dsa-ticks.json` and import it for the same venue (up to 4 MiB) or send the file directly to `POST /replay`. Replay and live simulation are separate modes. The server verifies structure and instrument. Callers are responsible for the authenticity of imported data.

- [Coinbase](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-trades) maker sides are converted to aggressor sides. [Kraken](https://docs.kraken.com/api-reference/market-data/get-recent-trades) timestamps retain microseconds. [Bitstamp](https://www.bitstamp.net/api/) provides recent transactions over an hour at whole-second resolution. Numeric trade IDs order ties. No subsecond interpolation or latency inference. The snapshot is stale when the last trade is over 30 seconds old at retrieval. New adapters implement `TradeFeed.recent_trades` and set `FeedSpec.max_trades`.
- To replay via API, take `ticks` from `GET /trades` and submit `{"ticks":[...]}` with an optional `plan`. The `metrics` object reports net return, worst drawdown, volumes by side including unknown, prints with quotes, fees and slippage. Only accepted prints count. Without quotes, fills use later prints with adverse slippage. Actual spread and available volume at execution are unknown. Historical output carries no live order instructions.

### Research and execution conventions

- `trend` compares fast and slow averages. `breakout` uses the previous slow-window high and fast-window low. `reversion` enters two standard deviations below the mean and exits at the mean. `momentum` compares slow-window returns with realized noise. `walk_forward` selects by trailing 60-bar net return minus absolute drawdown every 20 bars. All start on the same date and require at least `max(20, slow) + 81` completed bars.
- Signal at close, fill at next open. Fractional units, fees and adverse slippage on both sides, 90% initial allocation per entry. Stops use the stop price or a worse opening gap. Intrabar stops are reported at the closing observation. Reentry after a stop requires a flat signal first. A zero-volume signal bar prevents entry at the next open without generating an artificial flat signal. The closing drawdown limit forces exit at the next open and halts entries. Final positions are marked to market without liquidation. Buy and hold invests all capital at the first tested open including entry costs.
- The final 25% (at least ten bars) restarts from cash. Rolling retraining uses only prior observations. Win rate counts closed trades. Volatility, Sharpe and Sortino require 30 days and 30 bars. Annualization uses zero risk-free rate, 252 periods for stocks and 365.25 days divided by the BTC interval. CAGR and Calmar require 365 days. Tail return averages the worst 5% of individual period returns.
- The separate tick account uses a 30-trade momentum and volume imbalance window by default. Simulated fills require a later trade at least 100 ms after the signal. Buys use ask and sells use bid if provided. Trade-only feeds cannot estimate true spread. Entries use at most 20% by default and are capped at six per minute. Rolling VWAP includes all accepted trades. Imbalance uses only volume with a known aggressor. A window without classified trades has no imbalance and cannot generate a new momentum entry. Drop recent duplicates, late and stale events. A gap over 30 seconds clears pending decisions and rolling statistics. Reconnect starts a new book with at most six connection attempts. Matching subscribers in one worker share the session. Display updates are sampled. Late subscribers receive the session or reconnect event with `joined: true`, without past fills. Each worker accepts 64 active subscriptions across up to 12 sets of parameters. A backlog above 128 messages ends that subscription with `end` and `slow_consumer`. Resubscribe and read the next session boundary.
- No simulation of taxes, board lots, price limits, T+1, queue priority, exchange acknowledgements or market impact. Stale histories suppress current targets. This is paper research. Simulated performance does not guarantee future results.

## A-share Stock and ETF Capital Flow

A-share ETFs currently lack capital-flow coverage. When the status is `not_supported`, decision diagnostics record that the instrument is unsupported and the capital-flow guard leaves the buy recommendation and score intact. For ordinary A-shares, if neither stock nor sector flow is available, an error from the primary source is marked `failed` and an empty result is marked `partial`. When the fundamental pipeline is disabled or no capital-flow provider is configured for a market that can support it (such as HK without Futu OpenD), diagnostics record `Capital flow source unsupported` and buy recommendations are still cautiously downgraded.

## US and Uncovered Offshore Markets (US / JP / KR / TW / AU)

Stock fundamentals in US, Japan, South Korea, Taiwan, and Australia currently lack a capital-flow provider. When capital flow is marked `not_supported`, the report's structured decision diagnostics record this limitation and the capital-flow guard leaves the buy recommendation and score intact. If a capital-flow request fails or returns missing data, the guard still downgrades buy recommendations that lack capital-flow confirmation.

## Japan / South Korea Stock Suffix-Only MVP (Issue #1718, Refs #1718)

Manual entry of Japan and South Korea stock symbols using Yahoo Finance suffixes flows into single-stock analysis, history persistence, and baseline report rendering. Web autocomplete includes a curated seed index covering major JP/KR names so users can search by suffix code, localized name, or common aliases.

Supported formats:

- Japan: `7203.T`, `6758.T`
- South Korea KOSPI: `005930.KS`
- South Korea KOSDAQ: `247540.KQ`

Constraints & boundaries:

- Entering bare codes searches the local/remote stock pool first; if bare codes like `005930` or `000660` match `005930.KS` / `000660.KS` in the registry, submission targets the matched market. Unmatched 6-digit bare codes still default to A-share semantics and remain a documented cross-market ambiguity boundary.
- JP/KR suffix recognition is centralized in the shared market-code utility so fetcher routing, prompt market semantics, trading calendars, and registry bare-code resolution stay consistent.
- JP/KR daily K-lines and basic live/near-live quotes use only `YfinanceFetcher`, bypassing A-share-only sources (`AkShare`, `Tushare`, `Efinance`, `Pytdx`, `Baostock`). Quotes attach quality metadata including `market`, `currency`, `data_quality`, and `missing_fields` where available.
- Fundamentals reuse the existing lightweight offshore yfinance path; A-share-only capabilities such as capital flow, Dragon-Tiger List, and sector boards degrade as `not_supported`, while offshore fundamental context preserves `provider`, `as_of`, `data_quality`, and missing-block annotations.
- Report prompts adapt JP/KR market rules so A-share price-limit bands, Northbound flow, Dragon-Tiger List, or margin-financing concepts are not applied.
- Trading calendars register `jp: XTKS / Asia/Tokyo` and `kr: XKRX / Asia/Seoul`. Regular market-phase detection covers pre-market, intraday, lunch break, 15:25–15:30 closing auction, post-market, and non-trading days for JP, and pre-market, intraday, 15:20–15:30 closing auction, post-market, and non-trading days for KR. Existing fail-open/fail-closed behavior applies if `exchange-calendars` lacks a given calendar.

Compatibility & rollback notes (for configuration/API stability checks):

- `#1815` only adds optional metadata fields (`market`, `currency`, `data_quality`, `missing_fields`, `provider`) in `yfinance` quote/fundamental contexts without changing LLM provider/model/base URL semantics, config schemas, runtime env vars, DB columns, serialized cache keys, or wire versions.
- No provider, model, or base URL routing/cleanup/migration branches are modified; saved configurations stay intact and rolling back reverts cleanly.
- External market calls stay confined to `yfinance` (`Ticker` / `history` / `fast_info`) with existing fallback behavior; `YFINANCE_PRIORITY` is the only affected config key. Main JP/KR benchmark indices on Yahoo Finance:
  - Nikkei 225: `^N225` (<https://finance.yahoo.com/quote/%5EN225/>)
  - TOPIX: `^TOPX` (<https://finance.yahoo.com/quote/%5ETOPX/>)
  - KOSPI: `^KS11` (<https://finance.yahoo.com/quote/%5EKS11/>)
  - KOSDAQ: `^KQ11` (<https://finance.yahoo.com/quote/%5EKQ11/>)
  - Dependency floor: `yfinance>=0.2.0` in `requirements.txt`; offline regression coverage resides in `tests/test_yfinance_jp_kr_indices.py` and `tests/test_yfinance_hk_indices.py`.
- `MARKET_REVIEW_REGION` preserves valid comma-separated subsets (such as `cn,us`) and keeps `both` covering all supported markets; invalid or empty values fall back to `cn` without overwriting saved configs.
- Runtime behavior: JP/KR indices fetch fail-open per index so a single failure never blocks other indices or markets; if both markets return empty/unavailable primary index data, the pipeline falls back gracefully using remaining markets.
- Compatibility verification: contexts pass optional fields downstream via existing `getattr`/optional contracts with no migration scripts.
- Rollback path: if metadata fields cause downstream issues, callers can ignore them and run standard market detection/display, or revert `jp`/`kr` `MarketSymbol` and routing extensions.

Explicit non-goals:

- No real-time quote SLA; Yahoo Finance feeds can lag or omit fields.
- No full fundamentals, sector/industry rankings, market breadth, or advancers/decliners counts. JP/KR market review v1 delivers primary indices, news clues, and template/LLM commentary only.
- No full JP/KR stock universe promise; autocomplete relies on the bundled seed list (~30 major symbols each), while unmatched tickers can always be typed directly with their suffix.
- No complete JPY/KRW FX conversion, cost-basis, or valuation rollup in Portfolio yet; market enums are permitted solely to avoid rejecting JP/KR records.

Rollback: Remove `jp`/`kr` market detection, trading calendar registration, YFinance routing extensions, Web/API market enum allowances, and `scripts/stock_index_seeds/` JP/KR seeds along with these capability notes.

## Japan / South Korea Market Review v1 (Issue #1815 Phase 2)

`MARKET_REVIEW_REGION` now supports `jp` and `kr` inside multi-market reviews; `both` currently expands in order `cn,hk,us,jp,kr,tw,au` (including Taiwan and Australia ASX `au` below; see [Australian ASX Market Support](asx_support.md)).

Supported scope:

- `jp`: fetches Nikkei 225 (`^N225`) and TOPIX (`^TOPX`) via Yahoo Finance:
  - `^N225`: <https://finance.yahoo.com/quote/%5EN225/>
  - `^TOPX`: <https://finance.yahoo.com/quote/%5ETOPX/>
- `kr`: fetches KOSPI (`^KS11`) and KOSDAQ (`^KQ11`) via Yahoo Finance:
  - `^KS11`: <https://finance.yahoo.com/quote/%5EKS11/>
  - `^KQ11`: <https://finance.yahoo.com/quote/%5EKQ11/>
- In Web Settings, `MARKET_REVIEW_REGION` accepts comma-separated subsets (e.g., `cn,jp`, `cn,us,jp,kr`). Trading-day filters check `XTKS / Asia/Tokyo` and `XKRX / Asia/Seoul` when expanding `both`.
- Review strategies, search keywords, prompt market guidance, and bilingual notification titles use dedicated JP/KR profiles.

Compatibility & verification criteria:

- Live data availability follows Yahoo Finance quote contracts; offline test coverage lives in `tests/test_yfinance_jp_kr_indices.py`, `tests/test_yfinance_hk_indices.py`, and `tests/test_trading_calendar.py`. For optional live checks:

```bash
python - <<'PY'
from yfinance import Ticker
for symbol in ("^N225", "^TOPX", "^KS11", "^KQ11"):
    data = Ticker(symbol).history(period="5d")
    print(symbol, "rows", len(data))
PY
```

Boundaries:

- JP/KR market review v1 omits up/down counts, limit-up/down counts, sector rankings, and capital-flow totals; `breadth` only appears when breadth data exists.
- Single index failures skip fail-open without blocking remaining indices or markets.
- Missing exchange calendars preserve existing fail-open/fail-closed behavior.

Rollback: Remove `jp` / `kr` from `MARKET_REVIEW_REGION` allowed values, Web settings options, `MarketProfile`/`MarketStrategy`, `_MARKET_REVIEW_MARKETS`, and this document.

## Taiwan Stock Support (Suffix-Only, Issue #1772 / #1777)

Manual entry of Taiwan stocks with Yahoo Finance suffixes integrates into single-stock analysis, history storage, report rendering, `DecisionSignal`, Portfolio, and Intelligence pipelines. TWSE listings use `.TW` and TPEx (OTC) listings use `.TWO`; both normalize under the unified `tw` market tag.

The Taiwan pipeline has promoted from early MVP to first-class single-stock analysis: market classification, routing, trading calendar/phase detection, YFinance bars and quotes, primary indices, service/API/Web market enums, TWD currency labeling, the Three Institutional Investors flow block, and LLM prompt injection are all wired. Remaining boundaries: Taiwan seed/autocomplete coverage, Market Light traffic-light alerts, and full Taiwan breadth/sector leaderboards are not yet included.

Supported formats:

- TWSE: `2330.TW`, `0050.TW`
- TPEx (OTC): `6488.TWO`, `5483.TWO`
- Base tickers use 4–6 digits (4 digits for equities, up to 6 digits for ETFs/others such as `00878.TW`, `006208.TW`), wider than `.T` (4–5 chars).

Constraints & boundaries:

- **Strictly suffix-only**: bare codes such as `2330` or `00878` do not trigger Taiwan routing (`detect_market` / `get_market_for_stock` require explicit `.TW` or `.TWO` suffixes). Full seed autocomplete is not bundled; enter explicit suffix codes directly.
- Daily K-lines and basic quotes use `YfinanceFetcher` exclusively without trying A-share fetchers.
- Fundamentals reuse the lightweight offshore yfinance path; the `institution` block enriches reports with Taiwan Three Institutional Investors data, while A-share capital flow/board capabilities degrade as `not_supported`.
- Prompts incorporate Taiwan market semantics (TWD, Three Institutional Investors, TWSE/TPEx ±10% daily limits) and institutional net buy/sell context without A-share concepts.
- Trading calendar registers `tw: XTAI / Asia/Taipei`. TWSE trades continuously 09:00–13:30 without a lunch break; a 5-minute 13:25–13:30 closing auction window is modeled (`_CLOSING_AUCTION_WINDOW_MINUTES["tw"]=5`, emitting `market_phase = closing_auction`).
- Primary indices provide TAIEX (`^TWII`) and TPEx Index (`^TWOII`).
- Three Institutional Investors flow layer: `TwInstitutionalFetcher` (`data_provider/tw_institutional_fetcher.py`) reads TWSE T86 / TPEx OpenAPI daily net flows across foreign, investment trust, and dealer accounts (unit: **shares**, market-wide daily cache + symbol filtering, ROC calendar conversion tested). Upstream errors, rate limits, empty payloads, or missing fields always fail open without aborting stock analysis; applies strictly to `.TW`/`.TWO`. Data follows Taiwan Government Open Data License v1 (OGDL v1; commercial use & redistribution allowed with attribution).
- `TwInstitutionalFetcher` guards against cache stampedes with single-flight locking and separate TWSE/TPEx circuit breakers; because TPEx OpenAPI serves only the latest trading day, requests with a mismatched explicit date fail open rather than injecting stale wrong-date flows.
- Taiwan financial amounts annotate TWD clearly instead of defaulting to mainland RMB yuan semantics.

Explicit non-goals:

- No real-time quote SLA; Yahoo Finance data may lag or lack fields.
- No full fundamentals, sector leaderboards, or advance/decline breadth; Taiwan market review covers only indices and news below.
- No full Taiwan autocomplete pool yet; `MarketRegion` for alerts and Market Light backend checks remain `cn/hk/us`.
- No TWD FX conversion/cost-basis accounting in Portfolio yet (`tw` positions remain partial-valuation).

Rollback: Remove `tw` market detection, trading calendar registration, YFinance extensions, institutional fetcher/report blocks, TWD currency annotations, and API/Web market enum support.

## Taiwan Market Review: Indices & News (Issue #2482)

- Configure `MARKET_REVIEW_REGION=tw` or pick Taiwan in the Home market-review selector (`cn,tw` subsets supported; `POST /api/v1/analysis/market-review` accepts `{"region":"tw"}` as a one-shot override).
- Reuses existing YFinance primary index routes (`TWII`/`^TWII`, `TWOII`/`^TWOII`) and news search with no new market-data providers or credentials.
- Uses a dedicated Taiwan review profile, strategy, and news queries across Chinese/English reports and Korean prompt instructions. Delayed/partial index failures and missing-data boundary disclosures appear explicitly in reports and share images (preserving all boundary items, including history/portfolio disclosures); when all indices fail, reviews use available news/templates without falling back to A-share substitutes or hallucinating a range-bound call.
- Excludes market breadth, limit-up/down stats, institutional net-flow summaries, total turnover (renders `N/A`), sector rankings, Market Light scores, and alerts; currency displays as TWD.
- With trading-day checks enabled, filters via `XTAI / Asia/Taipei` independently of A-share holidays; history, notifications, context, and share images carry the `tw` label.
- `both` expands to all seven markets (`cn,hk,us,jp,kr,tw,au`, including Australia ASX `au`), increasing fetch/news/LLM duration; set `cn,hk,us,jp,kr` for pre-Taiwan scope or `cn,hk,us,jp,kr,tw` for the prior six-market scope. Default stays `cn` without mutating existing configs.

Rollback: Revert the Taiwan market-review commit and remove `tw` from configured regions; requires no DB schema changes and leaves Taiwan stock analysis untouched.

## Japan / South Korea Portfolio & Market Light Boundaries (Issue #1815 Phase 3)

Portfolio accepts JP/KR accounts, trades, and position snapshots while flagging `data_quality=partial` and attaching `realtime_quote_best_effort`, `fx_and_cost_basis_partial`, and `sector_and_risk_metrics_limited` limitations without promising full JPY/KRW FX, cost-basis, market-cap, or concentration accounting.

- Account, trade, cash-ledger, and corporate-action APIs remain available for JP/KR without introducing JPY/KRW FX feeders, fee/lot-size rules, or industry taxonomies.
- Market Light snapshots generated and archived by market reviews (`src/schemas/market_light.py`, `src/market_analyzer.py`, `src/core/market_review.py`) and Market Light alerts (`normalize_market_alert_region()`) remain scoped strictly to `cn` / `hk` / `us`; running market reviews for `jp` / `kr` / `tw` does not emit or archive `market_light` snapshots (only direct on-demand snapshot service helper calls via `src/services/market_light_service.py::normalize_market_region()` accept `cn` / `hk` / `us` / `jp` / `kr`).
- Web alert market dropdown excludes `jp` / `kr` (and `tw`); backend `normalize_market_alert_region()` rejects `jp` / `kr` (and `tw`) with an explicit unsupported error.
- In Web Settings, `MARKET_REVIEW_REGION` is a free-text comma-separated field (allowing `cn,us,jp`, `cn,hk,us`, etc.); this only governs market reviews and does not change Market Light alert enums.
- Existing `cn`, `hk`, `us` settings stay untouched (`both` now covers all seven markets `cn,hk,us,jp,kr,tw,au`; set `cn,hk,us` for pre-JP/KR behavior, `cn,hk,us,jp,kr` for 5-market coverage, or `cn,hk,us,jp,kr,tw` for 6-market coverage).
- Configuration persistence remains unchanged: updates use atomic upsert (`ConfigManager.apply_updates`), leaving unsubmitted `LITELLM_MODEL`, `LITELLM_FALLBACK_MODELS`, `AGENT_LITELLM_MODEL`, `VISION_MODEL`, `OPENAI_BASE_URL`, etc. intact with no cleanup or migration branches.
- Compatibility verification references: provider compatibility specs in `llm-providers.md`, native HTTPX transport contract in `llm-native-transport.md`, and tests `tests/test_system_config_service.py::SystemConfigServiceTestCase::test_update_market_review_region_does_not_trigger_runtime_model_cleanup` & `tests/test_config_env_compat.py::test_market_review_region_updates_do_not_change_llm_provider_model_contract`.
- Web UI evidence summary: targeting Market Light in Alerts exposes only CN/HK/US options, and `MARKET_REVIEW_REGION` in Settings renders a comma-separated text field, covered by `AlertRuleForm.test.tsx`, `SettingsField.test.tsx`, and `system_config_i18n.test.ts`.

Rollback: Revert Portfolio `data_quality`/`limitations` and alert enum bounds, or revert the full `jp/kr` market support extension along with this document.

## Australian ASX (Market `au`)

- ASX tickers require the explicit Yahoo `.AX` suffix (such as `BHP.AX`, `A2M.AX`, `A200.AX`) and resolve to market `au`; bare symbols are never auto-mapped to Australian securities.
- Single-stock analysis, Portfolio (partial valuation), DecisionSignal market filtering, and Market Review (S&P/ASX 200 `^AXJO` and All Ordinaries `^AORD`) all accept `au`; `MARKET_REVIEW_REGION=au` or subsets like `cn,au` are supported, and `both` covers all seven markets (`cn,hk,us,jp,kr,tw,au`).
- Market Light alerts, market breadth, capital flows, and sector leaderboards remain disabled (`not_supported`) for `au`. Full data, calendar (`XASX` / `Australia/Sydney`), and boundary details live in [Australian ASX Market Support](asx_support.md).
