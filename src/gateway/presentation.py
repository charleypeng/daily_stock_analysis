"""Short text for messaging clients. Do not execute text from remote publishers."""

from __future__ import annotations

from src.gateway.commands import Command


def _pct(value):
    return "—" if value is None else f"{value:+.2f}%"


def _quantity(value: float | None) -> str:
    """Format nonnegative amounts without hiding small trades or simulation residuals."""
    if value is None:
        return "—"
    if 0 < value < 1e-8:
        return "<0.00000001"
    return f"{value:.8f}".rstrip("0").rstrip(".")


def explain_error(code, *, language="zh"):
    messages = {
        "forbidden": ("无权访问该操作或账户。", "Operation or account not permitted."),
        "ledger_conflict": ("交易与现有账本冲突，请核对可卖数量。", "Check the ledger and available shares."),
        "account_market_mismatch": ("请核对账户和证券市场。", "Check the account and its market."),
        "account_changed": ("账户已变更，请重新预览。", "Account changed. Request another preview."),
        "confirmation_invalid": ("确认码无效、已使用或已过期。", "Invalid, used or expired approval code."),
        "future_trade_date": ("不能记录尚未发生的交易。", "Future trade dates are not accepted."),
        "feed_unavailable": ("行情源暂不可用。", "Market data unavailable."),
        "storage_unavailable": ("存储异常，请先核对账本。", "Storage unavailable. Check the ledger before retrying."),
        "invalid_command": ("命令格式有误，发送「帮助」查看示例。", "Invalid command. Send help for examples."),
    }
    return messages.get(code, ("操作未确认，请先核对记录。", "Outcome unknown. Check records first."))[language == "en"]


