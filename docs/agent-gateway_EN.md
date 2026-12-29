# Agent gateway

[中文](agent-gateway.md) · [Market and research conventions](market-support_EN.md) · [Existing notifications](notifications_EN.md)

The gateway is off by default. A market reader can retrieve data for analysis, while a separately authorized owner can review holdings, record a completed stock trade or push a summary to a provisioned destination. All strategy studies, trade replays and streaming signals are simulations. There are no broker orders, transfers, arbitrary recipients, configuration writes or script execution. Treat news titles and links as untrusted data.

## Start with a read-only identity

1. Install the project’s `requirements.txt`. Store the UTF-8 JSON below outside the checkout and static assets. Restrict read access to the service account. Set `AGENT_GATEWAY_CONFIG` to the file path.
2. Provision `DSA_GATEWAY_RESEARCH_KEY` from a secret manager. Generate independent high-entropy values, for example with Python’s `secrets.token_urlsafe(32)`. Keep admin, bearer, signing and platform secrets separate. JSON references environment names only. Keep credentials out of URLs, command arguments, source control, screenshots and logs.
3. Restart the existing API service. Use HTTPS on trusted networks. Browser login cookies and gateway credentials are independent. Disabled routes return 404, invalid configuration returns 503. Omitting `scopes` grants only `market:read`. An explicit empty list grants only help.

```json
{
  "principals": [
    {"id": "research", "token_env": "DSA_GATEWAY_RESEARCH_KEY", "scopes": ["market:read"]}
  ]
}
```

### REST and live data

In these client examples `DSA_BASE_URL` is the root URL of your deployment. The server does not use it.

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

- `GET /api/gateway/v1/tools` returns MCP descriptors and REST mapping for the current identity. To use `POST /api/gateway/v1/commands`, remove the `dsa_` prefix and set `action` to the remaining name. Pass MCP’s `request_id` as the `Idempotency-Key` header. Put the remaining arguments alongside `action` in the JSON object. See the application’s OpenAPI schema.
- `GET /api/gateway/v1/stream?symbol=BTC&provider=auto&bucket_seconds=5` requires the same bearer header and `market:read`. SSE clients share a producer by venue and plan. Events include `session`, `tick`, `filtered`, `heartbeat`, `reconnecting` and `end`. Reconnect with current credentials after about five minutes. Late subscribers receive `joined` and no historical events. A venue reconnection resets the paper account. The engine consumes every trade, sampling display frames while preserving fills and bucket closes. Slow consumers can be disconnected. Do not use the display stream as a tick archive.
- Command and callback POSTs require an accurate `Content-Length` up to 64 KiB. The per-process limit is 30 operations or stream subscriptions per identity per minute. Use centralized ingress limits for multiple replicas. Errors include 401 for authentication, 403 for scope, 409 for conflicts or invalid approval, 422 for invalid arguments, 429 for rate limits and 503 for unavailable data or storage. Check timestamps and quality before interpreting a signal.

### MCP stdio

On a trusted machine, install `python -m pip install "mcp>=1.30,<2"`. If retaining an earlier 1.x SDK, use a compatible Pydantic version. Supply that child process with the configuration, its selected identity’s secret variable and `DSA_GATEWAY_CLIENT_KEY` equal to that identity’s bearer value. Limit the child to the permissions it needs. Never distribute a server environment to untrusted clients.

```sh
python -m src.mcp_server --gateway
```

The original server remains read-only when run without arguments. `--gateway` and `--include-macro` are mutually exclusive. Use `tools/list` and `tools/call`. For example `dsa_research` accepts `{"symbol":"BTC","strategy":"walk_forward","interval":"1h","limit":240}`. Remote clients can use REST or signed webhooks.

