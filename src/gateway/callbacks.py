"""Verify native bot callbacks before resolving a sender or running a command."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass
from xml.parsers.expat import ExpatError

from src.config import get_config
from src.gateway.commands import parse_message
from src.gateway.delivery import send
from src.gateway.presentation import describe, explain_error
from src.gateway.service import execute, limiter
from src.gateway.settings import Channel, GatewayError, GatewaySettings, load_settings, secret

logger = logging.getLogger(__name__)


@dataclass(frozen=True, repr=False)
class Message:
    channel: Channel
    contact: str
    principal: str
    event_id: str
    text: str


def check_timestamp(value):
    value = str(value)
    if not re.fullmatch(r"[0-9]{1,12}", value) or abs(int(time.time()) - int(value)) > 300:
        raise GatewayError("stale_event", 401)


def _match(value: str, expected: str):
    if not value or not value.isascii() or not secrets.compare_digest(value, expected):
        raise GatewayError("unauthorized", 401)


def _channel(settings, channel):
    if channel not in {"telegram", "wechat", "whatsapp"} or not getattr(settings, channel):
        raise GatewayError("channel_disabled", 404)
    return getattr(settings, channel)


def _wechat_credentials(config, query):
    timestamp = query.get("timestamp", "")
    check_timestamp(timestamp)
    nonce = query.get("nonce", "")
    token = secret(config.token_env, minimum=3)
    if not re.fullmatch(r"[A-Za-z0-9]{3,32}", token):
        raise GatewayError("gateway_not_configured", 503)
    if not re.fullmatch(r"[\w-]{1,128}", nonce, re.ASCII):
        raise GatewayError("unauthorized", 401)
    return token, timestamp, nonce


def verify_challenge(settings: GatewaySettings, channel, query) -> str:
    config = _channel(settings, channel)
    if channel == "whatsapp":
        if query.get("hub.mode") != "subscribe":
            raise GatewayError("unauthorized", 401)
        _match(query.get("hub.verify_token"), secret(config.verify_token_env, minimum=16))
        challenge = query.get("hub.challenge", "")
    elif channel == "wechat":
        from wechatpy.exceptions import WeChatException
        from wechatpy.utils import check_signature

        token, timestamp, nonce = _wechat_credentials(config, query)
        try:
            check_signature(token, query.get("signature", ""), timestamp, nonce)
        except WeChatException:
            raise GatewayError("unauthorized", 401) from None
        challenge = query.get("echostr", "")
    else:
        raise GatewayError("unsupported_handshake", 404)
    if not re.fullmatch(r"[\w-]{1,256}", challenge, re.ASCII):
        raise GatewayError("invalid_challenge")
    return challenge


def authorized(settings, channel, contact, event_id, text, timestamp) -> Message | None:
    """Only fresh, allowlisted text can be queued. Ignore unrelated events in a batch."""
    if not isinstance(text, str) or not text.strip() or len(text) > 768:
        return None
    if not isinstance(contact, str) or not re.fullmatch(r"[\x21-\x7e]{1,256}", str(event_id)) or not event_id:
        return None
    try:
        actor = settings.by_contact(channel, contact)
        check_timestamp(timestamp)
    except GatewayError:
        return None
    return Message(channel, actor.contacts[channel], actor.id, str(event_id), text)


def _telegram(settings, config, headers, body):
    key = secret(config.secret_env, minimum=32)
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", key):
        raise GatewayError("gateway_not_configured", 503)
    _match(headers.get("x-telegram-bot-api-secret-token"), key)
    update = json.loads(body)
    item = update.get("message")
    if not item or "text" not in item:
        return
    user, chat = item["from"], item["chat"]
    if user.get("is_bot") is not False or chat.get("type") != "private" or chat.get("id") != user["id"]:
        return
    yield authorized(settings, "telegram", str(user["id"]), str(update["update_id"]), item["text"], item["date"])


def _whatsapp(settings, config, headers, body):
    digest = hmac.new(secret(config.app_secret_env, minimum=32).encode(), body, hashlib.sha256).hexdigest()
    _match(headers.get("x-hub-signature-256"), "sha256=" + digest)
    event = json.loads(body)
    if event["object"] != "whatsapp_business_account":
        raise GatewayError("invalid_callback")
    for entry in event["entry"]:
        for change in entry["changes"]:
            if change.get("field") != "messages":
                continue
            payload = change["value"]
            if payload["metadata"]["phone_number_id"] != config.phone_number_id:
                continue
            for item in payload.get("messages", []):
                if item.get("type") == "text":
                    yield authorized(
                        settings, "whatsapp", item["from"], item["id"], item["text"]["body"], item["timestamp"]
                    )


def _wechat(settings, config, query, body):
    from wechatpy import parse_message as parse_xml
    from wechatpy.crypto import WeChatCrypto
    from wechatpy.exceptions import WeChatException

    if query.get("encrypt_type") != "aes" or not query.get("msg_signature"):
        raise GatewayError("unauthorized", 401)
    token, timestamp, nonce = _wechat_credentials(config, query)
    key = secret(config.encoding_key_env)
    if not re.fullmatch(r"[A-Za-z0-9+/]{43}", key):
        raise GatewayError("gateway_not_configured", 503)
    try:
        sdk = WeChatCrypto(token, key, config.app_id)
        xml = sdk.decrypt_message(body, query["msg_signature"], timestamp, nonce)
        item = parse_xml(xml)
    except WeChatException:
        raise GatewayError("unauthorized", 401) from None
    if item.type == "text" and item.id:
        yield authorized(settings, "wechat", item.source, item.id, item.content, item.time)


def incoming(settings: GatewaySettings, channel, headers, query, body: bytes) -> list[Message]:
    config = _channel(settings, channel)
    try:
        if channel == "telegram":
            batch = _telegram(settings, config, headers, body)
        elif channel == "whatsapp":
            batch = _whatsapp(settings, config, headers, body)
        else:
            batch = _wechat(settings, config, query, body)
        result = [message for message in batch if message is not None]
        if len(result) > 20:
            raise GatewayError("batch_too_large", 413)
        return result
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError, ExpatError, OverflowError):
        raise GatewayError("invalid_callback") from None


def reply(message: Message) -> bool:
    """A callback may only reply to the sender's preconfigured, still bound contact."""
    try:
        actor = load_settings().by_contact(message.channel, message.contact)
        if actor.id != message.principal:
            return False
        language = get_config().report_language
        try:
            try:
                command = parse_message(message.text)
            except GatewayError:
                limiter.check(actor)
                raise
            result = execute(actor, message.channel, command, event_id=message.event_id)
            if result.get("state") == "duplicate":
                return True
            content = describe(command, result, language=language, email=message.channel == "email")
        except GatewayError as exc:
            if exc.code in {"rate_limited", "idempotency_conflict"}:
                return False
            content = explain_error(exc.code, language=language)
        return send(actor, message.channel, content)
    except GatewayError as exc:
        logger.warning("Gateway reply unavailable (%s)", exc.code)
    except Exception as exc:
        # Do not leak an SDK error's URL, contact or message into worker logs.
        logger.error("Gateway reply failed on %s (%s)", message.channel, type(exc).__name__)
    return False