def describe(command: Command, result: dict, *, language="zh", email=False) -> str:
    def say(zh, en):
        return en if language == "en" else zh

    def basis(row):
        return {
            "unknown": say("复权未知", "Adjustment unknown"),
            "forward": say("前复权", "Forward adjusted"),
            "backward": say("后复权", "Backward adjusted"),
            "unadjusted": say("未复权", "Unadjusted"),
        }[row["price_adjustment"]]

    state = result.get("state")
    if state == "pending":
        body = result["preview"]
        if "account_id" in body:
            side = say("买入" if body["side"] == "buy" else "卖出", body["side"].upper())
            details = (
                f"{say('仅记账 · 账户', 'Ledger only · Account')} {body['account_id']} · {body['trade_date']}\n"
                f"{side} {body['symbol']} × {body['quantity']} @ {body['price']}\n"
                f"{say('手续费', 'Fee')} {body['fee']} · {say('税', 'Tax')} {body['tax']}"
            )
        else:
            details = f"{say('待推送至', 'Push to')} {body['destination']}\n{body['text']}"
        code = result["code"]
        approval = say(
            f"5 分钟内回复「确认 {code}」或「取消 {code}」",
            f"Within 5 minutes reply with confirm {code} or cancel {code}",
        )
        if email:
            approval += say(
                "\n请新建邮件，主题以 [DSA] 加空格开头。", "\nUse a new subject starting with [DSA] and a space."
            )
        return f"{details}\n{approval}"
    if state == "recorded":
        return say(
            f"已记账 · 账户 {result['account_id']} · 流水 {result['trade_id']}。未向券商下单。",
            f"Recorded in account {result['account_id']} · Entry {result['trade_id']}. No broker order placed.",
        )
    if state:
        return {
            "cancelled": say("已取消。", "Cancelled."),
            "delivered": say("发送渠道已受理。", "Accepted by channel."),
            "delivery_unconfirmed": say(
                "未能确认送达，请先核对目标渠道。", "Delivery unconfirmed. Check destination first."
            ),
            "duplicate": say("该请求已处理。", "Request already processed."),
        }.get(state, say("请核对记录。", "Check records first."))

    if command.action == "help":
        examples = {
            "providers": say("来源", "providers"),
            "quote": say("行情 BTC", "quote BTC"),
            "trades": say("逐笔 BTC kraken", "trades BTC kraken"),
            "depth": say("盘口 BTC 0.1", "depth BTC 0.1"),
            "news": say("新闻 AAPL", "news AAPL"),
            "bars": say("K线 BTC 5m", "bars BTC 5m"),
            "research": say("策略 BTC trend 1h", "research BTC trend 1h"),
            "screen": say("筛选 AAPL,MSFT", "screen AAPL,MSFT"),
            "positions": say("持仓 账户ID", "positions account_id"),
            "trade_preview": say(
                "买入/卖出 账户ID 代码 数量 成交价 YYYY-MM-DD [费] [税]",
                "buy/sell account_id symbol quantity price YYYY-MM-DD [fee] [tax]",
            ),
            "notify_preview": say("推送 渠道 内容", "notify channel text"),
        }
        return "\n".join(
            [say("可用命令", "Available commands")] + [v for k, v in examples.items() if k in result["actions"]]
        )
    if command.action == "providers":
        feeds = " / ".join(f["id"] for f in result["feeds"])
        return say("数据源 ", "Feeds ") + feeds + "\n" + say("策略 ", "Strategies ") + " / ".join(result["strategies"])
    if command.action == "quote":
        asset = result["instrument"]
        return (
            f"{asset['symbol']} · {result['price']} {asset['currency']}\n"
            f"{say('买一', 'Bid')} {result['bid'] or '—'} · {say('卖一', 'Ask')} {result['ask'] or '—'}\n"
            f"{result['source']} · {result['quality']} · {result['event_time'] or say('行情时间未知', 'Time unknown')}"
        )
    if command.action == "trades":
        tape, metrics = result["tape"], result["metrics"]
        stats = result["latest"]["stats"]
        resolution = say("秒级时间", "Whole seconds") if tape["resolution"] == "s" else "μs"
        return (
            f"{tape['instrument']['symbol']} · {tape['source']} · {tape['quality']} · {resolution}\n"
            f"{metrics['start']} → {metrics['end']}\n"
            f"{say('历史回放', 'History')} {stats['accepted']} · {say('间隔超过30秒', 'Gaps >30s')} {stats['gaps']}\n"
            f"{say('主动买', 'Buyer')} {_quantity(metrics['buy_volume'])} · "
            f"{say('主动卖', 'Seller')} {_quantity(metrics['sell_volume'])} BTC\n"
            f"{say('模拟成交', 'Paper fills')} {result['fill_count']} · {result['plan']['latency_ms']} ms\n"
            f"{say('净收益', 'Net')} {_pct(metrics['net_return_pct'])} · "
            f"{say('最大回撤', 'Drawdown')} {_pct(metrics['max_drawdown_pct'])}\n"
            f"{say('含双边报价', 'With quotes')} {metrics['quoted_ticks']}/{stats['accepted']}"
        )
    if command.action == "depth":
        book = result["book"]

        def sweep(side):
            value = result[side]
            if not value["complete"]:
                return f"{say('深度不足，缺口', 'Insufficient depth, short by')} {_quantity(value['unfilled'])} BTC"
            return f"{value['average_price']:.2f} USD · {value['impact_bps']:.3f} bp"

        when = book["event_time"] or f"{say('获取时间', 'Fetched')} {book['fetched_at']}"
        return (
            f"{book['instrument']['symbol']} · {book['source']} · {book['quality']} · {when}\n"
            f"{say('买一', 'Bid')} {book['bids'][0]['price']} · {say('卖一', 'Ask')} {book['asks'][0]['price']}\n"
            f"{say('价差', 'Spread')} {result['spread_bps']:.3f} bp · {say('深度不平衡', 'Imbalance')} "
            f"{_pct(result['imbalance'] * 100)}\n"
            f"{say('模拟', 'Paper')} {_quantity(result['quantity'])} BTC\n"
            f"{say('买入', 'Buy')} {sweep('buy')}\n{say('卖出', 'Sell')} {sweep('sell')}"
        )
    if command.action == "bars":
        return "\n".join(
            [
                f"{result['instrument']['symbol']} · {result['source']} · {result['interval']} · {result['quality']} · {basis(result)}",
                say("截止时间 / 开 高 低 收 量", "End / O H L C V"),
                *(
                    f"{b['end']} / {b['open']} {b['high']} {b['low']} {b['close']} {_quantity(b['volume'])}"
                    for b in result["bars"][-5:]
                ),
            ]
        )
    if command.action == "news":
        return "\n\n".join(
            f"「{' '.join(item['title'].split())}」\n{item['publisher']} · {item['published_at'] or item['seen_at']}\n{item['url']}"
            for item in result["items"]
        ) or say("未找到近期相关新闻。", "No recent headlines.")
    if command.action == "research":
        decision = result["latest"]
        return (
            f"{say('模拟', 'Paper')} · {result['symbol']} · {result['strategy']} · {result['interval']}\n"
            f"{result['source']} · {basis(result)} · {decision['as_of']}\n{say('目标', 'Target')} {decision['target']} · {decision['reason']}\n"
            f"{say('扣费收益', 'Net return')} {_pct(result['full']['net_return_pct'])} · "
            f"{say('最大回撤', 'Max drawdown')} {_pct(result['full']['max_drawdown_pct'])}\n"
            f"{say('样本外收益', 'Holdout return')} {_pct(result['holdout']['net_return_pct'])} · {say('仅供研究', 'Research only')}"
        )
    if command.action == "screen":
        ranked = [
            f"{row['symbol']} · {basis(row)} · {row['latest']['target']} · {_pct(row['holdout']['excess_pct'])}"
            for row in result["ranked"]
        ]
        excluded = [f"{row['symbol']} · {say('已排除', 'Excluded')} {row['reason']}" for row in result["excluded"]]
        return "\n".join(
            [say("模拟筛选 · 按样本外超额收益排序", "Paper screen · Holdout excess return"), *ranked, *excluded]
        )
    if command.action == "positions":
        lines = [
            f"{p['symbol']} × {p['quantity']} · {say('成本', 'Cost')} {p['avg_cost']} {p['currency']}"
            for p in result["positions"]
        ]
        return "\n".join(
            [
                f"{say('账户', 'Account')} {result['account_id']} · FIFO · {result['as_of']}",
                *(lines or [say("暂无持仓", "No positions")]),
            ]
        )
    return say("请使用「帮助」查看命令。", "Send help for commands.")