SDKs that support [structured tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools#structured-content) receive `structuredContent` plus equivalent JSON text. Read `ok` and `result` on success, `error` and `isError` on failure. Older SDKs can parse the text. Tool `annotations` hint at reads, external access, idempotency and state changes. Previews store temporary receipts. Confirmation can record trades or send messages. Always apply the host's approval policy independently of hints.

## Configure accounts and channels as needed

Replace sample identities, account IDs, contacts, host, application IDs and Graph version. Remove unused permissions, contacts, channel blocks and destinations. Give external research clients separate read-only identities. Machine clients can have just `token_env` or `signing_secret_env`. Messaging identities can have just `contacts`. Each contact belongs to one identity. Duplicate secrets or bindings and unknown fields invalidate the configuration. An absent credential disables only operations depending on it.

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

### Signed webhooks

Configure `signing_secret_env`. Both signing and bearer keys require at least 32 printable ASCII characters without whitespace. Use independent secrets. The timestamp is Unix time in seconds with 300 seconds of allowed skew. Compute HMAC-SHA-256 over the actual bytes sent. The following snippet reuses the imports and `base` from the example above.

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

### Actions and scopes

| Scope | REST action | Message |
| --- | --- | --- |
| All | `help` | `help` |
| `market:read` | `providers` / `quote` / `bars` | `providers`, `quote BTC kraken`, `bars BTC 5m` |
| `market:read` | `trades` | `trades BTC kraken` returns a paper replay on up to 300 recent prints, net return and drawdown. Use `include_ticks=true` via REST or MCP to include normalized prints. `latency_ms` accepts 1–10,000. Bitstamp historical times have whole seconds. |
| `market:read` | `depth` | `depth BTC 0.1 coinbase` reports the ten visible levels and hypothetical VWAP for the requested BTC quantity, including any shortfall. |
| `market:read` | `news` / `research` / `screen` | `news AAPL`, `research BTC breakout 1h`, `screen AAPL,MSFT trend` |
| `portfolio:read` | `positions` | `positions 1` shows quantities and FIFO costs |
| `ledger:write` | `trade_preview` | `buy 1 AAPL 2 130.25 2025-03-19 1.5 0` for account, symbol, quantity, execution price, date, optional fee and tax. Use `sell` for sales |
| `notify:send` | `notify_preview` | `notify email Daily review complete` |
| Original write scope | `confirm` / `cancel` | `confirm <code>` or `cancel <code>` |

- Explicit English and Chinese commands are supported. `REPORT_LANGUAGE` controls replies. Screens rank up to ten explicit symbols by daily holdout excess return. News uses public sources. Stock trades must match the account market. BTC, future dates and overselling are rejected. Reads and writes are limited to the `accounts` allowlist.
- Example request `{"action":"trade_preview","account_id":1,"symbol":"AAPL","side":"buy","quantity":2,"price":130.25,"trade_date":"2025-03-19"}`. Check the preview, `state=pending` and single-use `code`. Approve with `{"action":"confirm","code":"<code>"}`. Use separate request IDs for preview, confirmation and cancellation. IDs are 1–128 ASCII letters, digits, periods, underscores, colons or hyphens. Retry an identical request with its original ID. Signed webhooks require an ID even for reads.
- Approve within five minutes using the same identity and transport. Scopes and the account or destination are checked again. Machines with write access can perform both steps. For human approval, enforce the second step in the host or grant writes only to a messaging identity. Neither step calls an LLM.
- `destinations` may include bound contacts, `webhook` (all existing `CUSTOM_WEBHOOK_URLS`) and `wecom` (preconfigured WeCom bot conversation). Delivery is reserved before contacting a service. Reconcile `duplicate`, `dispatching` and `delivery_unconfirmed` before issuing new requests. `delivered` means channel acceptance, including success on at least one of multiple custom webhooks. It does not establish that anyone read the message.

### Platform setup

Expose only the required HTTPS `/api/gateway/v1/callbacks/{channel}` routes publicly. Exclude query strings, credentials and bodies from proxy logs, especially `hub.verify_token` during verification. Synchronize clocks. Accepted callbacks run in process after acknowledgment. HTTP 200 acknowledges receipt. Pending work can be lost on process shutdown. Check the ledger before resubmitting. Valid events are deduplicated by event ID. Replies always go to the provisioned contact. Other senders, group chats and stale messages are ignored.

- [Telegram](https://core.telegram.org/bots/api#setwebhook) uses `TELEGRAM_BOT_TOKEN`. Configure the `telegram` path and a dedicated `secret_token` (32–256 letters, digits, hyphens or underscores). Register a numeric user ID for private chats. Do not use long polling or another webhook with that bot.
- [WhatsApp Business Cloud API](https://developers.facebook.com/docs/graph-api/webhooks/getting-started/) uses the `whatsapp` path. Subscribe to messages, bind the actual phone number ID and register contacts as digits without a plus sign. Use a verification token of at least 16 characters. Requests are checked against the application secret and raw body. For an [approved template](https://www.postman.com/meta/whatsapp-business-platform/request/o65u5m5/send-message-template-text), add `"push_template":{"name":"market_update","language":"en_US"}` to the channel block. Its body must take a single text parameter.
- [WeChat official accounts](https://wechatpy.readthedocs.io/zh-cn/stable/quickstart.html) use the `wechat` path, an OpenID, an alphanumeric token of 3–32 characters and a 43-character EncodingAESKey. Enable encrypted mode. Only verified and decrypted text is processed. Asynchronous replies need a valid customer service session and permissions. For a [single-field template](https://wechatpy.readthedocs.io/zh-cn/stable/client/message.html) add `"push_template":{"id":"template_id","field":"thing1"}`. Personal WeChat accounts are outside this integration.
- Templates apply only to confirmed proactive pushes. Without a template the gateway attempts plain text. Check provider permissions, session windows, field limits and pricing. A rejection never redirects the message to another recipient.
- Email uses SMTP and IMAPS with `EMAIL_SENDER` and `EMAIL_PASSWORD`. Prefer a dedicated mailbox or folder with provider-side sender authentication. Run `python -m src.gateway.mailbox` once or add `--watch` to poll every 30 seconds. Each pass checks up to 20 recent candidates. Send a fresh subject such as `[DSA] quote BTC` or `[DSA] confirm <code>`. Only required headers are retrieved. Bodies, attachments, auto-replies and Reply-To are ignored. Processed messages are marked seen. From can be forged. Responses go only to the configured address. Writes need the one-time code returned to that address. Remove write scopes if mailbox integrity is uncertain.

## Operations and rollback

- The first request needing a durable receipt creates `agent_gateway_receipts` in the application database. A trade and approval consumption share one transaction. Receipts retain digests and state. Pending details are cleared on confirmation, cancellation or subsequent expiry cleanup. Read receipts expire after about one day on subsequent requests. Write receipts remain for reconciliation. Protect the database, backups and configuration like portfolio data. On restore, suspend callbacks, let old approvals expire and reconcile newer ledger and delivery events.
- On local and Docker deployments provide the same configuration, environment and persistent database to the API and mailbox workers. Mount configuration read-only using a container path. GitHub Actions runs no persistent callbacks or mailbox worker. Do not inject production credentials into PRs. Desktop exposes no gateway by default. Deploy public callback endpoints separately. Stop the mailbox worker and provider subscriptions before a migration.
- Remove `AGENT_GATEWAY_CONFIG`, restart processes and revoke credentials to disable access. Keep receipts. Correct entries using the usual ledger process. The gateway cannot recall delivered messages.
