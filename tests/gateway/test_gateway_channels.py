"""Native callback envelopes, approval routing, transports and limited IMAP access."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import ssl
import time
from email.message import EmailMessage
from email.utils import formatdate
from types import SimpleNamespace
from unittest.mock import MagicMock
from xml.etree.ElementTree import fromstring

import pytest
import requests

from src.gateway import callbacks, delivery, mailbox
from src.gateway.settings import load_settings

BASE = "/api/gateway/v1/callbacks/"
TG, WA, WX = (BASE + name for name in ("telegram", "whatsapp", "wechat"))


def telegram(text="帮助", event_id=1):
    return {
        "update_id": event_id,
        "message": {
            "from": {"id": 12345, "is_bot": False},
            "chat": {"type": "private", "id": 12345},
            "date": int(time.time()),
            "text": text,
        },
    }


def test_telegram_private_approval_and_retry(gateway):
    post = gateway.client.post
    headers = {"X-Telegram-Bot-Api-Secret-Token": gateway.keys["TG"]}
    message = telegram("买入 1 AAPL 2 100 2025-03-19")
    assert post(TG, json=message).status_code == 401
    assert post(TG, json=message, headers=headers).text == "success"
    actor, channel, body = gateway.outbox.call_args.args
    assert actor.id == "owner" and channel == "telegram" and "AAPL" in body
    code = re.search(r"确认 ([0-9a-f]{16})", body)[1]
    assert post(TG, json=message, headers=headers).status_code == 200
    gateway.outbox.assert_called_once()
    assert post(TG, json=telegram(f"确认 {code}", 2), headers=headers).status_code == 200
    assert "已记账" in gateway.outbox.call_args.args[2]
    assert post(TG, json=telegram("持仓 1", 3), headers=headers).status_code == 200
    assert "AAPL × 2" in gateway.outbox.call_args.args[2]


@pytest.mark.parametrize(
    "changes",
    [
        {"chat": {"type": "group", "id": 12345}},
        {"chat": {"type": "private", "id": 999}},
        {"from": {"is_bot": True, "id": 12345}},
        {"chat": {"type": "private", "id": 888}, "from": {"is_bot": False, "id": 888}},
        {"date": 1},
        {"text": "x" * 769},
    ],
)
def test_other_conversations_stale_events_and_bots_are_ignored(gateway, changes):
    data = telegram()
    data["message"].update(changes)
    headers = {"X-Telegram-Bot-Api-Secret-Token": gateway.keys["TG"]}
    assert gateway.client.post(TG, headers=headers, json=data).text == "success"
    gateway.outbox.assert_not_called()


def whatsapp_event():
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "111111"},
                            "messages": [
                                {
                                    "id": "wamid.1=",
                                    "timestamp": str(int(time.time())),
                                    "type": "text",
                                    "from": "15555550123",
                                    "text": {"body": "来源"},
                                }
                            ],
                        },
                    }
                ]
            }
        ],
    }


def signed_whatsapp(gateway, data, *, modify=False):
    raw = json.dumps(data, ensure_ascii=False).encode()
    signature = hmac.new(gateway.keys["WA_APP"].encode(), raw, hashlib.sha256).hexdigest()
    return gateway.client.post(
        WA, headers={"X-Hub-Signature-256": "sha256=" + signature}, content=raw + (b" " if modify else b"")
    )


def test_whatsapp_challenge_raw_signature_recipient_and_batch(gateway):
    query = {"hub.mode": "subscribe", "hub.challenge": "123", "hub.verify_token": gateway.keys["WA_VERIFY"]}
    assert gateway.client.get(WA, params=query).text == "123"
    assert gateway.client.get(WA, params={**query, "hub.verify_token": "bad"}).status_code == 401

    event = whatsapp_event()
    assert signed_whatsapp(gateway, event, modify=True).status_code == 401
    value = event["entry"][0]["changes"][0]["value"]
    value["metadata"]["phone_number_id"] = "222222"
    assert signed_whatsapp(gateway, event).text == "success"
    gateway.outbox.assert_not_called()
    value["metadata"]["phone_number_id"] = "111111"
    value["messages"].extend([{"type": "image"}, {**value["messages"][0], "from": "15555551234"}])
    assert signed_whatsapp(gateway, event).text == "success"
    assert signed_whatsapp(gateway, event).text == "success"
    value.pop("messages")
    value["statuses"] = [{}]
    assert signed_whatsapp(gateway, event).text == "success"
    gateway.outbox.assert_called_once()
    _, channel, body = gateway.outbox.call_args.args
    assert channel == "whatsapp" and "kraken" in body


def test_wechat_uses_official_account_sdk_and_encrypted_mode(gateway):
    from wechatpy.crypto import WeChatCrypto
    from wechatpy.utils import WeChatSigner

    timestamp = str(int(time.time()))
    nonce = secrets.token_hex(10)
    token = gateway.keys["WX_TOKEN"]
    signer = WeChatSigner()
    signer.add_data(token, timestamp, nonce)
    params = {"timestamp": timestamp, "nonce": nonce, "signature": signer.signature, "echostr": "123"}
    assert gateway.client.get(WX, params=params).text == "123"
    assert gateway.client.get(WX, params={**params, "signature": "invalid"}).status_code == 401
    xml = (
        "<xml><ToUserName>service</ToUserName><FromUserName>test_openid</FromUserName>"
        f"<CreateTime>{timestamp}</CreateTime><MsgType>text</MsgType><Content>帮助</Content><MsgId>1234</MsgId></xml>"
    )
    assert gateway.client.post(WX, params=params, content=xml.encode()).status_code == 401
    sdk = WeChatCrypto(token, gateway.keys["WX_ENCODING"], "test_app")
    envelope = sdk.encrypt_message(xml, nonce, timestamp)
    query = dict(params, encrypt_type="aes", msg_signature=fromstring(envelope).findtext("MsgSignature"))
    assert gateway.client.post(WX, params={**query, "msg_signature": "bad"}, content=envelope).status_code == 401
    assert gateway.client.post(WX, params=query, content=envelope).text == "success"
    assert gateway.client.post(WX, params=query, content=envelope).text == "success"
    gateway.outbox.assert_called_once()
    _, channel, body = gateway.outbox.call_args.args
    assert channel == "wechat" and "买入" in body


def email_packet(*, subject="[DSA] 帮助", sender="owner@example.com", offset=0, identifier="unique", auto="no"):
    data = EmailMessage()
    data["Subject"], data["From"] = subject, sender
    data["Message-ID"] = f"<{identifier}@example.com>"
    data["Date"] = formatdate(time.time() + offset, usegmt=True)
    data["Auto-Submitted"] = auto
    data["Reply-To"] = "untrusted@example.com"
    return data.as_bytes()


def test_email_and_signed_whatsapp_share_a_ledger_but_cannot_approve_each_other(gateway):
    def email(text, identifier):
        packet = email_packet(subject=f"[DSA] {text}", identifier=identifier)
        message = mailbox.parse_headers(load_settings(), packet)
        assert message and callbacks.reply(message)
        _, channel, response = gateway.outbox.call_args.args
        assert channel == "email"
        return response

    def whatsapp(text, identifier):
        event = whatsapp_event()
        message = event["entry"][0]["changes"][0]["value"]["messages"][0]
        message.update(id=f"wamid.{identifier}=", text={"body": text})
        assert signed_whatsapp(gateway, event).text == "success"
        _, channel, response = gateway.outbox.call_args.args
        assert channel == "whatsapp"
        return response

    preview = email("买入 1 AAPL 5 100 2025-03-19 1", "buy")
    assert "[DSA]" in preview
    confirm = re.search(r"确认 [0-9a-f]{16}", preview)[0]
    assert "确认码无效" in whatsapp(confirm, 1)
    assert "已记账" in email(confirm, "confirm-buy")
    assert "AAPL × 5" in whatsapp("持仓 1", 2)
    sell = whatsapp("sell 1 AAPL 2 120 2025-03-20", 3)
    confirm_sell = re.search(r"确认 [0-9a-f]{16}", sell)[0]
    assert "已记账" in whatsapp(confirm_sell, 4)
    replies = gateway.outbox.call_count
    whatsapp(confirm_sell, 4)
    assert gateway.outbox.call_count == replies
    assert "AAPL × 3" in email("持仓 1", "positions")


@pytest.mark.parametrize(
    "params",
    [
        {"subject": "Re: [DSA] 行情 BTC"},
        {"subject": "ordinary report"},
        {"sender": "outside@example.com"},
        {"sender": "owner@example.com,other@example.com"},
        {"auto": "auto-replied"},
        {"offset": -3600},
        {"offset": 3600},
    ],
)
def test_mailbox_only_accepts_expected_headers(gateway, params):
    assert mailbox.parse_headers(load_settings(), email_packet(**params)) is None


def test_imap_uses_tls_uid_peek_and_marks_only_recognized_headers(gateway, monkeypatch):
    imap = MagicMock()
    client = imap.return_value.__enter__.return_value
    client.select.return_value = "OK", [b"2"]
    client.uid.side_effect = [
        ("OK", [b"12 14"]),
        ("OK", [(b"12", email_packet(sender="other@example.com"))]),
        ("OK", [(b"14", email_packet(subject="[DSA] 买入 1 AAPL 1 99 2025-03-19"))]),
        ("OK", None),
    ]
    monkeypatch.setattr(mailbox.imaplib, "IMAP4_SSL", imap)
    monkeypatch.setattr(
        mailbox,
        "get_config",
        lambda: SimpleNamespace(email_sender="bot@example.com", email_password=secrets.token_hex()),
    )
    assert mailbox.poll() == 1
    assert imap.call_args.kwargs["ssl_context"].verify_mode == ssl.CERT_REQUIRED
    client.select.assert_called_once_with("DSA")
    calls = [c.args for c in client.uid.call_args_list]
    assert "UNSEEN" in calls[0] and all("BODY.PEEK[HEADER.FIELDS" in c[2] for c in calls[1:3])
    assert calls[-1] == ("store", b"14", "+FLAGS.SILENT", r"(\Seen)")
    actor, channel, body = gateway.outbox.call_args.args
    assert channel == "email" and actor.contacts["email"] == "owner@example.com" and "[DSA]" in body
    assert "untrusted" not in body
    code = re.search(r"确认 ([a-f0-9]{16})", body)[1]
    data = email_packet(subject=f"[DSA] 确认 {code}", identifier="confirm")
    assert callbacks.reply(mailbox.parse_headers(load_settings(), data))
    assert "已记账" in gateway.outbox.call_args.args[2]


def test_binding_reloaded_between_callback_and_work(gateway):
    message = mailbox.parse_headers(load_settings(), email_packet())
    gateway.settings["principals"][0]["contacts"]["email"] = "replacement@example.com"
    gateway.path.write_text(json.dumps(gateway.settings))
    assert not callbacks.reply(message)
    gateway.outbox.assert_not_called()


def test_outbound_fixed_contacts_no_default_group_or_redirects(gateway, monkeypatch):
    actor = load_settings().principals[0]
    config = SimpleNamespace(
        telegram_bot_token=secrets.token_hex(24),
        telegram_chat_id="group",
        telegram_message_thread_id="thread",
        email_sender="outbound@example.com",
        email_password=secrets.token_hex(24),
        email_receivers=["group@example.com"],
    )
    monkeypatch.setattr(delivery, "get_config", lambda: config)
    post = MagicMock()
    post.return_value.status_code = 200
    post.return_value.json.return_value = {"ok": True, "messages": [{"id": "test"}]}
    monkeypatch.setattr(requests, "post", post)
    assert delivery._send(actor, "telegram", "plain **test**")
    args = post.call_args.kwargs
    assert args["json"]["chat_id"] == "12345" and not ({"message_thread_id", "parse_mode"} & args["json"].keys())
    assert not args["allow_redirects"]
    assert delivery._send(actor, "whatsapp", "test")
    assert post.call_args.kwargs["json"]["to"] == "15555550123" and not post.call_args.kwargs["allow_redirects"]
    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer " + gateway.keys["WA_ACCESS"]
    sdk = MagicMock()
    sdk.return_value.message.send_text.return_value = {"errcode": 0}
    monkeypatch.setattr(delivery, "_wechat", sdk)
    assert delivery._send(actor, "wechat", "test")
    sdk.return_value.message.send_text.assert_called_once_with("test_openid", "test")
    smtp = MagicMock()
    monkeypatch.setattr("smtplib.SMTP_SSL", smtp)
    assert delivery._send(actor, "email", "![remote](https://example.com)")
    message = smtp.return_value.send_message.call_args.args[0]
    assert message["To"] == "owner@example.com" and message["Auto-Submitted"] == "auto-replied"
    assert "text/html" not in [part.get_content_type() for part in message.walk()]
    assert smtp.call_args.kwargs["context"].verify_mode == ssl.CERT_REQUIRED


def test_templates_only_used_for_explicit_approved_pushes(gateway, monkeypatch):
    gateway.settings["whatsapp"]["push_template"] = {"name": "market_update", "language": "zh_CN"}
    gateway.settings["wechat"]["push_template"] = {"id": "wx_template", "field": "thing1"}
    gateway.path.write_text(json.dumps(gateway.settings))
    actor = load_settings().principals[0]
    post = MagicMock()
    post.return_value.status_code = 200
    post.return_value.json.return_value = {"messages": [{"id": "sample"}]}
    monkeypatch.setattr(requests, "post", post)
    assert delivery._send(actor, "whatsapp", "text", proactive=True)
    payload = post.call_args.kwargs["json"]
    assert payload["type"] == "template" and payload["template"]["name"] == "market_update"
    assert payload["template"]["components"][0]["parameters"][0]["text"] == "text"
    assert delivery._send(actor, "whatsapp", "reply")
    assert post.call_args.kwargs["json"]["type"] == "text"
    sdk = MagicMock()
    sdk.return_value.message.send_template.return_value = {"errcode": 0}
    monkeypatch.setattr(delivery, "_wechat", sdk)
    assert delivery._send(actor, "wechat", "text", proactive=True)
    sdk.return_value.message.send_template.assert_called_once_with(
        "test_openid", "wx_template", {"thing1": {"value": "text"}}
    )
