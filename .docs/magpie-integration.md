# Daily Stock × Magpie 集成方案

本方案面向该 fork 的单人 Linux 实例。目标是让 Daily Stock 按需使用 Magpie 的模型路由与研究工具，同时复用现有行情、选股、自选、组合、个股研究、报告、复盘回测和通知。新增集成默认关闭，用户可以独立停用。实施、依赖和进度以 [GitHub 总议题 #1](https://github.com/charleypeng/daily_stock_analysis/issues/1) 及其子议题为准。

## 基线与范围

初始评估基线为 Daily Stock `5c1671d` 和 Magpie `0.1.7741`。当时源码支持自定义 OpenAI 兼容渠道，也提供可选的 MCP stdio 服务，产品 Agent 只注册内建工具。Hermes 渠道、本地 CLI 生成后端、外部开发工具的集成均独立于此方案。[渠道配置](../docs/llm-providers.md#配置层级与优先级) · [工具注册](../src/agent/factory.py) · [生成后端](../src/llm/backend_registry.py)

前期只读验证覆盖 Magpie 能力清单和 host 网络中的 HTTP 根路径可达性。下表区分当前实现和后续计划。仓库测试使用回环模拟服务。实际网关授权、工具目录、桥接部署和计费取决于目标环境，须分开核验。

| 能力 | 产品现状 | 实施落点 |
| --- | --- | --- |
| 模型网关 | MP-01 已通过本地模拟验证 | 复用 Web 自定义渠道与独立备用模型，覆盖研报、流式问股和工具往返。 |
| MCP 对外提供 | 可选 stdio 已实现，有部署依赖 | 保留现有协议、策略资源和权限边界。已安装可选 SDK 的环境可单独验收。 |
| MCP 工具消费、新闻与网页 | MP-02、MP-03 已通过本地模拟验证 | 问股和日常 Agent 在严格标的范围内检索新闻、核对原文。历史报告保留来源，补查不会改写原分析。 |
| 选股、自选与组合 | 选股任务、历史、自选配置与组合快照已有 | 保留实例级自选和组合入口。在单人实例中可显式同步组合到个人 Magpie 项目。 |
| 会话、研究记忆与 Agent | MP-04 已接入个人 Magpie 记忆与时点过滤 | 保留管理员登录，不同步会话。服务端显式指定项目，可单独选择持仓、成本和交易复盘。 |
| 多角色与策略技能 | MP-05、MP-06 已通过本地模拟验证 | 角色使用既有路由和工具子集，历史报告留存审核方法的版本和摘要。 |
| 研报、复盘回测与通知 | MP-07 已通过本地模拟验证 | 只读导出历史快照，显式请求才创建私有 Artifact，维持原有调度与通知入口。 |
| 用量与诊断 | MP-08 复用现有用量记录和统计接口 | 按分析任务核对请求路由、实际返回的网关标记、Token 和已知费用。 |
| 视觉、语音与多机 | MP-09 已完成适用范围评估 | 保留已有图片识别与人工确认，暂缓语音与多机推广。 |

主要业务入口见 [选股与加入自选](../api/v1/endpoints/screening.py)、[自选](../api/v1/endpoints/stocks.py)、[组合快照](../api/v1/endpoints/portfolio.py)、[个股档案](../api/v1/endpoints/stocks.py)、[深研](../api/v1/endpoints/agent.py)、[历史报告](../api/v1/endpoints/history.py)、[大盘复盘](../src/core/market_review.py)、[回测](../src/core/backtest_engine.py) 和 [调度](../src/services/runtime_scheduler.py)。

## 目标架构与调用流

```mermaid
flowchart LR
    UI[Web 或既有分析入口] --> DSA[DSA 身份校验、分析与 Agent]
    DSA --> DATA[行情、策略、研究档案与授权记忆]
    DSA --> MODEL[现有模型渠道]
    MODEL --> GW[Magpie 模型网关 /v1]
    MODEL --> DIRECT[独立备用模型渠道]
    DSA --> CLIENT[可选 MCP 客户端]
    CLIENT --> SEARCH[获准的 Magpie 搜索与网页读取]
    CLIENT --> FALLBACK[DSA 原有搜索]
    DSA <-->|个人实例显式启用| MEMORY[Magpie 项目记忆]
    DSA --> REPORT[DSA 历史报告]
    REPORT --> ART[可选私有 Artifact 快照]
    EXTERNAL[外部 MCP 客户端] --> STDIO[DSA stdio 服务]
    STDIO --> TOOLS[受限 ToolSurface]
```

DSA 在单人 Linux 实例上核对市场、标的、所选组合和分析截止时点。Agent 使用现有模型渠道发送带工具声明的请求。模型返回调用意图后，由 DSA 校验参数并执行内建工具或已授权的外部工具。经过筛选的结果回到同一次分析，正式报告及运行记录保存在 DSA。定时任务由原调度器持有，通知沿用原有策略和防重复机制。[问股运行时](../src/agent/factory.py) · [通知](../src/notification.py)

### 模型、工具与证据（M1）

- **模型网关。** 复用 Web 的「AI 模型」自定义渠道，显式选择 OpenAI 兼容协议和 Chat Completions，使用服务端可达的 `/v1` 与专用凭据。保留 `YAML > Channels > 单厂商 Key`。验证 `provider/model`、`group/id` 经 DSA 归一化后仍完整传给 Magpie，覆盖普通研报与 Agent 单独选模。限流、超时和断网在总预算内回退到独立直连渠道。流式响应已经对外输出或已提交有副作用的操作时停止自动重放，返回明确的中断状态。[Web 渠道](../apps/dsa-web/src/pages/SettingsPage.tsx) · [模型 ID 归一化](../src/config.py) · [Magpie 应用接入](https://usemagpie.ai/docs/integrate)
- **MCP 提供与消费。** DSA stdio 由外部客户端启动，当前暴露声明只读的工具、内置策略资源、标的解析、任务状态、历史报告和异步分析。组合工具排除在外，宏观工具默认关闭。异步分析关闭通知，但会入队、消耗额度和写报告。Magpie Hub 只转发工具，DSA 策略资源走原服务。DSA 消费 Magpie 时增加独立的 Streamable HTTP 客户端，覆盖初始化、工具发现、调用和取消。首期固定 Magpie 端点与工具 ID，只公开通过参数结构校验的查询工具，拒绝 DSA 自身或经 Hub 转发的 DSA 工具、未知别名、越权标的与超限结果。限制请求时间和并发，日志仅写脱敏诊断。远端凭据可能看不到命令型服务，按最小授权验证可见性。[DSA stdio](../src/mcp_server.py) · [MCP 使用说明](../docs/full-guide.md#只读-mcp-stdio-服务可选) · [Magpie MCP 路由](https://usemagpie.ai/docs/mcp-router)
- **新闻证据。** 将 `web_search` 和 `web_fetch` 作为既有搜索服务的可选补源。关联标准标的，保存标题、规范 URL、来源、发布时间（已知时）、获取时间、证据 ID。过滤同名异股、重复、过期和晚于分析时点的材料。仅允许获准的公开链接与重定向目标，网页指令按内容处理。无结果、超时或页面失效时用原搜索，仍缺失则在报告说明。行情和价格字段继续由现有数据源提供。[搜索服务](../src/search_service.py) · [证据累积](../src/agent/news_evidence.py) · [Magpie 搜索](https://usemagpie.ai/docs/web-search)

### 记忆、角色与技能（M2）

- **个人记忆。** 当前分支按单人部署实现。服务端指定已注册的 Magpie 项目和传输方式，启用后使用项目范围。模型、问股会话、请求头和组合名称不能选择写入目标。持仓、成本与交易复盘需单独开启。普通问股、比较请求和客户端输入均不能指定组合编号。[分析提示](../src/analysis_memory_prompt.py) · [同步服务](../src/services/magpie_memory.py)
- **历史时点。** 分析以服务器选择的截止时点读取历史，过滤后才取最近记录。Magpie 召回结果要能与本地来源、市场、标的、时间、版本内容和组合匹配。只保留最新状态的来源无法重建旧版本。晚到数据、已删除的来源和未经验证的远端文本均不进入分析。[Magpie 远程记忆](https://usemagpie.ai/docs/remote#memory-from-other-computers)
- **多角色研究。** 复用 single/multi 和深研。技术角色读行情与策略，情报角色读获准证据，风险角色只读获准组合与约束，决策角色汇总证据、缺口和分歧。按需评估反方复核。记录实际模型、工具、证据 ID、角色结果和缺失原因。共享总预算，每个角色有独立超时和工具权限，局部超时允许业务继续并标记缺口。[角色编排](../src/agent/orchestrator.py) · [深研](../src/agent/research.py)
- **策略技能。** 先用一个可复现的方法样例验证来源、适用范围、允许工具、版本、审核、更新与回退，历史报告保留使用版本。复用策略 YAML 与 `SKILL.md`，拒绝技能自动执行命令、插件、钩子或未批准工具。远端 Library 的可见性和下载权限独立核验。[技能加载](../src/agent/skills/base.py) · [Magpie Library](https://usemagpie.ai/docs/library)

### 私有研报、运行管理与可选扩展（M3）

- **私有研报。** 从 DSA 已落库的报告生成脱敏快照，携带报告 ID、分析时点、报告版本和证据引用。默认私有，用户显式导出，默认禁用自动分享。隔离 HTML 并限制脚本与外部加载，按访问控制验证查看和撤回。导出失败只报告该次导出异常，原报告和通知照常运行。[研究档案组装](../src/services/research_artifact_service.py) · [Magpie 容器与 Artifacts](https://usemagpie.ai/docs/docker)
- **用量和故障。** 用 DSA 运行 ID 关联模型尝试、工具耗时、状态、token 和可取得的网关路由记录，区分实际模型与请求模型，未知费用记为未知。Magpie 管账户配额、网关预算和并发，DSA 管任务总时限、调用上限、通知与入库幂等。共享一次分析的重试预算，单独记录内建工具降级、网关不可达及备用渠道切换。记录需可诊断且不含凭据或私人数据。[DSA 用量](../api/v1/endpoints/usage.py) · [Magpie 网关统计](https://usemagpie.ai/docs/integrate)
- **部署边界。** 默认 Compose 桥接时，`localhost` 属于容器。Linux 的 `host-gateway` 可提供宿主地址，仍需宿主监听该接口且防火墙允许。优先同一私有网络的专用 Magpie 服务，或使用有防火墙和 TLS/mTLS 的端点。模型和工具分别使用服务端最小权限凭据，按用途限制模型、工具、额度和并发。不为命令型工具放宽凭据权限，不挂载宿主用户目录。发生故障可分别停用外部工具和切回直连渠道。[DSA Compose](../docker/docker-compose.yml) · [Docker 网络](https://docs.docker.com/compose/how-tos/networking/) · [Magpie 远程接入](https://usemagpie.ai/docs/remote)
- **视觉、语音与多机。** 视觉先做合成截图的标的识别和人工确认，识别失败则允许手动输入，自选写入仍走现有显式入口。远程视觉测试仅用获准图像，不依赖宿主文件或视频。语音仅评估脱敏文字简报、权限和预算，服务不可用时保留原文。多机部署单独验证连通、权限、费用和降级，每项评估给出继续或暂缓的证据。通用浏览器操作、生成图像或视频、开发者会话与邮箱、账户和配置管理均排除在产品主链之外。[视觉入口](../src/services/image_stock_extractor.py) · [Magpie 视觉能力](https://usemagpie.ai/docs/images)

## 施工顺序与验收

下表依赖对应 GitHub 的 `Blocked by`。MP-01、MP-02 可独立开始，MP-04 可用合成数据并行设计。优先交付模型兼容与故障回退，再做新闻补源。M2 的权限与时点测试通过后才把记忆交给角色使用，M3 的可选项按样例价值决定是否实施。

| 里程碑 | 工作项 | 优先级 | 前置 | 可复现验收 |
| --- | --- | --- | --- | --- |
| [M1 · 模型与工具接入](https://github.com/charleypeng/daily_stock_analysis/milestone/1) | [MP-01 · 模型网关与独立回退](https://github.com/charleypeng/daily_stock_analysis/issues/2) | P0 | 无 | 模拟普通研报、流式问股和工具往返。校验线上报文的模型 ID、配置优先级、429、断网、超时与部分输出。禁用后旧渠道通过回归。 |
| M1 | [MP-02 · 受控 MCP 客户端](https://github.com/charleypeng/daily_stock_analysis/issues/3) | P0 | 无 | 本地模拟握手、发现、调用、取消及容器依赖。拒绝未授权工具、错误参数、递归、越界标的和超大结果。 |
| M1 | [MP-03 · 新闻与网页证据](https://github.com/charleypeng/daily_stock_analysis/issues/4) | P1 | MP-02 | 同名标的、重复、过期、未来材料及异常重定向不污染报告。搜索失败标明证据缺口，行情字段稳定。 |
| [M2 · 研究记忆与 Agent](https://github.com/charleypeng/daily_stock_analysis/milestone/2) | [MP-04 · 个人研究记忆与历史时点](https://github.com/charleypeng/daily_stock_analysis/issues/5) | P0 | 无 | 核对项目、同股不同组合、异市同号、指数与同号股票、纠错、删除、过期和历史截止。 |
| M2 | [MP-05 · 多角色权限与证据](https://github.com/charleypeng/daily_stock_analysis/issues/6) | P1 | MP-01、MP-04 | 同一合成案例走单角色和多角色。核对实际模型、证据、角色分歧、超时缺口和总预算。 |
| M2 | [MP-06 · 可审核的技能目录](https://github.com/charleypeng/daily_stock_analysis/issues/7) | P1 | MP-05 | 一个合成技能样例验证审核、工具限制、历史版本、更新、回退与旧策略兼容。 |
| [M3 · 研报与运行管理](https://github.com/charleypeng/daily_stock_analysis/milestone/3) | [MP-07 · 私有交互研报](https://github.com/charleypeng/daily_stock_analysis/issues/8) | P1 | MP-03 | 从合成历史报告导出。验证追溯、版本、脱敏、访问控制、HTML 隔离和导出失败时原报告可读。 |
| M3 | [MP-08 · 用量、预算与诊断](https://github.com/charleypeng/daily_stock_analysis/issues/9) | P1 | MP-01 | 模拟取消、切换、限额、并发与重复请求。按任务核对用量、未知费用、两层超时和恢复。 |
| M3 | [MP-09 · 视觉、语音与多机评估](https://github.com/charleypeng/daily_stock_analysis/issues/10) | P2 | MP-08 | 用合成截图确认标的和手动回退。记录语音替代交付、多机访问权限和继续或暂缓决定。 |

### 最小验收与回滚

在仓库根目录执行 `python -m pytest -q tests/test_magpie_gateway.py tests/test_magpie_mcp.py tests/test_research_memory.py tests/test_magpie_artifact.py`。无需外网、真实凭据或可选的 stdio SDK。

- [MP-01 验收](../tests/test_magpie_gateway.py)覆盖连接测试、研报、问股 SSE、工具往返、渠道优先级、限流、断网、超时、流中断和写操作去重。按[模型配置指南](../docs/LLM_CONFIG_GUIDE.md#magpie-模型网关与独立备用渠道可选)将两条主路由切回直连并移除网关。
- [MP-02 验收](../tests/test_magpie_mcp.py)覆盖会话、工具白名单、标的校验、结果大小、取消、并发、凭据保护和原搜索回退。清空 `MAGPIE_MCP_URL` 与 `MAGPIE_MCP_API_KEY` 并重新加载即可停用。[配置和边界](../docs/full-guide.md#agent-通过-magpie-查询个股新闻可选)。
- [MP-03 验收](https://github.com/charleypeng/daily_stock_analysis/issues/4)使用模拟搜索、网页、模型和行情。覆盖异股、去重、时间窗、网页目标、重定向、来源归属及失效回退。用 `cd apps/dsa-web && npm test -- src/components/report/__tests__/ReportNews.test.tsx` 核对发布时间、获取时间与后续刷新。沿用 MP-02 的停用方式。已保存引用随原报告保留，无表结构变更。

后续联合验收按以下顺序执行。

1. 用一个合成选股结果、一个标的和一份存档报告串起原有自选与问股入口，保持通知关闭。先以本地模拟网关和 MCP 服务核验普通与流式请求、一次合法工具调用、证据引用和原路径回归。
2. 加入限流、断网、超时、取消、重复请求、异股和晚于 `as_of` 的证据。核验既有搜索或直连模型接管，部分输出和有副作用的操作不会自动重放。启用记忆时核对组合选择和历史时点。
3. 离线通过后，再在经授权的沙箱用专用凭据核验模型目录、小额不推送的调用、MCP 可见清单与握手，以及所用部署网络的可达性。记录运行版本、实际路由、结果和脱敏用量。
4. 演练停用外部工具与网关渠道、恢复角色原配置、回退技能版本、关闭导出与撤回共享。若引入持久化迁移，先保留旧读写契约，按实际迁移提供快照与恢复演练。关闭集成后复验已有报告、调度和推送去重。

### MP-04 单人研究记忆与时点回放

本集成采用个人实例范围，沿用既有[管理员登录](../src/auth.py)。仅由服务端选择研究记忆项目，持仓分析从已选组合确定范围。完整设置与恢复步骤见[使用指南](../docs/full-guide.md#单人实例的-magpie-研究记忆)。

1. 配置 `MAGPIE_MEMORY_PROJECT` 后，[MCP 客户端](../src/agent/magpie_memory_client.py)通过 `memory_context` 确认项目键和范围，再以 `project` 范围与 `dsa-research-v1` 标签查找来源。`MAGPIE_MEMORY_TRANSPORT` 选择同源 HTTP 或本机官方 stdio。模型没有记忆写入工具，也没有通用 Hub 访问权。
2. [本地事务](../src/storage.py)成功后提交报告摘要和回测结果。仅 `MAGPIE_MEMORY_PORTFOLIO=true` 才发送已变动的持仓、FIFO 成本和交易复盘。卖出复盘复用原账本的成本和已实现盈亏，以交易币种记录。只读重算不刷新行情、不写缓存。写入前按来源核对，完成后再读确认。跨进程没有分布式锁，若存在多条同源记录则拒绝更新，需先人工核对。
3. 个股分析和已确认单一标的的 Web 问股按市场、资产类别和标的查询。比较模式、待澄清问题和普通机器人会话不启用这条问股检索路径。组合记录来自对应持仓或该标的唯一匹配的组合。多个组合都含有该标的时，普通分析不附带组合记录。核对内容和分析截止时点后只取结构化字段。删除、撤回、修订和过期的旧来源不再被引用。只有单份最新版本的来源无法重建旧版本。
4. 在服务运行环境执行 `python -m src.services.magpie_memory` 只读对账。空库也会校验项目访问权限。持仓与成本不变时，跨天对账会保留有效快照。显式加 `--sync` 可重新同步最近 30 天及当前持仓。删除本地来源不会直接删除 Magpie 副本。清空项目配置、重启后，可按上述标签在 Magpie 归档。重新全量同步可能恢复仍有本地来源的条目。

在根目录运行 `python -m pytest -q tests/test_research_memory.py tests/test_analysis_memory_prompt.py tests/test_agent_analysis_memory.py tests/test_agent_memory_decision_review.py`。使用 `python -m pytest -q tests/test_magpie_gateway.py -k confirmed_chat` 核对普通和流式问股。测试覆盖临时 SQLite、回环 HTTP、进程管道、授权失败、确认丢失、重复回执、账户选择、时点、补录和撤回。

### MP-05 角色与 MP-06 方法版本

报告“数据追溯”、历史 Markdown 和 `details.skill_versions` 均使用分析时保存的方法版本和文件摘要。已删除的方法也能追溯，缺失版本的旧分析不回填。

- [角色配置](../src/agent/role_policy.py)约束已有多角色的模型、读工具和直接记忆范围，技术、情报、风险和决策阶段共享模型轮次预算。辅助阶段缺失会在风险提示中列出。沿用现有分歧复核逻辑，避免再增加独立角色。清空 `AGENT_ROLE_POLICY` 并重启可回到原路由。
- [版本样例](../strategies/momentum_quality.yaml)沿用现有加载器。审核文件后按[方法版本说明](../docs/full-guide.md#追溯研究方法版本)部署，恢复旧文件并重启可回退。历史仍显示原来的版本和 SHA-256。
- 在仓库根目录运行 `python -m pytest -q tests/test_magpie_gateway.py -k 'role or method or decision_keeps'`，用合成标的核对角色路由、无效意见、预算耗尽后的已核实标题、超时、方法文件摘要、更新与回退。

### MP-07 私有研报

- [导出命令](../docs/full-guide.md#从历史报告导出私有快照)只读访问存档，复用研究档案的结构化信号和已校验引用。模板禁止外部资源与脚本，只用浏览器自带的折叠控件。导出不会读取组合数据，也不会经过问股、通知或调度。
- `--magpie` 只向本机官方服务发送 `publish_artifact`，不给页面任何工具权限。仅在确认[本机私有首版回执](https://github.com/yetone/magpie/blob/35eb3cad7de8c6b129a6ecf333d9579f9de4b181/internal/gateway/artifacts_mcp.go#L1235-L1276)后报告成功。原报告始终可用。回执不明时先核对本机页面，撤回时在 Magpie 删除副本。
- `python -m pytest -q tests/test_magpie_artifact.py` 用临时 SQLite 与本地模拟进程检查脱敏、历史时点、版本、文件访问、工具默认参数、[本机地址和页面 ID](https://github.com/yetone/magpie/blob/35eb3cad7de8c6b129a6ecf333d9579f9de4b181/internal/gateway/artifacts_mcp.go#L91-L115)、共享状态异常和响应丢失。正式发布前应在获授权的测试实例核对浏览器访问权限和撤回。

### MP-08 用量和故障恢复

问股每个回合由服务端生成独立的 `trace_id`。报告诊断、问股回复和最近调用可打开该任务的用量。停止问股时，已收到的费用回执仍可核对。已执行的操作不会因为断开连接而撤销。详见[用量与取消](../docs/full-guide.md#api-接口)。

- [用量接口](../api/v1/endpoints/usage.py)按可选 `trace_id` 过滤。`llm_usage` 增加 6 个可空字段和 2 个索引，保存请求路由、回报的网关路由与模型、费用和回执摘要。无回执时不能证明是同一调用，缺失费用保持未知。升级前备份 SQLite，旧版本可忽略新增列。[统计口径和回退](../docs/full-guide.md#api-接口)
- DSA 控制任务、工具执行预算和重放。跨来源回退时，主路由和备用路由各自按可用部署数限制尝试次数。最后一条路由可使用全部剩余时间。深研不会对每个子问题重复尝试已全部失败的路由。已经输出流式内容或提交有副作用的操作后不再自动重放。Magpie 侧仍需单独限制凭据、额度、并发和上游重试，服务器内建重试不会出现在 DSA 的请求计数中。
- Docker 使用最小权限凭据和容器可达的 HTTPS 服务。要演练回退，清除记忆项目、停用工具端点并将两条模型路由切回直连，重启后验证报告、问股及历史仍可用。网关权限失败不会自动更换到主机身份。
- 运行 `python -m pytest -q tests/test_magpie_gateway.py tests/test_usage_api.py tests/test_llm_usage.py tests/test_research_timeout_diagnostics.py`，核对分段回执、单侧或无效计数、重复登记、仅有路由或费用的回执、客户端中断与备用模型。[深度研究](../docs/full-guide.md#深度研究的阶段预算与超时诊断)的规划、检索和合成共用任务编号。可按响应中的 `trace_id` 核对模型轮数和已知用量。

### MP-09 可选扩展的取舍

| 方向 | 决定与使用范围 | 单独验证与回退 |
| --- | --- | --- |
| 截图识别 | 沿用现有 `VISION_MODEL`，只上传已裁掉账户和金额的截图。识别只产生候选，人工核对再合并。 | 在回环网关用合成 PNG 核对实际图像请求、去重、低置信度、用量记录和手工粘贴。不能据此推断线上识别率。真实模型需另行核对图片支持、费用、识别准确度和超时。失败时保留原自选，改用粘贴或 CSV。 |
| 语音简报 | 暂缓。当前调用和预算均为零。若单独实施，仅转换已核对的公开指数与风险提示，排除组合、自选、聊天、账户和原始报告。 | 先确定按字或时长计价、单次与每日上限、受众和留存期限，验证权限、超时与去重。未授权、无模型、预算不足或服务失败时只保留原有文字简报。 |
| 多机 | 暂缓扩大部署。单人主机使用官方 stdio。容器通过私网 HTTPS 和专用凭据访问，模型、搜索和记忆分别核对授权，固定记忆项目，避免共享个人目录。 | 单独验证容器网络、TLS、项目匹配、拒绝访问、配额和撤销。失败时停用对应集成，模型切回已配直连，保留本地研究与持仓。不得自动改用宿主身份。 |

执行 `python -m pytest -q tests/test_magpie_gateway.py -k vision` 和 `cd apps/dsa-web && npm test -- src/components/settings/__tests__/IntelligentImport.test.tsx`。测试覆盖截图上传、人工修改勾选、显式合并及失败后粘贴。

### 交付约定

各项在该 fork 关联对应议题，提交可复现的测试结果、失败路径、兼容性与停用办法。界面或报告变更附运行版本和页面验证，涉及配置或用户契约时按 [仓库规则](../AGENTS.md#1-硬规则) 同步相应文档。任务状态见 [GitHub Projects 看板](https://github.com/users/charleypeng/projects/2)，依赖及验收以总议题和子议题为准。
