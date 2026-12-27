"""Machine and verified messaging routes, independent of browser login cookies."""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ValidationError
from starlette.concurrency import run_in_threadpool

from api.v1.endpoints.quant import Feeds, Provider, Symbol, trade_stream
from src.gateway.callbacks import check_timestamp, incoming, reply, verify_challenge
from src.gateway.commands import COMMAND, Command, RequestId
from src.gateway.mcp import descriptors
from src.gateway.service import execute, limiter
from src.gateway.settings import GatewayError, Principal, load_settings, secret


class _CallbackAccessFilter(logging.Filter):
    """Uvicorn access logs include URL parameters used by native callback handshakes."""

    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, path, version, status = record.args
            if isinstance(path, str) and "/api/gateway/v1/callbacks/" in path:
                record.args = (client, method, path.partition("?")[0], version, status)
        return True


def protect_callback_logs():
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, _CallbackAccessFilter) for item in access.filters):
        access.addFilter(_CallbackAccessFilter())


class _Route(APIRoute):
    """Bound raw callback sizes and never echo secrets or command contents in validation errors."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def checked(request: Request):
            try:
                request.state.gateway = await run_in_threadpool(load_settings)
                if request.method == "POST":
                    length = request.headers.get("content-length", "")
                    if not length.isdecimal() or len(length) > 6 or not 1 <= int(length) <= 65536:
                        raise GatewayError("invalid_content_length", 413)
                response = await handler(request)
                response.headers["Cache-Control"] = "no-store"
                return response
            except GatewayError as exc:
                return JSONResponse(
                    {"ok": False, "error": exc.code}, status_code=exc.status, headers={"Cache-Control": "no-store"}
                )
            except (RequestValidationError, ValidationError):
                return JSONResponse(
                    {"ok": False, "error": "invalid_command"}, status_code=422, headers={"Cache-Control": "no-store"}
                )

        return checked


class GatewayResult(BaseModel):
    ok: Literal[True] = True
    result: dict


class GatewayFailure(BaseModel):
    ok: Literal[False] = False
    error: str


router = APIRouter(
    route_class=_Route,
    responses={code: {"model": GatewayFailure} for code in (400, 401, 403, 404, 409, 413, 422, 429, 503)},
)
bearer = HTTPBearer(
    scheme_name="AgentBearer",
    description="Dedicated AGENT_GATEWAY_CONFIG principal token. Browser sessions are not accepted.",
    auto_error=False,
)


def _actor(request: Request, credential: HTTPAuthorizationCredentials | None = Depends(bearer)):
    return request.state.gateway.authenticate(credential.credentials if credential else None)


Actor = Annotated[Principal, Depends(_actor)]
Key = Annotated[RequestId, Header(alias="Idempotency-Key")]


@router.get("/tools")
def tools(actor: Actor):
    return {
        "version": 1,
        "tools": descriptors(actor),
        "rest": {
            "method": "POST",
            "path": "/api/gateway/v1/commands",
            "action_from_name": "remove dsa_ prefix",
            "request_id_header": "Idempotency-Key",
        },
    }


@router.get("/stream", response_class=StreamingResponse, responses={200: {"content": {"text/event-stream": {}}}})
async def market_stream(
    request: Request,
    actor: Actor,
    symbol: Symbol,
    feeds: Feeds,
    provider: Provider = "auto",
    bucket_seconds: Literal["1", "5", "15", "60"] = "5",
):
    """Bearer-authenticated live paper feed. Reconnect with current credentials at session end."""
    actor.require("market:read")
    limiter.check(actor)
    return trade_stream(request, symbol, feeds, provider, bucket_seconds, duration_seconds=300)


@router.post("/commands", response_model=GatewayResult)
def commands(body: Command, actor: Actor, idempotency_key: Annotated[RequestId | None, Header()] = None):
    """For effects send Idempotency-Key. Read-only requests need no receipt."""
    return {"ok": True, "result": execute(actor, "rest", body, event_id=idempotency_key)}


@router.post("/webhook/{principal}", response_model=GatewayResult)
async def webhook(
    principal: str,
    request: Request,
    idempotency_key: Key,
    x_dsa_timestamp: Annotated[str, Header()],
    x_dsa_signature: Annotated[str, Header()],
):
    """Signed events over the exact JSON bytes. Retry with the original event ID."""
    actor = request.state.gateway.by_name(principal)
    if not actor.signing_secret_env:
        raise GatewayError("unauthorized", 401)
    check_timestamp(x_dsa_timestamp)
    body = await request.body()
    signed = f"{principal}.{x_dsa_timestamp}.{idempotency_key}.".encode() + body
    digest = hmac.new(secret(actor.signing_secret_env, minimum=32).encode(), signed, hashlib.sha256).hexdigest()
    if not x_dsa_signature.isascii() or not secrets.compare_digest("sha256=" + digest, x_dsa_signature):
        raise GatewayError("unauthorized", 401)
    command = COMMAND.validate_json(body)
    result = await run_in_threadpool(execute, actor, "webhook", command, event_id=idempotency_key)
    return {"ok": True, "result": result}


@router.get("/callbacks/{channel}", response_class=PlainTextResponse)
def challenge(channel: str, request: Request):
    return verify_challenge(request.state.gateway, channel, request.query_params)


@router.post("/callbacks/{channel}", response_class=PlainTextResponse)
async def callback(channel: str, request: Request, tasks: BackgroundTasks):
    settings = request.state.gateway
    messages = await run_in_threadpool(
        incoming, settings, channel, request.headers, request.query_params, await request.body()
    )
    for message in messages:
        tasks.add_task(reply, message)
    return "success"
