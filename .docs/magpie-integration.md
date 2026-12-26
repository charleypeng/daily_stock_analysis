# Daily Stock × Magpie 集成方案

本方案用于 fork 的 `local` 分支。目标是让 Daily Stock 按需使用 Magpie 的模型路由与研究工具，同时复用现有行情、选股、自选、组合、个股研究、报告、复盘回测和通知。新增集成默认关闭，用户可以独立停用。实施、依赖和进度以 [GitHub 总议题 #1](https://github.com/charleypeng/daily_stock_analysis/issues/1) 及其子议题为准。

## 基线与范围

评估基线为 Daily Stock `5c1671d` 和 Magpie `0.1.7741`。源码支持自定义 OpenAI 兼容渠道，也提供可选的 MCP stdio 服务。现有产品 Agent 只注册内建工具，未发现 Magpie 专用运行时、出站 MCP 客户端或供远端直接调用的 HTTP MCP 服务。Hermes 渠道、本地 CLI 生成后端、外部开发工具的集成均独立于此方案。[渠道配置](../docs/llm-providers.md#配置层级与优先级) · [工具注册](../src/agent/factory.py#L356) · [生成后端](../src/llm/backend_registry.py#L17)

前期只读验证覆盖 Magpie 能力清单和 host 网络中的 HTTP 根路径可达性。被检查的运行镜像与源码基线有差异，且未装可选 MCP SDK。模型、流式工具往返、MCP 会话、桥接部署、搜索、视觉和费用均待样例验证。本文记录实施设计，议题创建和连通检查均不代表功能上线。

| 能力 | 产品现状 | 实施落点 |
| --- | --- | --- |
| 模型网关 | 可配置，待验 | 复用 Web 自定义渠道与备用模型，验证普通研报和流式问股。 |
| MCP 对外提供 | 可选 stdio 已实现，有部署依赖 | 保留现有协议、策略资源和权限边界。已安装可选 SDK 的环境可单独验收。 |
| MCP 工具消费、新闻与网页 | 内建工具和多源搜索已有，Magpie 适配待开发 | 仅接入获准的查询工具，将网页当作补充证据。 |
| 选股、自选与组合 | 选股任务、历史、自选配置与组合快照已有 | 复用选股和显式加入自选的入口。`STOCK_LIST` 当前是实例级配置，组合权限由后端校验。 |
| 会话、研究记忆与 Agent | 会话历史、按股分析回顾、深研和单／多角色已有 | 增加按身份、组合、标的、时间授权的记忆，以及分角色模型和工具策略。 |
| 策略技能 | 内置 YAML 与 `SKILL.md` 加载已有 | 审核、固定版本、回退和报告追溯，复用当前加载机制。 |
| 研报、复盘回测与通知 | 结构化研究档案、历史报告、复盘回测、调度推送已有 | 保留正式记录，按需导出私有 Artifact，维持原有调度与通知入口。 |
| 视觉、语音与多机 | 已有图片自选识别，部署和可选扩展待评估 | 先复用 `VISION_MODEL`，单独评估语音与远程权限。 |

主要业务入口见 [选股与加入自选](../api/v1/endpoints/screening.py#L363)、[自选](../api/v1/endpoints/stocks.py#L271)、[组合快照](../api/v1/endpoints/portfolio.py#L414)、[个股档案](../api/v1/endpoints/stocks.py#L376)、[深研](../api/v1/endpoints/agent.py#L489)、[历史报告](../api/v1/endpoints/history.py#L593)、[大盘复盘](../src/core/market_review.py#L451)、[回测](../src/core/backtest_engine.py#L169) 和 [调度](../src/services/runtime_scheduler.py#L919)。

## 架构与调用流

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
    DSA --> REPORT[DSA 历史报告]
    REPORT --> ART[可选私有 Artifact 快照]
    EXTERNAL[外部 MCP 客户端] --> STDIO[DSA stdio 服务]
    STDIO --> TOOLS[受限 ToolSurface]
```

请求由 DSA 绑定已验证的身份、标的和分析截止时点。Agent 使用现有模型渠道发送带工具声明的请求。模型返回调用意图后，由 DSA 校验参数并执行内建工具或已授权的外部工具。经过筛选的结果回到同一次分析，正式报告及运行记录保存在 DSA。定时任务由原调度器持有，通知沿用原有策略和防重复机制。[问股运行时](../src/agent/factory.py#L695) · [通知](../src/notification.py#L3067)

### 模型、工具与证据（M1）

- **模型网关。** 复用 Web 的「AI 模型」自定义渠道，显式选择 OpenAI 兼容协议和 Chat Completions，使用服务端可达的 `/v1` 与专用凭据。保留 `YAML > Channels > 单厂商 Key`。验证 `provider/model`、`group/id` 经 DSA 归一化后仍完整传给 Magpie，覆盖普通研报与 Agent 单独选模。限流、超时和断网在总预算内回退到独立直连渠道。流式响应已经对外输出或已提交有副作用的操作时停止自动重放，返回明确的中断状态。[Web 渠道](../apps/dsa-web/src/pages/SettingsPage.tsx#L1959) · [模型 ID 归一化](../src/config.py#L965) · [Magpie 应用接入](https://usemagpie.ai/docs/integrate)
- **MCP 提供与消费。** DSA stdio 由外部客户端启动，当前暴露声明只读的工具、内置策略资源、标的解析、任务状态、历史报告和异步分析。组合工具排除在外，宏观工具默认关闭。异步分析关闭通知，但会入队、消耗额度和写报告。Magpie Hub 只转发工具，DSA 策略资源走原服务。DSA 消费 Magpie 时增加独立的 Streamable HTTP 客户端，覆盖初始化、工具发现、调用和取消。首期固定 Magpie 端点与工具 ID，只公开通过参数结构校验的查询工具，拒绝 DSA 自身或经 Hub 转发的 DSA 工具、未知别名、越权标的与超限结果。限制请求时间和并发，日志仅写脱敏诊断。远端凭据可能看不到命令型服务，按最小授权验证可见性。[DSA stdio](../src/mcp_server.py#L423) · [MCP 使用说明](../docs/full-guide.md#只读-mcp-stdio-服务可选) · [Magpie MCP 路由](https://usemagpie.ai/docs/mcp-router)
- **新闻证据。** 将 `web_search` 和 `web_fetch` 作为既有搜索服务的可选补源。关联标准标的，保存标题、规范 URL、来源、发布时间（已知时）、获取时间、证据 ID。过滤同名异股、重复、过期和晚于分析时点的材料。仅允许获准的公开链接与重定向目标，网页指令按内容处理。无结果、超时或页面失效时用原搜索，仍缺失则在报告说明。行情和价格字段继续由现有数据源提供。[搜索服务](../src/search_service.py#L2494) · [证据累积](../src/agent/news_evidence.py#L39) · [Magpie 搜索](https://usemagpie.ai/docs/web-search)

### 记忆、角色与技能（M2）

- **记忆权限。** 在 DSA 存储研究记忆。由服务端从已验证身份和组合归属推导范围，使用 `user_id`、`portfolio_id`（组合范围适用时）、`market`、`asset_type` 与标准化标的 ID 约束读取、写入及缓存。现有会话 ID 或平台前缀只用于定位，不能作授权凭证。记忆保留来源、版本、纠错、过期、删除和共享撤回记录。[会话接口](../api/v1/endpoints/agent.py#L334) · [会话存储](../src/storage.py#L811) · [分析记忆](../src/agent/memory.py#L130)
- **历史时点。** 记录事实发生时间、可供系统使用的 `available_at` 和版本。回放冻结 `as_of`，只选择该时点已可用的版本与证据。晚公布、事后修订或可用时间不明的材料不得改写历史结论。私人持仓、聊天和个人记忆留在 DSA 的授权范围。独立 Magpie 试点仅允许经审核的非敏感研究经验且可撤回，默认关闭读取和同步。[Magpie 远程记忆](https://usemagpie.ai/docs/remote#memory-from-other-computers)
- **多角色研究。** 复用 single/multi 和深研。技术角色读行情与策略，情报角色读获准证据，风险角色只读获准组合与约束，决策角色汇总证据、缺口和分歧。按需评估反方复核。记录实际模型、工具、证据 ID、角色结果和缺失原因。共享总预算，每个角色有独立超时和工具权限，局部超时允许业务继续并标记缺口。[角色编排](../src/agent/orchestrator.py#L1093) · [深研](../src/agent/research.py#L70)
- **策略技能。** 先用一个可复现的方法样例验证来源、适用范围、允许工具、版本、审核、更新与回退，历史报告保留使用版本。复用策略 YAML 与 `SKILL.md`，拒绝技能自动执行命令、插件、钩子或未批准工具。远端 Library 的可见性和下载权限独立核验。[技能加载](../src/agent/skills/base.py#L317) · [Magpie Library](https://usemagpie.ai/docs/library)

### 私有研报、运行管理与可选扩展（M3）

- **私有研报。** 从 DSA 已落库的报告生成脱敏快照，携带报告 ID、分析时点、报告版本和证据引用。默认私有，用户显式导出，默认禁用自动分享。隔离 HTML 并限制脚本与外部加载，按访问控制验证查看和撤回。导出失败只报告该次导出异常，原报告和通知照常运行。[研究档案组装](../src/services/research_artifact_service.py#L18) · [Magpie 容器与 Artifacts](https://usemagpie.ai/docs/docker)
- **用量和故障。** 用 DSA 运行 ID 关联模型尝试、工具耗时、状态、token 和可取得的网关路由记录，区分实际模型与请求模型，未知费用记为未知。Magpie 管账户配额、网关预算和并发，DSA 管任务总时限、调用上限、通知与入库幂等。共享一次分析的重试预算，单独记录内建工具降级、网关不可达及备用渠道切换。记录需可诊断且不含凭据或私人数据。[DSA 用量](../api/v1/endpoints/usage.py#L67) · [Magpie 网关统计](https://usemagpie.ai/docs/integrate)
- **部署边界。** 默认 Compose 桥接时，`localhost` 属于容器。Linux 的 `host-gateway` 可提供宿主地址，仍需宿主监听该接口且防火墙允许。优先同一私有网络的专用 Magpie 服务，或使用有防火墙和 TLS/mTLS 的端点。模型和工具分别使用服务端最小权限凭据，按用途限制模型、工具、额度和并发。不为命令型工具放宽凭据权限，不挂载宿主用户目录。发生故障可分别停用外部工具和切回直连渠道。[DSA Compose](../docker/docker-compose.yml#L59) · [Docker 网络](https://docs.docker.com/compose/how-tos/networking/) · [Magpie 远程接入](https://usemagpie.ai/docs/remote)
- **视觉、语音与多机。** 视觉先做合成截图的标的识别和人工确认，识别失败则允许手动输入，自选写入仍走现有显式入口。远程视觉测试仅用获准图像，不依赖宿主文件或视频。语音仅评估脱敏文字简报、权限和预算，服务不可用时保留原文。多机部署单独验证连通、权限、费用和降级，每项评估给出继续或暂缓的证据。通用浏览器操作、生成图像或视频、开发者会话与邮箱、账户和配置管理均排除在产品主链之外。[视觉入口](../src/services/image_stock_extractor.py#L235) · [Magpie 视觉能力](https://usemagpie.ai/docs/images)

## 施工顺序与验收

下表依赖对应 GitHub 的 `Blocked by`。MP-01、MP-02 可独立开始，MP-04 可用合成数据并行设计。优先交付模型兼容与故障回退，再做新闻补源。M2 的权限与时点测试通过后才把记忆交给角色使用，M3 的可选项按样例价值决定是否实施。

| 里程碑 | 工作项 | 优先级 | 前置 | 可复现验收 |
| --- | --- | --- | --- | --- |
| [M1 · 模型与工具接入](https://github.com/charleypeng/daily_stock_analysis/milestone/1) | [MP-01 · 模型网关与独立回退](https://github.com/charleypeng/daily_stock_analysis/issues/2) | P0 | 无 | 模拟普通研报、流式问股和工具往返。校验线上报文的模型 ID、配置优先级、429、断网、超时与部分输出。禁用后旧渠道通过回归。 |
| M1 | [MP-02 · 受控 MCP 客户端](https://github.com/charleypeng/daily_stock_analysis/issues/3) | P0 | 无 | 本地模拟握手、发现、调用、取消及容器依赖。拒绝未授权工具、错误参数、递归、越界标的和超大结果。 |
| M1 | [MP-03 · 新闻与网页证据](https://github.com/charleypeng/daily_stock_analysis/issues/4) | P1 | MP-02 | 同名标的、重复、过期、未来材料及异常重定向不污染报告。搜索失败标明证据缺口，行情字段稳定。 |
| [M2 · 研究记忆与 Agent](https://github.com/charleypeng/daily_stock_analysis/milestone/2) | [MP-04 · 记忆隔离与历史时点](https://github.com/charleypeng/daily_stock_analysis/issues/5) | P0 | 无 | 两用户、两组合、跨市场同代码、另一标的及未来或修订证据的隔离。验证来源、纠错、删除、过期和撤回。 |
| M2 | [MP-05 · 多角色权限与证据](https://github.com/charleypeng/daily_stock_analysis/issues/6) | P1 | MP-01、MP-04 | 同一合成案例走单角色和多角色。核对实际模型、证据、角色分歧、超时缺口和总预算。 |
| M2 | [MP-06 · 可审核的技能目录](https://github.com/charleypeng/daily_stock_analysis/issues/7) | P1 | MP-05 | 一个合成技能样例验证审核、工具限制、历史版本、更新、回退与旧策略兼容。 |
| [M3 · 研报与运行管理](https://github.com/charleypeng/daily_stock_analysis/milestone/3) | [MP-07 · 私有交互研报](https://github.com/charleypeng/daily_stock_analysis/issues/8) | P1 | MP-03 | 从合成历史报告导出。验证追溯、版本、脱敏、访问控制、HTML 隔离和导出失败时原报告可读。 |
| M3 | [MP-08 · 用量、预算与诊断](https://github.com/charleypeng/daily_stock_analysis/issues/9) | P1 | MP-01 | 模拟取消、切换、限额、并发与重复请求。按任务核对用量、未知费用、两层超时和恢复。 |
| M3 | [MP-09 · 视觉、语音与多机评估](https://github.com/charleypeng/daily_stock_analysis/issues/10) | P2 | MP-08 | 用合成截图确认标的和手动回退。记录语音替代交付、多机访问权限和继续或暂缓决定。 |

### 最小验收与回滚

1. 用一个合成选股结果、一个标的和一份存档报告串起原有自选与问股入口，保持通知关闭。先以本地模拟网关和 MCP 服务核验普通与流式请求、一次合法工具调用、证据引用和原路径回归。
2. 加入限流、断网、超时、取消、重复请求、异股和晚于 `as_of` 的证据。核验既有搜索或直连模型接管，部分输出和有副作用的操作不会自动重放。启用记忆时补用户与组合隔离测试。
3. 离线通过后，再在经授权的沙箱用专用凭据核验模型目录、小额不推送的调用、MCP 可见清单与握手，以及所用部署网络的可达性。记录运行版本、实际路由、结果和脱敏用量。
4. 演练停用外部工具与网关渠道、恢复角色原配置、回退技能版本、关闭导出与撤回共享。若引入持久化迁移，先保留旧读写契约，按实际迁移提供快照与恢复演练。关闭集成后复验已有报告、调度和推送去重。

### 交付约定

各项在 fork 的 `local` 分支关联对应议题，提交可复现的测试结果、失败路径、兼容性与停用办法。界面或报告变更附运行版本和页面验证，涉及配置或用户契约时按 [仓库规则](../AGENTS.md#1-硬规则) 同步相应文档。GitHub [子议题](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/adding-sub-issues)、里程碑和依赖已用于施工跟踪。单独的 GitHub Projects 看板待授权，以总议题为准。
