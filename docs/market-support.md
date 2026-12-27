# 市场支持与边界

## 策略实验室与 BTC/USD

进入 **回测 → 策略实验室** 会加载 BTC-USD 的最近 240 根已收盘日线。报告回测仍评估已有分析记录。实验室独立计算，不写持仓、不发送委托。选择股票时复用现有行情链与交易所日历，只提供日线。`BTC`、`XBT`、`BTC/USD` 和 `比特币` 在实验室都指向 `BTC-USD` 现货，不提供 BTC/USDT、杠杆、合约或代币化股票。

| 免费公开源 | 标识 | 单次最多已收盘 K 线 | 行情边界 |
| --- | --- | ---: | --- |
| [Coinbase Exchange](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-candles) | `coinbase` | 300 | [逐笔成交](https://docs.cdp.coinbase.com/exchange/websocket-feed/channels)的挂单方向转换为主动方，忽略订阅快照 |
| [Kraken](https://docs.kraken.com/api-reference/market-data/get-ohlc-data) | `kraken` | 719 | 丢弃最后一根未定稿 K 线。REST 报价没有成交时间，时效标记 `unknown`。可用 [WebSocket v2](https://docs.kraken.com/exchange/api-reference/spot-websocket-v2/trade) |
| [Bitstamp](https://www.bitstamp.net/api/) | `bitstamp` | 1,000 | 请求排除当前 K 线，实时逐笔保留微秒时间，REST 历史成交仅精确到秒 |

三者都无需账户或交易密钥，支持 `1m / 5m / 15m / 1h / 1d`。使用前核对当地可用性、限流、授权与再分发条款。公开接口可能延迟、中断或缺失成交，不承诺最低延迟。`auto` 按表中顺序选择满足请求的来源，失败或数据质量不足时尝试下一家。`source`、`fallback_from` 和 `quality` 标注结果。不会拼接不同场所的 K 线。指定来源时仅访问该来源。

### 数据接口

统一前缀 `/api/v1/quant`，沿用 Web 登录策略。在服务的 `/docs` 查看可执行契约。查询参数和 JSON 字段用蛇形命名。

| 路由 | 用途 |
| --- | --- |
| `GET /providers`、`GET /strategies` | 查询能力、周期、长度上限和研究默认值 |
| `GET /quote?symbol=BTC-USD&provider=bitstamp` | 价格、买卖一档、成交量窗口、行情时间和获取时间。无时间时不使用抓取时间替代 |
| `GET /depth?symbol=BTC&provider=coinbase&levels=10&quantity=0.1` | 双边聚合盘口、价差、中间价、深度不平衡与模拟扫单。每侧 1–50 档，数量用 BTC |
| `GET /bars?symbol=BTC-USD&interval=1h&limit=240` | 已收盘 OHLCV 和缺口数。所有时间为 UTC，区间左闭右开，成交量单位为 BTC 或股，未知值为 null |
| `GET /news?symbol=BTC&limit=5` | 按时间去重的标题、来源、链接与主题。默认用 Yahoo Finance，BTC 还可回退到 [CoinDesk RSS](https://www.coindesk.com/coindesk-news/2021/09/17/coindesk-rss)。明确选 `provider=configured` 才使用现有搜索配置，可能计费 |
| `POST /research` | 请求示例 `{"symbol":"BTC-USD","provider":"auto","interval":"1h","limit":240,"plan":{"strategy":"walk_forward","costs":{"fee_bps":10,"slippage_bps":5}}}` |
| `POST /research/replay` | 传入上一步返回的 `history` 和 `plan` 离线复算。外部数据由调用者保证真实性 |
| `POST /screen` | 如 `{"symbols":["AAPL","MSFT","BTC-USD"],"target":"long"}`，至多 10 个标的，按样本外超额收益排序并列出排除原因。跨市场日历和窗口不同 |
| `GET /trades?symbol=BTC&provider=auto&limit=300` | 单一场所的近期成交，返回 `ticks`、实际精度 `resolution` 与请求笔数。一次 1–1,000 笔，实际条数可能较少 |
| `GET /stream?symbol=BTC-USD&provider=auto&bucket_seconds=5` | SSE，支持 1、5、15、60 秒桶。`session`、`tick`、`filtered`、`heartbeat`、`reconnecting`、`end` 事件分别指示会话、数据、过滤、保活、重连和结束 |
| `POST /replay` | 离线提交 `{"ticks":[{"symbol":"BTC-USD","source":"sample","trade_id":"1","event_time":"2025-01-01T00:00:00Z","price":100,"size":0.2,"side":"buy"}]}`。每次最多 10,000 笔，可附 `plan`，`side` 为主动买、主动卖或 `unknown`，可同时提供 `bid` 和 `ask` |

### 在同一批数据上验证

- BTC 数量最多显示 8 位小数。1 聪显示为 `0.00000001`，小于 1 聪的正数（如模拟成交余量）显示为 `<0.00000001`。显示精度不改变样本、指标或 API 数值。
- 点击「跟踪报价」可以并排看最新报价和回测收盘价。BTC 锁定本次研究的交易所，股票走实时行情链并显示实际来源。每次请求结束 30 秒后刷新，页面转入后台暂停，停止跟踪或切换标的时取消请求。延迟超过 60 秒或源标记过期时提示过期，源未提供行情时间则标注时效未知并显示获取时间。跟踪不修改策略、成交和回测样本。导入历史样本时停用。
- `price_adjustment` 显示源声明的前复权（`forward`）、后复权（`backward`）或未复权（`unadjusted`）。现货使用原始价格。旧样本和未声明口径的股票标为 `unknown`。系统不二次复权，也不自动计入分红与拆股。比较收益前请核对同一口径。股票源已标记缺失的量显示为 null，真实零成交保留为 0。若所选区间出现源标记的合成开高低价，拒绝整份样本，避免用填充值触发买卖或止损。
- 点击对比表中的其他策略，复用原始 K 线和成本。再次点「运行回测」才会重新拉取行情。导出样本得到仅含 `history` 和 `plan` 的 JSON。导入同一格式（最多 2 MiB、1,000 根）后只向当前服务提交样本复算。回放中可调整参数，不展示实时盘口或新闻，退出后才能重选标的。自备数据请先校对交易日、时区、复权、来源、缺口与使用授权。
- 「批量筛选」沿用当前策略、窗口、成本与样本长度，按需自动取最多 10 个标的的日线。表内收益、超额、回撤与夏普均来自各自样本外区间。股票和比特币的交易日历不同，请核对区间后再比较。点击代码会重新取该标的的日线研究。
- 「盘口快照」按需查看当前场所前十档。[Coinbase](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-book) 使用聚合二档接口，数量不乘订单笔数。[Kraken](https://docs.kraken.com/api-reference/market-data/get-order-book) 各价位有更新时间，但整本快照时间未知。[Bitstamp](https://www.bitstamp.net/api/) 使用微秒时间。快照超过 10 秒提示刷新。拒绝交叉盘、重复价位、乱序或空盘口。公开接口请求耗时和交易所更新周期均会影响时效。
- 不平衡为可见买量减卖量后除以两侧总量。模拟买入逐档消耗卖量，模拟卖出逐档消耗买量。偏离按相对最优单边价的绝对基点数计算。深度不足时只显示可覆盖数量与缺口，不给出完整成交均价。这是静态估算，未包含撤单、延迟与手续费，独立于回测和逐笔模拟。接入新盘口源时声明 `FeedSpec.depth=True`，按 `DepthFeed.book` 返回同场所 `OrderBook`。

扩展行情源时实现 `data_provider.market_feed.MarketFeed`，在 `MarketFeedService` 构造器中注册唯一 `FeedSpec`。客户端只选已注册标识，不传任意网关地址。现货 `source` 必须与场所 ID 一致。股票链可以报告实际数据商。历史结果必须原样返回请求的 `interval` 与 `requested`，实际条数见 `bars`。不符合契约的结果不参与自动选择。传输错误转换为 `FeedUnavailable`。请求不支持或缺口未核验返回 422，全源不可用返回 503。新增依赖 `websockets` 随 `requirements.txt` 安装，Docker 与桌面重新构建时同步，无环境变量变更。

### 逐笔回放

在实验室点「逐笔回放」，选「读取近期成交」获取当前场所最近最多 300 笔。可改模拟延迟、单边费率及滑点，再选「原样本复算」。同一场所可重新导入导出的 `dsa-ticks.json`（最多 4 MiB），也可将该文件直接提交给 `POST /replay`。回放面板与实时模拟互斥。导入的成交由用户提供，程序检查结构与标的，无法证明交易真实发生过。

- [Coinbase](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-trades) 将挂单方向反转为主动方。[Kraken](https://docs.kraken.com/api-reference/market-data/get-recent-trades) 保留到微秒。[Bitstamp](https://www.bitstamp.net/api/) 使用最近一小时的公开成交，只有秒级时间。同一时刻按数值成交编号排序，不插值，无法据此判断真实的毫秒延迟。最近一笔距获取时间超过 30 秒标为 `stale`。新适配器应实现 `TradeFeed.recent_trades` 并声明 `FeedSpec.max_trades`。
- 用程序回放时，取 `GET /trades` 返回的 `ticks` 构造 `{"ticks":[...]}`，可附 `plan`。`metrics` 包含净收益、最大回撤、买卖量、方向未知量、含双边报价的笔数及成本。只统计被引擎接受的成交。报价缺失时按后续成交价加滑点模拟，无法核对当时的价差和可成交数量。历史模拟不产生实时交易指令。

### 研究与执行口径

- `trend` 比较快慢均线，`breakout` 使用此前慢窗口高点与快窗口低点，`reversion` 在慢均线下两个标准差进入、回归均线退出，`momentum` 比较慢窗口动量和同期波动门槛。`walk_forward` 在过去 60 根中按净收益减最大回撤绝对值选策，每 20 根再训练一次。各策略共用起始日。最少需要 `max(20, slow) + 81` 根已收盘数据。
- 在收盘计算目标，下一期开盘才可模拟成交。按可分割份额计算，双边计手续费与不利滑点，开仓默认 90%。跌穿止损按止损价，向下跳空按开盘价。盘中止损时间用该期结束时间标注。止损后须先出现空仓信号才允许重新开仓。信号期零成交仅阻止下一期开仓，不能代替空仓信号。收盘回撤触及上限后下一期开盘退出并停机。期末按市价计值，无强平。买入持有基准首期开盘满仓并包含买入成本。
- 末段 25%（至少 10 根）用独立初始现金重算。滚动策略在验证期间仍然只使用各时点以前的数据。胜率只计已平仓交易。样本少于 30 天或 30 根不显示年化波动、夏普和 Sortino。无风险利率取零，股票采用每年 252 期，BTC 按 365.25 天与周期换算。CAGR 和 Calmar 至少需要 365 天。预期尾部收益取最差 5% 的单期收益均值。
- 逐笔使用独立模拟账户，默认按最近 30 笔动量和主动成交量差发出信号，延迟至少 100 毫秒后才在后续成交撮合。可用买卖价时按买入卖一、卖出买一计算，只有成交价时无法估算真实价差。默认入场上限 20%，每分钟最多开仓 6 次。窗口内成交均价按全部有效成交量加权，买卖量差比仅使用已知主动方向的成交。方向全部未知时，量差比留空，不触发新的动量买入信号。过滤近期重复、乱序和超时行情，超过 30 秒的间断清空待执行信号和统计窗口。重连重置账户，最多 6 次连接尝试。同进程同参数共享行情及模拟状态，前端抽样刷新。中途加入会先收到带 `joined: true` 的会话或重连事件，不补发历史成交。单个进程最多接入 64 个订阅、12 组参数。单个订阅积压超过 128 条时，收到 `end` 和 `slow_consumer`，应重新订阅并按新会话处理。
- 不模拟税费、整手、涨跌停、T+1、订单队列、冲击或交易所回执。模拟不是托管交易或低延迟实盘服务。过期历史只展示研究结果，不能产生有效实时目标。历史回测不保证未来表现。

## A 股个股与 ETF 资金流

A 股 ETF 暂不提供该资金流数据。标记为 `not_supported` 时，决策诊断记录“当前标的暂不支持资金流”，资金流护栏不因此降低买入结论或评分。普通 A 股的个股和板块资金流都没有可用结果时，主数据源请求出错标记为 `failed`，空数据标记为 `partial`；当基本面管线被关闭或未配置可用资金流源（例如港股未启用富途 OpenD）时，诊断文案记录“市场或当前源暂不支持资金流”，买入结论仍会因缺少资金面确认执行谨慎降级。

## 美股及无资金流源境外市场（US / JP / KR / TW / AU）

当前美股及日股、韩股、台股、澳股的个股基本面链路不提供资金流数据。资金流标记为 `not_supported` 时，报告的结构化决策诊断记录该限制，资金流护栏不会因此降级买入结论或调整评分。若资金流取数失败或返回缺失数据，护栏仍会对缺少资金面确认的买入结论执行谨慎降级。

## 日本/韩国个股 suffix-only MVP（Issue #1718，Refs #1718）

当前阶段支持手动输入日本、韩国股票的 Yahoo Finance 后缀代码，进入既有个股分析、历史保存和基础报告展示链路。Web 自动补全内置一批常用日股/韩股种子索引，支持按 suffix 代码、中英文名称或常用别名搜索。

支持格式：

- 日本：`7203.T`、`6758.T`
- 韩国 KOSPI：`005930.KS`
- 韩国 KOSDAQ：`247540.KQ`

约束与边界：

- 手动输入裸代码时会先检索本地/远程股票池；若 `005930`、`000660` 等裸码命中 `005930.KS`、`000660.KS` 等日韩条目，则按命中的市场提交分析；若股票池未命中，仍按既有 6 位数字代码规则默认落到 A 股语义，并保留为可追踪的跨市场歧义边界。
- 日股/韩股 suffix 识别已集中到共享市场代码工具，数据源路由、Prompt 市场识别、交易日历和股票索引裸码解析复用同一组规则，减少后续市场扩展时的规则漂移。
- 日股/韩股日线和基础实时/近实时行情只走 `YfinanceFetcher`，不尝试 AkShare、Tushare、Efinance、Pytdx、Baostock 等 A 股专属数据源；yfinance 报价会尽量带上 `market`、`currency`、`data_quality`、`missing_fields` 等质量元数据。
- 基本面复用既有 offshore yfinance 轻量路径；A 股专属资金流、龙虎榜、板块等能力按 `not_supported` 降级，offshore 基本面上下文也会标记 provider、as_of、data_quality 和缺失块。
- 报告 Prompt 已增加日股/韩股市场语义，避免套用 A 股涨跌停、北向资金、龙虎榜、融资融券等概念。
- 交易日历注册 `jp: XTKS / Asia/Tokyo` 与 `kr: XKRX / Asia/Seoul`。日股常规阶段可识别盘前、盘中、午休、15:25-15:30 收盘集合竞价、盘后与非交易日；韩股常规阶段可识别盘前、盘中、15:20-15:30 收盘集合竞价、盘后与非交易日。若本地 `exchange-calendars` 版本缺少对应日历，既有 fail-open/fail-closed 语义保持不变。

兼容性与回退说明（针对结构化检测命中项）：

- `#1815` 本次仅新增 `yfinance` 报价/基本面上下文中的可选字段元数据（如 `market`、`currency`、`data_quality`、`missing_fields`、`provider`），未改动 LLM provider/model/base URL、配置 Schema、运行时环境变量、数据库字段、存量缓存序列化或消息协议版本。
- 与本条 PR 相关的配置语义上，未新增或替换 provider、model、base URL，未新增配置清理/迁移分支；已保存配置仍保持原样，回退方式为回退该提交。
- 外部 API 边界仍仅限既有 `yfinance` fetch 路径（含 `Ticker`/`history`/`fast_info`）与既有兜底逻辑；没有新增或迁移 API 网关/host，`YFINANCE_PRIORITY` 是唯一受影响的可见参数。JP/KR 主指数与 Yahoo symbol 对应如下（可核验）：
  - 日经225：`^N225`（<https://finance.yahoo.com/quote/%5EN225/>）
  - 东证指数：`^TOPX`（<https://finance.yahoo.com/quote/%5ETOPX/>）
  - KOSPI：`^KS11`（<https://finance.yahoo.com/quote/%5EKS11/>）
  - KOSDAQ：`^KQ11`（<https://finance.yahoo.com/quote/%5EKQ11/>）
  - 依赖版本：`requirements.txt` 中 `yfinance>=0.2.0`，回归覆盖路径见 `tests/test_yfinance_jp_kr_indices.py` 与 `tests/test_yfinance_hk_indices.py`。
- 兼容性与回退：`MARKET_REVIEW_REGION` 会保留合法逗号子集（如 `cn,us`）并保持 `both` 全量行为，非法值或空值回退到 `cn`，不会清空或迁移已保存配置。
- 运行时边界：JP/KR 指数按 market_review 的 fail-open 约定逐项抓取；单项失败不会阻断其余指数与其他市场；当两个市场均无可用主指数行情时返回本地可见 `None/空`，主流程继续可按其余市场输出或直接降级。
- 兼容性验证依据：行情/基本面上下文在 `data_provider/base.py` 与 `realtime_types.py` 中按现有 `getattr`/可选字段约定向下游透传，不强制读写新增字段；无配置迁移脚本，未观察到 provider/model/base URL fallback 路径变更。
- 回退方式：若新增元数据字段在某端产生兼容问题，可先忽略这些字段并按既有市场判定+行情展示链路运行；必要时回滚本次提交或通过移除 `jp/kr` `MarketSymbol` 及路由扩展恢复旧行为。

不承诺项：

- 不承诺实时行情；Yahoo Finance 数据可能延迟或字段缺失。
- 不承诺完整基本面、行业/板块、市场宽度或涨跌家数。JP/KR 大盘复盘 v1 仅提供主要指数、新闻线索与模板/LLM 复盘，不提供日韩市场宽度或板块排行。
- 不承诺完整日韩全市场股票列表；Web 自动补全当前仅覆盖仓内种子索引中的常用标的（已扩充至各 30 只左右的头部标的），未命中时仍可手动输入 suffix 代码。
- 不补齐 Portfolio 的 JPY/KRW 汇率、成本、市值完整口径；相关字段仅放开市场类型以避免前后端校验拒绝。

回滚方式：移除 `jp/kr` 市场识别、交易日历注册、YFinance 路由扩展、Web/API 类型放行、`scripts/stock_index_seeds/` 日韩种子索引，并删除本文档中的能力声明。

## 日本/韩国大盘复盘 v1（Issue #1815 Phase 2）

大盘复盘 `MARKET_REVIEW_REGION` 新增 `jp` 与 `kr`，并纳入多市场复盘；当前 `both` 顺序为 `cn,hk,us,jp,kr,tw,au`（含下文台股扩展与澳股 `au`，见 [澳股支持](asx_support.md)）。

支持范围：

- `jp`：通过 Yahoo Finance 获取日经225 `^N225` 与东证指数 `^TOPX`，输出日股大盘复盘。可复核页面：
  - `^N225`：<https://finance.yahoo.com/quote/%5EN225/>
  - `^TOPX`：<https://finance.yahoo.com/quote/%5ETOPX/>
- `kr`：通过 Yahoo Finance 获取 KOSPI `^KS11` 与 KOSDAQ `^KQ11`，输出韩股大盘复盘。可复核页面：
  - `^KS11`：<https://finance.yahoo.com/quote/%5EKS11/>
  - `^KQ11`：<https://finance.yahoo.com/quote/%5EKQ11/>
- Web 设置页通过 `MARKET_REVIEW_REGION` 文本框输入逗号分隔子集（如 `cn,jp`、`cn,us,jp,kr`）；交易日检查会按 `XTKS / Asia/Tokyo` 与 `XKRX / Asia/Seoul` 过滤 `both` 中当日开市市场。
- 复盘策略、新闻搜索词、Prompt 市场语义和中英文通知标题均按 JP/KR 独立 profile 处理。

说明（兼容性与验收口径）：

- 线上数据可用性来自 Yahoo Finance 指数页面与接口契约，当前实现仅覆盖 `data_provider/yfinance_fetcher.py` 的指数路由与降级行为；不对实时行情连通性作稳定性承诺。
- 与该条目标相关的本地自动化验证默认使用离线回归：`tests/test_yfinance_jp_kr_indices.py`、`tests/test_yfinance_hk_indices.py`（共性映射/回退）与 `tests/test_trading_calendar.py`（交易日过滤）。如果要补充实时可用性复核，可在联网环境直接访问上述 Yahoo Finance 页面进行一次性抽检。

- 外部兼容性边界（当前实现默认假设）：
  - 数据源：`yfinance`（版本下限 `requirements.txt` 中的 `yfinance>=0.2.0`）
  - 长期约束：`^N225`、`^TOPX`、`^KS11`、`^KQ11` 必须在 Yahoo Finance 端有可检索 quote 页面；无法检索视为索引级不可用，由 `market_review` fail-open 机制退化到已有市场输出，不中断主流程。
- 兼容验证（可复核）：
  - <https://finance.yahoo.com/quote/%5EN225/>
  - <https://finance.yahoo.com/quote/%5ETOPX/>
  - <https://finance.yahoo.com/quote/%5EKS11/>
  - <https://finance.yahoo.com/quote/%5EKQ11/>
  - 可复现联机复核命令（选做）：
```bash
python - <<'PY'
from yfinance import Ticker
for symbol in ("^N225", "^TOPX", "^KS11", "^KQ11"):
    data = Ticker(symbol).history(period="5d")
    print(symbol, "rows", len(data))
PY
```

边界：

- JP/KR 大盘复盘 v1 不提供涨跌家数、涨跌停、行业/板块排行或资金流统计；结构化 payload 中 `breadth` 仍只在有市场宽度数据时出现。
- 单一 JP/KR 指数拉取失败按既有 yfinance fail-open 逻辑跳过，不拖垮其它指数或其它市场。
- 如果 `exchange-calendars` 缺少对应交易所日历，继续沿用既有交易日 fail-open/fail-closed 语义。

回滚方式：从 `MARKET_REVIEW_REGION` 合法值、Web 设置枚举、MarketProfile/MarketStrategy、`_MARKET_REVIEW_MARKETS` 和本文档中移除 `jp` / `kr`。

## 台湾个股支持（suffix-only，Issue #1772 / #1777）

当前阶段支持手动输入台湾股票的 Yahoo Finance 后缀代码，进入既有个股分析、历史保存、报告渲染、DecisionSignal、Portfolio 和 Intelligence 链路。TWSE 上市股票使用 `.TW` 后缀，TPEx 上柜（柜买）股票使用 `.TWO` 后缀，二者折叠为同一 `tw` 市场标签。

近期台股链路已从早期 MVP 收敛为一等个股分析市场：市场识别、数据路由、交易日历/市场阶段、YFinance 日线与基础行情、主要指数、服务层/API/Web 市场枚举、TWD 币种标注、三大法人报告区块与 LLM prompt 消费均已接入。仍需保留的边界是：台股股票池种子/自动补全、Market Light 大盘红绿灯告警和完整台股市场宽度/板块排行尚未纳入。

支持格式：

- 上市（TWSE）：`2330.TW`、`0050.TW`
- 上柜（TPEx / 柜买）：`6488.TWO`、`5483.TWO`
- 代码 base 为 4-6 位数字（普通股 4 位，ETF/其他至 6 位，如 `00878.TW`、`006208.TW`），较日股 `.T` 的 4-5 位更宽。

约束与边界：

- **严格 suffix-only**：裸 `2330`、`00878` 等不带后缀的代码不会进入台股语义（`detect_market` / `get_market_for_stock` 仅在显式 `.TW`/`.TWO` 后缀时返回 `tw`）。当前未内置台股股票索引/种子解析，Web 自动补全不承诺完整台股股票池；未命中时请手动输入完整 suffix 代码。
- 台股日线和基础实时/近实时行情只走 `YfinanceFetcher`，不尝试 AkShare、Tushare、Efinance、Pytdx、Baostock 等 A 股专属数据源。
- 基本面复用既有 offshore yfinance 轻量路径；`institution` 区块额外消费台股三大法人资料并渲染到报告，A 股专属资金流、龙虎榜、板块等能力按 `not_supported` 降级。
- 报告 Prompt 已增加台股市场语义（新台币、三大法人、TWSE/TPEx ±10% 涨跌停），并将三大法人净买卖超注入 LLM 分析上下文，避免套用 A 股北向资金、龙虎榜等概念。
- 交易日历注册 `tw: XTAI / Asia/Taipei`。TWSE 为 09:00–13:30 连续交易、无午休；收盘集合竞价 13:25–13:30 已按 5 分钟启发式窗口建模（`_CLOSING_AUCTION_WINDOW_MINUTES["tw"]=5`，`market_phase` 可返回 `closing_auction`）。JP/KR 也已按常规交易时段补齐收盘集合竞价窗口（JP 15:25-15:30、KR 15:20-15:30）。若本地 `exchange-calendars` 版本缺少对应日历，既有 fail-open/fail-closed 语义保持不变。
- 主要指数提供加权指数 `^TWII` 与柜买指数 `^TWOII`。
- 三大法人买卖超（institutional flows）资料层：`TwInstitutionalFetcher`（`data_provider/tw_institutional_fetcher.py`）提供上市（TWSE T86，legacy `rwd` 端点）/ 上柜（TPEx OpenAPI）每日外资·投信·自营商·三大法人买卖超（单位：**股数**；按日期+市场做单日全市场缓存再过滤个股，TPEx 民国年转西元有单测覆盖）。接口失败/限流/空响应/字段缺失一律 **fail-open** 返回无数据，不中断分析；仅对 `.TW`/`.TWO` 生效，不改动现有市场流程。资料来源为政府开放资料，采「政府资料开放授权条款第 1 版」(OGDL v1，允许商用与再散布，需标示来源)。
- 三大法人 fetcher 已具备并发缓存防击穿和按 TWSE/TPEx 分流的熔断保护；TPEx OpenAPI 仅服务最新交易日，传入与服务日期不符的明确日期会 fail-open 返回无数据，避免错日资料静默进入报告。
- 台股财务金额会使用 TWD -> 「新台币」标注，避免落入 A 股语境下的默认「元」。

不承诺项：

- 不承诺实时行情；Yahoo Finance 数据可能延迟或字段缺失。
- 不承诺完整基本面、行业/板块、市场宽度或涨跌家数。台股大盘复盘仅覆盖下节说明的指数与新闻范围。
- 台股股票索引/种子和 Web 自动补全仍未完整接入；告警 MarketRegion 与后端 Market Light 告警仍为 `cn/hk/us`，未含 `tw`。
- 不补齐 Portfolio 的 TWD 汇率、成本、市值完整口径；台股 Portfolio 当前属于 partial valuation 市场。

回滚方式：移除 `tw` 市场识别、交易日历注册、YFinance 路由扩展、三大法人资料层/报告消费、TWD 标注、服务层/API 市场枚举及前端市场类型放行，并删除本文档中的能力声明。

## 台湾大盘复盘：指数与新闻（Issue #2482）

- 设置 `MARKET_REVIEW_REGION=tw`，或在首页大盘复盘市场选择器勾选台股。支持 `cn,tw` 等子集，API `POST /api/v1/analysis/market-review` 可传 `{"region":"tw"}` 作为单次覆盖，不改写全局配置。
- 复用已有 YFinance 主指数路由：加权指数 `TWII` / `^TWII`、柜买指数 `TWOII` / `^TWOII`，以及现有新闻检索。未新增行情源、凭证或外部 API 兼容规则。
- 使用独立台股 profile、策略与新闻关键词；支持中英文报告和韩文 LLM 输出指令。行情可能延迟，单项失败时报告和分享图片会明确标出缺失的指数，图片保留所有“数据边界”章节的限制项（含历史记录与组合市场），不因已有章节或两项截断而丢失提示；全部失败时仅保留可用新闻/模板，不生成 A 股替代报告，也不把无数据判断为震荡。
- 不提供市场宽度、涨跌停统计、三大法人资金流、成交额汇总、行业/概念排行、Market Light 评分或告警；成交额缺失显示 `N/A`，金额单位为新台币。
- 启用交易日检查时，按既有 `XTAI / Asia/Taipei` 日历过滤台股；即使 A 股休市，选中的台股仍可独立执行。历史记录、通知、每日市场上下文与分享图片保留 `tw` 标签。
- `both` 现表示全部七个市场 `cn,hk,us,jp,kr,tw,au`（含澳股 `au`），增加台股/澳股数据、新闻与 LLM 调用及耗时；要保留台股扩展前范围请显式配置 `cn,hk,us,jp,kr`，保留澳股扩展前的六市场范围请配置 `cn,hk,us,jp,kr,tw`。默认仍为 `cn`，不会自动改写历史配置。

回滚：revert 本次台股复盘提交，并把配置中的 `tw` 移除或改为其他支持市场；不涉及数据库迁移，也不影响已有台股个股分析。

## 日本/韩国 Portfolio 与 Market Light 边界（Issue #1815 Phase 3）

Portfolio 允许 JP/KR 账户、交易和持仓快照进入现有链路，但会将账户/持仓快照标记为 `data_quality=partial`，并通过 `limitations` 明确 `realtime_quote_best_effort`、`fx_and_cost_basis_partial`、`sector_and_risk_metrics_limited`；不承诺 JPY/KRW 汇率、成本、市值、行业集中度或组合风险指标完整口径。

- JP/KR 账户、交易、现金流水和公司行动 API 保持可创建/查询；当前不新增 JPY/KRW 汇率源、税费模型、交易单位/最小变动价位校验或行业映射。
- Market Light 快照和 Market Light 告警仍只支持 `cn` / `hk` / `us`。
- Web 告警市场下拉不展示 `jp` / `kr`；后端 `normalize_market_region()` 对 `jp` / `kr` 返回显式 unsupported 错误。
- Web 设置页中 `MARKET_REVIEW_REGION` 从固定枚举下拉收敛为自由文本输入，用于保存 `cn,us,jp`、`cn,hk,us` 等逗号分隔子集；该 UI 变化只影响大盘复盘配置，不影响 Market Light 告警市场枚举。
- `MARKET_REVIEW_REGION` 既有 `cn`、`hk`、`us` 可原样保留；若用户希望维持 JP/KR 扩展前 `both` 对应的三市场复盘边界，应改为 `cn,hk,us`；希望纳入五市场复盘时显式配置 `cn,hk,us,jp,kr`；`both` 现为包含台股与澳股的七市场复盘（`cn,hk,us,jp,kr,tw,au`）。
- 该轮边界收敛不改动 LLM Provider / Model / Base URL 的持久化语义，也不执行默认模型、运行时配置清理或回写；配置更新仍是**原子 upsert**（`ConfigManager.apply_updates`），保存/导入只写入提交的键，未提交的 `LITELLM_MODEL`、`LITELLM_FALLBACK_MODELS`、`AGENT_LITELLM_MODEL`、`VISION_MODEL`、`OPENAI_BASE_URL` 等旧值保留不清空。
- 可直接核验的配置兼容证据：本轮未新增或替换外部 provider/model/Base URL，沿用 [LLM 服务商配置指南](llm-providers.md) 与 [原生 HTTPX 传输说明](llm-native-transport.md) 的配置契约；旧配置没有迁移脚本或清理分支，保存/导入仍只通过 `ConfigManager.apply_updates` 写入本次提交键。回退路径是恢复变更前 `.env`/配置备份中的 `MARKET_REVIEW_REGION`，或直接 revert 本 PR；未提交的 `LITELLM_CONFIG`、`LLM_CHANNELS`、`LLM_OPENAI_*`、`LITELLM_MODEL`、`AGENT_LITELLM_MODEL`、`LITELLM_FALLBACK_MODELS`、`VISION_MODEL`、`OPENAI_*` 等既有运行时配置不需要迁移。回归证据为 `tests/test_system_config_service.py::SystemConfigServiceTestCase::test_update_market_review_region_does_not_trigger_runtime_model_cleanup` 与 `tests/test_config_env_compat.py::test_market_review_region_updates_do_not_change_llm_provider_model_contract`。
- Web UI 可视证据口径：Market Light 告警目标范围切到“大盘市场”时，市场区域下拉只显示 A 股、港股、美股，不显示日股/韩股；设置页 `MARKET_REVIEW_REGION` 渲染为可输入逗号分隔值的文本框。当前仓库不保存一次性截图证据，可替代证据为 `apps/dsa-web/src/components/alerts/__tests__/AlertRuleForm.test.tsx`、`apps/dsa-web/src/components/settings/__tests__/SettingsField.test.tsx` 和 `apps/dsa-web/tests/system_config_i18n.test.ts` 的断言。

回滚方式：移除 Portfolio snapshot 的 `data_quality` / `limitations` 扩展，恢复告警前端/后端对市场枚举的旧边界说明；如需整体回滚，移除 `jp/kr` 市场识别、交易日历注册、YFinance 路由扩展、Web/API 类型放行、`scripts/stock_index_seeds/` 日韩种子索引，并删除本文档中的能力声明。

## 澳股 ASX（市场 `au`）

- 澳股使用 Yahoo 后缀 `.AX`（如 `BHP.AX`、`A2M.AX`、`A200.AX`），市场标识为 `au`；裸代码不会自动当作澳股。
- 个股分析、Portfolio（partial valuation）、决策信号市场筛选与大盘复盘（S&P/ASX 200 与 All Ordinaries）均接受 `au`；`MARKET_REVIEW_REGION=au` 或 `cn,au` 等子集可用，`both` 覆盖七个市场 `cn,hk,us,jp,kr,tw,au`。
- 不放开 Market Light 告警，不提供市场宽度、资金流或板块排行。数据、日历与限制详见 [澳大利亚 ASX 市场支持](asx_support.md)。
