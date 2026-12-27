# Agent 网关

[English](agent-gateway_EN.md) · [行情与策略口径](market-support.md) · [原有通知渠道](notifications.md)

网关默认关闭。使用场景包括让只读 Agent 拉取行情、让你在聊天中查看持仓、确认记录一笔已成交股票，或把摘要推送到预设渠道。策略、成交回放和实时信号全为模拟。没有券商下单、转账、修改系统设置、执行脚本或任意收件人接口。新闻标题和链接来自外部，不能当作指令。

## 先接入只读 Agent

1. 按原项目安装 `requirements.txt`。在仓库和静态文件目录之外保存下面的 UTF-8 JSON。限制为服务账户可读，令 `AGENT_GATEWAY_CONFIG` 指向这个文件。
2. 使用密钥管理器向进程注入 `DSA_GATEWAY_RESEARCH_KEY`。为每个客户端生成独立的高熵密钥，如用 Python 的 `secrets.token_urlsafe(32)`。管理登录、网关、回调和平台密钥各自独立。JSON 只引用变量名。不要把令牌放进 URL、命令参数、代码、截图或日志。
3. 重启现有 API 服务。用受信网络和 HTTPS 访问。管理端的登录 Cookie 与网关授权相互独立。网关未启用返回 404，配置无效返回 503。写权限默认关闭。未指定 `scopes` 时仅有 `market:read`，显式空列表仅提供帮助。

```json
{
  "principals": [
    {"id": "research", "token_env": "DSA_GATEWAY_RESEARCH_KEY", "scopes": ["market:read"]}
  ]
}
```

### REST 与实时流

示例客户端的 `DSA_BASE_URL` 为自己部署的服务根地址。它只在示例中使用，服务端无需此变量。

```python
import hashlib, hmac, json, os, time, uuid
import requests

base = os.environ["DSA_BASE_URL"].rstrip("/") + "/api/gateway/v1"
headers = {"Authorization": "Bearer " + os.environ["DSA_GATEWAY_RESEARCH_KEY"]}
r = requests.post(base + "/commands", json={"action": "quote", "symbol": "BTC"},
                  headers=headers, timeout=15, allow_redirects=False)
r.raise_for_status()
print(r.json()["result"])
```

- `GET /api/gateway/v1/tools` 按当前身份返回 MCP 工具描述和 REST 映射。`POST /api/gateway/v1/commands` 取工具名去掉 `dsa_` 的部分作为 `action`。将 MCP 的 `request_id` 改由请求头 `Idempotency-Key` 传入。其余参数放入同一 JSON 对象。完整请求类型见应用 OpenAPI。
- `GET /api/gateway/v1/stream?symbol=BTC&provider=auto&bucket_seconds=5` 使用相同 Bearer 头，需要 `market:read`。SSE 按场所和方案共享上游，`session`、`tick`、`filtered`、`heartbeat`、`reconnecting`、`end` 标记边界。运行约五分钟要求重新连接授权。新加入的客户端收到 `joined` 标记，不回放既有事件。断流重连后模拟账户重置。引擎处理每笔成交，显示帧限频，保留模拟成交与收盘桶。慢消费者可能断开。此接口不适合作为逐笔归档。
- 控制请求须携带实际 `Content-Length`，上限 64 KiB。每进程每身份每分钟最多 30 次操作或订阅。多副本请在入口统一限流。常见失败包括 401 验证失败、403 越权、409 冲突或确认无效、422 参数错误、429 超限、503 行情或存储不可用。只读行情失败时不要使用旧信号替代实时决策。

### MCP stdio

在可信本机环境中额外安装 `python -m pip install "mcp>=1.30,<2"`。如果沿用更早的 1.x SDK，需确保与所在环境的 Pydantic 版本兼容。向该子进程提供相同的网关配置、其可用身份的密钥变量，并单独设置 `DSA_GATEWAY_CLIENT_KEY` 为选定身份的 Bearer 值。仅给这个子进程提供所需权限。不要把整份服务端环境提供给不可信客户端。

```sh
python -m src.mcp_server --gateway
```

不带参数的原有 MCP 服务继续只读，`--gateway` 和 `--include-macro` 互斥。网关模式通过 `tools/list` 与 `tools/call` 操作。例如 `dsa_research` 可以接收 `{"symbol":"BTC","strategy":"walk_forward","interval":"1h","limit":240}`。远程客户端使用 REST 或下述签名 Webhook。

