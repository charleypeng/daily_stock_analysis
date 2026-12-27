"""Scoped tool descriptors for REST discovery and the existing MCP stdio host."""

from __future__ import annotations

from pydantic import TypeAdapter, ValidationError

from src.gateway.commands import Confirm, Market, Providers, RequestId, available
from src.gateway.service import execute
from src.gateway.settings import GatewayError, Principal, load_settings, secret


def _annotations(model):
    hints = {
        "readOnlyHint": not model.effect,
        "openWorldHint": (issubclass(model, Market) and model is not Providers) or model is Confirm,
    }
    if model.effect:
        # Previews only add a pending receipt. Confirm and cancel consume it.
        hints.update(destructiveHint=issubclass(model, Confirm), idempotentHint=True)
    return hints


def _result_schema():
    return {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}, "result": {"type": "object"}, "error": {"type": "string"}},
        "required": ["ok"],
        "oneOf": [
            {"properties": {"ok": {"const": True}}, "required": ["result"]},
            {"properties": {"ok": {"const": False}}, "required": ["error"]},
        ],
        "additionalProperties": False,
    }


def descriptors(actor: Principal) -> list[dict]:
    tools = []
    for name, model in available(actor).items():
        schema = model.model_json_schema()
        schema["properties"].pop("action", None)
        if model.effect:
            schema["properties"]["request_id"] = {
                **TypeAdapter(RequestId).json_schema(),
                "description": "Unique request ID. Reuse the ID only for a retry of the identical request.",
            }
            schema.setdefault("required", []).append("request_id")
        tools.append(
            {
                "name": f"dsa_{name}",
                "description": model.__doc__ or name,
                "inputSchema": schema,
                "annotations": _annotations(model),
                "outputSchema": _result_schema(),
            }
        )
    return tools


class GatewayMcpSurface:
    """Only configured scopes. No inherited administrative, portfolio or macro access."""

    structured_results = True

    @staticmethod
    def _actor():
        return load_settings().authenticate(secret("DSA_GATEWAY_CLIENT_KEY", minimum=32))

    def __init__(self):
        self._actor()

    def list_tools(self):
        return descriptors(self._actor())

    def list_resources(self):
        return []

    def read_resource(self, uri):
        return {"ok": False, "error": "resource_not_found"}

    def call_tool(self, name, arguments=None):
        try:
            actor = self._actor()
            if not isinstance(name, str) or not name.startswith("dsa_"):
                raise GatewayError("tool_not_allowed")
            model = available(actor).get(name[4:])
            if model is None:
                raise GatewayError("tool_not_allowed")
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict) or "action" in arguments:
                raise GatewayError("invalid_command")
            args = dict(arguments)
            request_id = TypeAdapter(RequestId).validate_python(args.pop("request_id", None)) if model.effect else None
            command = model.model_validate(args)
            return {"ok": True, "result": execute(actor, "mcp", command, event_id=request_id)}
        except GatewayError as exc:
            return {"ok": False, "error": exc.code}
        except ValidationError:
            return {"ok": False, "error": "invalid_command"}
