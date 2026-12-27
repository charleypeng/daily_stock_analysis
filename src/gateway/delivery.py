"""Deliveries go exclusively to provisioned identities or existing fixed sinks."""

from __future__ import annotations

import logging
from functools import lru_cache

import requests

from src.config import get_config
from src.gateway.settings import Destination, GatewayError, Principal, load_settings, secret

logger = logging.getLogger(__name__)


@lru_cache(maxsize=4)
def _wechat(app_id, app_secret):
    from wechatpy import WeChatClient

    return WeChatClient(app_id, app_secret, timeout=8, auto_retry=False)


def _send(actor, destination, content, *, proactive=False):
    config = get_config()
    address = actor.contacts.get(destination)
    if destination == "telegram" and address:
        from src.notification_sender.telegram_sender import TelegramSender

        return TelegramSender(config).send_plain_reply(
            content,
            chat_id=address,
            timeout_seconds=8,
        )
    if destination == "email" and address:
        from src.notification_sender.email_sender import EmailSender

        return EmailSender(config).send_to_email(
            content,
            subject="Daily Stock Analysis · Reply",
            receivers=[address],
            timeout_seconds=10,
            plain_reply=True,
        )
    if destination == "wechat" and address:
        from wechatpy.exceptions import WeChatException

        settings = load_settings().wechat
        if not settings:
            return False
        try:
            messages = _wechat(settings.app_id, secret(settings.app_secret_env)).message
            template = settings.push_template if proactive else None
            if template:
                result = messages.send_template(address, template.id, {template.field: {"value": content}})
            else:
                result = messages.send_text(address, content)
        except WeChatException:
            return False
        return isinstance(result, dict) and result.get("errcode") == 0
    if destination == "whatsapp" and address:
        settings = load_settings().whatsapp
        if not settings:
            return False
        template = settings.push_template if proactive else None
        payload = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": address}
        if template:
            payload["type"] = "template"
            payload["template"] = {
                "name": template.name,
                "language": {"code": template.language},
                "components": [{"type": "body", "parameters": [{"type": "text", "text": content}]}],
            }
        else:
            payload["type"] = "text"
            payload["text"] = {"preview_url": False, "body": content}
        response = requests.post(
            f"https://graph.facebook.com/{settings.graph_version}/{settings.phone_number_id}/messages",
            headers={"Authorization": "Bearer " + secret(settings.access_token_env)},
            json=payload,
            timeout=(3, 8),
            allow_redirects=False,
        )
        return response.status_code == 200 and bool(response.json().get("messages"))
    if destination == "webhook":
        from src.notification_sender.custom_webhook_sender import CustomWebhookSender

        return CustomWebhookSender(config).send_to_custom(content)
    if destination == "wecom":
        from src.notification_sender.wecom_aibot_sender import WecomAibotSender

        return WecomAibotSender(config).send_to_wecom_aibot_chat(content, timeout_seconds=10)
    return False


def send(actor: Principal, destination: Destination, content: str, *, proactive=False) -> bool:
    try:
        # Replies to verified senders and explicit pushes share the same transport.
        # WeChat text and other providers limit bytes or UTF-16 code units.
        payload = content.encode("utf-8")
        if len(payload) > 1850:
            content = payload[:1840].decode("utf-8", "ignore") + "…"
        return bool(_send(actor, destination, content, proactive=proactive))
    except (requests.RequestException, GatewayError, OSError, ValueError, ImportError, AttributeError) as exc:
        logger.warning("Gateway delivery failed via %s (%s)", destination, type(exc).__name__)
        return False
