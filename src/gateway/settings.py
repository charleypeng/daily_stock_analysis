"""Strict allowlists. Configuration contains environment names, never secret values."""

from __future__ import annotations

import os
import re
import secrets
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

Channel = Literal["telegram", "whatsapp", "wechat", "email"]
Destination = Literal["telegram", "whatsapp", "wechat", "email", "wecom", "webhook"]
Permission = Literal["market:read", "portfolio:read", "ledger:write", "notify:send"]
Name = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,47}$")]
EnvRef = Annotated[str, Field(pattern=r"^DSA_GATEWAY_[A-Z0-9_]{1,80}$")]
Account = Annotated[int, Field(gt=0, strict=True, le=2**63 - 1)]


class GatewayError(Exception):
    """Only stable public codes are passed to clients or logs."""

    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False, hide_input_in_errors=True)


class Principal(StrictModel):
    id: Name
    scopes: frozenset[Permission] = frozenset({"market:read"})
    accounts: tuple[Account, ...] = ()
    token_env: EnvRef | None = None
    signing_secret_env: EnvRef | None = None
    contacts: dict[Channel, str] = Field(default_factory=dict)
    destinations: frozenset[Destination] = frozenset()

    @model_validator(mode="after")
    def check_identity(self):
        if not self.contacts and not self.token_env and not self.signing_secret_env:
            raise ValueError("No identity configured")
        if {"portfolio:read", "ledger:write"} & self.scopes and not self.accounts:
            raise ValueError("Account IDs required")
        if "notify:send" in self.scopes and not self.destinations:
            raise ValueError("Missing delivery allowlist")
        for channel, address in self.contacts.items():
            pattern = {
                "telegram": r"[1-9]\d{0,18}",
                "whatsapp": r"[1-9]\d{5,18}",
                "wechat": r"[A-Za-z0-9_-]{6,128}",
                "email": r"[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}",
            }[channel]
            if not re.fullmatch(pattern, address, flags=re.ASCII) or len(address) > 254:
                raise ValueError("Invalid contact")
        if any(d not in self.contacts for d in self.destinations - {"webhook", "wecom"}):
            raise ValueError("Missing push destination")
        return self

    def require(self, scope: Permission, account_id: int | None = None):
        if scope not in self.scopes or (account_id is not None and account_id not in self.accounts):
            raise GatewayError("forbidden", 403)


class Telegram(StrictModel):
    secret_env: EnvRef


class WhatsAppTemplate(StrictModel):
    name: str = Field(pattern=r"^[a-z0-9_]{1,128}$")
    language: str = Field(pattern=r"^[a-z]{2,3}(_[A-Z]{2})?$")


class WeChatTemplate(StrictModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,128}$")
    field: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,47}$")


class WhatsApp(StrictModel):
    phone_number_id: str = Field(pattern=r"^[0-9]{5,32}$")
    graph_version: str = Field(pattern=r"^v[0-9]{1,3}\.[0-9]{1,2}$")
    app_secret_env: EnvRef
    access_token_env: EnvRef
    verify_token_env: EnvRef
    push_template: WhatsAppTemplate | None = None


class WeChat(StrictModel):
    app_id: str = Field(pattern=r"^[A-Za-z0-9_-]{6,80}$")
    app_secret_env: EnvRef
    token_env: EnvRef
    encoding_key_env: EnvRef
    push_template: WeChatTemplate | None = None


class Mailbox(StrictModel):
    imap_host: str = Field(pattern=r"^[A-Za-z0-9.-]{1,253}$")
    imap_port: int = Field(default=993, ge=1, le=65535)
    folder: str = Field(default="INBOX", pattern=r"^[A-Za-z0-9_./-]{1,64}$")


class GatewaySettings(StrictModel):
    principals: tuple[Principal, ...] = Field(min_length=1, max_length=100)
    telegram: Telegram | None = None
    whatsapp: WhatsApp | None = None
    wechat: WeChat | None = None
    email: Mailbox | None = None

    @model_validator(mode="after")
    def unique_bindings(self):
        identities = set()
        for actor in self.principals:
            fields = [("id", actor.id)]
            fields.extend((k, v.casefold() if k == "email" else v) for k, v in actor.contacts.items())
            for key in fields:
                if key in identities:
                    raise ValueError("Duplicate principal or sender")
                identities.add(key)
            if any(getattr(self, name) is None for name in actor.contacts):
                raise ValueError("Missing channel configuration")
        return self

    def by_name(self, name: str):
        for actor in self.principals:
            if actor.id == name:
                return actor
        raise GatewayError("unauthorized", 401)

    def by_contact(self, channel: Channel, address: str) -> Principal:
        for actor in self.principals:
            known = actor.contacts.get(channel)
            if known and (known.casefold() == address.casefold() if channel == "email" else known == address):
                return actor
        raise GatewayError("forbidden", 403)

    def authenticate(self, bearer: str | None) -> Principal:
        if not bearer or not bearer.isascii():
            raise GatewayError("unauthorized", 401)
        matches = []
        for actor in self.principals:
            if not actor.token_env:
                continue
            try:
                expected = secret(actor.token_env, minimum=32)
            except GatewayError:
                continue
            if secrets.compare_digest(expected, bearer):
                matches.append(actor)
        if len(matches) != 1:
            raise GatewayError("unauthorized", 401)
        return matches[0]


def secret(name: str | None, *, minimum: int = 1) -> str:
    value = os.environ.get(name, "") if name else ""
    if len(value) < minimum or not value.isascii() or not value.isprintable() or " " in value:
        raise GatewayError("gateway_not_configured", 503)
    return value


def load_settings() -> GatewaySettings:
    location = os.environ.get("AGENT_GATEWAY_CONFIG", "").strip()
    if not location:
        raise GatewayError("gateway_disabled", 404)
    try:
        settings = GatewaySettings.model_validate_json(Path(location).read_bytes())
    except (OSError, ValidationError, ValueError):
        raise GatewayError("invalid_gateway_config", 503) from None
    # An inbound channel verification value may never double as a bearer key.
    keys = []
    for actor in settings.principals:
        for name in (actor.token_env, actor.signing_secret_env):
            if name:
                keys.append(name)
    for channel in (settings.telegram, settings.whatsapp, settings.wechat):
        if channel:
            keys.extend(getattr(channel, field) for field in type(channel).model_fields if field.endswith("_env"))
    # Missing credentials only disable their own identity or transport.
    values = [os.environ[name] for name in keys if os.environ.get(name)]
    if len(set(keys)) != len(keys) or len(set(values)) != len(values):
        raise GatewayError("invalid_gateway_config", 503)
    return settings