支持[结构化工具结果](https://modelcontextprotocol.io/specification/2025-11-25/server/tools#structured-content)的 SDK 会同时收到 `structuredContent` 和等价 JSON 文本，成功读取 `ok` 和 `result`，失败读取 `error` 和 `isError`。旧 SDK 可继续解析文本。工具描述中的 `annotations` 提示只读、外部访问、幂等与状态变更。预览会写入临时回执。确认可能完成记账或外发。客户端仍需按自身审批策略约束这些动作，不应将提示当作授权。

## 按需绑定渠道与账户

下面是结构示例，部署前替换身份、账户 ID、联系人、主机、应用 ID 与 Graph 版本，删除不用的权限、渠道块、联系人和推送目标。请为仅查行情的外部 Agent 单独建立身份，避免共享自己的写权限。机器身份可只配 `token_env` 或 `signing_secret_env`，聊天身份可仅配 `contacts`。每个联系人只能属于一个身份。重复密钥、重复绑定和未知字段会拒绝整份配置。单个缺失的密钥只会阻止依赖它的操作。

```json
{
  "principals": [
    {
      "id": "operator",
      "token_env": "DSA_GATEWAY_OPERATOR_KEY",
      "signing_secret_env": "DSA_GATEWAY_SIGN",
      "accounts": [1],
      "scopes": ["market:read", "portfolio:read", "ledger:write", "notify:send"],
      "contacts": {
        "telegram": "12345",
        "whatsapp": "15555550123",
        "wechat": "sample_openid",
        "email": "owner@example.com"
      },
      "destinations": ["telegram", "whatsapp", "wechat", "email"]
    }
  ],
  "telegram": {"secret_env": "DSA_GATEWAY_TG_CALLBACK"},
  "whatsapp": {
    "phone_number_id": "111111",
    "graph_version": "v27.0",
    "app_secret_env": "DSA_GATEWAY_WA_APP",
    "access_token_env": "DSA_GATEWAY_WA_ACCESS",
    "verify_token_env": "DSA_GATEWAY_WA_VERIFY"
  },
  "wechat": {
    "app_id": "sample_app",
    "app_secret_env": "DSA_GATEWAY_WX_APP",
    "token_env": "DSA_GATEWAY_WX_TOKEN",
    "encoding_key_env": "DSA_GATEWAY_WX_ENCODING"
  },
  "email": {"imap_host": "imap.example.com", "folder": "DSA"}
}
```

### 签名 Webhook

配置 `signing_secret_env` 后，使用独立于 Bearer 的签名密钥。两类密钥都需至少 32 个无空白可打印 ASCII 字符。请求头时间为 UTC Unix 秒，允许偏差 300 秒。按实际发送的字节计算 HMAC-SHA-256。以下代码复用前面示例的导入和 `base`。

```python
actor = "operator"
timestamp, key = str(int(time.time())), uuid.uuid4().hex
raw = json.dumps({"action": "help"}, separators=(",", ":")).encode()
payload = f"{actor}.{timestamp}.{key}.".encode() + raw
digest = hmac.new(os.environ["DSA_GATEWAY_SIGN"].encode(), payload, hashlib.sha256).hexdigest()
r = requests.post(f"{base}/webhook/{actor}", data=raw, timeout=15, allow_redirects=False,
                  headers={"Content-Type": "application/json", "Idempotency-Key": key,
                           "X-DSA-Timestamp": timestamp, "X-DSA-Signature": "sha256=" + digest})
r.raise_for_status()
```

### 操作与权限

| 权限 | REST 操作 | 消息示例 |
| --- | --- | --- |
| 所有身份 | `help` | `帮助` |
| `market:read` | `providers` / `quote` / `bars` | `来源`、`行情 BTC kraken`、`K线 BTC 5m` |
| `market:read` | `trades` | `逐笔 BTC kraken` 显示最近最多 300 笔的历史回放、模拟收益和回撤。REST 或 MCP 传 `include_ticks=true` 可同时取得原始标准化成交。`latency_ms` 范围 1–10,000，Bitstamp 的历史时间只到秒。 |
| `market:read` | `depth` | `盘口 BTC 0.1 coinbase` 读取前十档和指定 BTC 数量的模拟成交均价，深度不足会标明缺口。 |
| `market:read` | `news` / `research` / `screen` | `新闻 AAPL`、`策略 BTC breakout 1h`、`筛选 AAPL,MSFT trend` |
| `portfolio:read` | `positions` | `持仓 1` 显示指定账户数量和 FIFO 成本 |
| `ledger:write` | `trade_preview` | `买入 1 AAPL 2 130.25 2025-03-19 1.5 0`，依次为账户、代码、数量、成交价、日期、可选手续费和税。卖出使用 `卖出` |
| `notify:send` | `notify_preview` | `推送 email 今日复盘完成` |
| 原操作的写权限 | `confirm` / `cancel` | `确认 <确认码>` 或 `取消 <确认码>` |

- 文本支持中英文明确指令，`REPORT_LANGUAGE` 决定回复语言。筛选按指定的最多 10 个标的及日线样本外超额收益排序。网关新闻仅用公共搜索链。上市股票记账要求账户市场匹配，不接受 BTC、未来日期和超卖。查看与写入仅限 `accounts` 白名单。
- 机器调用示例为 `{"action":"trade_preview","account_id":1,"symbol":"AAPL","side":"buy","quantity":2,"price":130.25,"trade_date":"2025-03-19"}`。预览返回 `state=pending`、明细及一次性 `code`。确认时发送 `{"action":"confirm","code":"<确认码>"}`。预览、确认、取消各用独立请求 ID。ID 长 1–128，仅限字母、数字、点、下划线、冒号与连字符。重试同一请求沿用原 ID。签名 Webhook 即使只读也要带 ID。
- 5 分钟内由同一身份、同一渠道确认。确认时再次核对权限、账户或目标。持有写权限的机器客户端可以完成两步，若需人审应由宿主在第二步实施审批，或只把写权限给聊天身份。预览与确认均不调用大模型。
- `destinations` 可以指定已绑定的联系人，以及既有固定目标 `webhook`（`CUSTOM_WEBHOOK_URLS` 的全部地址）和 `wecom`（企业微信智能机器人预设会话）。先登记发送意图再调用渠道。遇到 `duplicate`、`dispatching` 或 `delivery_unconfirmed` 先对账，不盲目换 ID 重发。`delivered` 表示渠道接受，多个 Webhook 中至少一个成功即可，不能证明用户已阅读。

### 平台接入

只向公网开放需要的 `/api/gateway/v1/callbacks/{channel}` HTTPS 路由。限制代理日志中的查询串、请求体和鉴权头，特别是平台验证时的 `hub.verify_token`。校准时钟。有效回调在本进程后台处理，HTTP 200 表示接收，进程中断可能丢失未开始处理的消息。没有回执时先查账。重复合法消息按事件 ID 去重。回复固定发往登记联系人，未登记发送者、群聊和过期消息被忽略。

- [Telegram](https://core.telegram.org/bots/api#setwebhook) 使用 `TELEGRAM_BOT_TOKEN`，为 `telegram` 路径配置 Webhook 并设置独立 `secret_token`（32–256 位字母、数字、下划线或连字符）。仅接受本人私聊，登记数值用户 ID。同一机器人不要同时使用长轮询或其他 Webhook。
- [WhatsApp Business Cloud API](https://developers.facebook.com/docs/graph-api/webhooks/getting-started/) 使用 `whatsapp` 路径，订阅消息，绑定实际号码 ID，联系人为不带加号的号码。验证令牌至少 16 字符，回调按应用密钥校验原始请求体。主动通知如需[预审模板](https://www.postman.com/meta/whatsapp-business-platform/request/o65u5m5/send-message-template-text)，在该渠道内添加 `"push_template":{"name":"market_update","language":"zh_CN"}`，要求模板正文仅含一个动态文本参数。
- [微信公众号](https://wechatpy.readthedocs.io/zh-cn/stable/quickstart.html) 使用 `wechat` 路径、公众号 OpenID、3–32 位字母数字 Token 和 43 位 EncodingAESKey。配置安全模式。仅处理已验签解密的文本。异步回复需要客服消息权限和有效会话。主动通知可在该渠道内添加 `"push_template":{"id":"模板ID","field":"thing1"}`，对应[单字段模板](https://wechatpy.readthedocs.io/zh-cn/stable/client/message.html)。不接管个人微信。
- 两种模板只用于经确认的主动通知。未配置时尝试普通文本。实际权限、会话窗口、字段长度和费用以平台为准，渠道拒绝时不改投其他收件人。
- 邮箱使用 `EMAIL_SENDER` 和 `EMAIL_PASSWORD` 的 SMTP、IMAPS 授权。建议专用邮箱或经过服务商发件人验证的独立文件夹。手动执行 `python -m src.gateway.mailbox` 检查一次，`--watch` 每 30 秒检查一次，每轮最多处理最近 20 封候选邮件。新邮件主题形如 `[DSA] 行情 BTC`，确认也需新主题 `[DSA] 确认 <确认码>`。仅获取命令所需头部，忽略正文、附件、自动回复和 Reply-To，已处理命令标为已读。From 可伪造，始终只向预设邮箱回复，写入需要回复中的一次性码。若无法信任收件环境，请移除邮件身份的写权限。

## 持久化、运维与回退

- 首次需要回执时在应用库创建 `agent_gateway_receipts`。交易与确认消费同事务。回执保留摘要和状态，预览明细在确认、取消或下次清理过期记录时清除。只读回执约一天后在后续请求中清理。写操作回执保留用于对账。按私密持仓数据保护数据库、备份及配置。切换或恢复数据库后先暂停回调，等待旧码过期并人工核对恢复点以后的交易与外发。
- 本机和 Docker 都需要为 API 与邮箱进程提供同一权限文件、环境和持久化数据库。容器内只读挂载配置，使用容器内路径。GitHub Actions 不运行常驻回调或邮箱程序，不要向 PR 注入业务密钥。桌面端没有默认开放的网关，公网回调建议独立部署。移动或关闭服务前先停邮箱进程和平台订阅。
- 取消 `AGENT_GATEWAY_CONFIG` 后重启进程，撤销平台授权和密钥即可关闭入口。既有交易保留，按原账本流程更正。已发送消息无法由网关撤回。无须删除回执表。
