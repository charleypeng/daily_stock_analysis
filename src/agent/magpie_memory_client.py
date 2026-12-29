"""Project-scoped Magpie Memory client. No model-facing tool registration."""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import re
from typing import Awaitable, Callable
from urllib.parse import urlsplit

from src.agent.magpie_mcp import (
    MagpieError, _post, initialize, local_mcp_client,
    mcp_http_client, valid_endpoint, valid_memory_project,
)
from src.core.stock_execution_context import raise_if_stock_cancelled

Rpc = Callable[[str, dict, int], Awaitable[dict]]
_REQUIRED = {
    "memory_context": {"project": "string"},
    "memory_search": {
        "project": "string", "scope": "string", "kind": "string", "tags": "array", "limit": "integer",
    },
    "memory_save": {
        "project": "string", "scope": "string", "kind": "string", "tags": "array", "text": "string", "id": "string",
    },
}


def _check_tools(listing: dict, write: bool) -> None:
    tools = listing.get("tools")
    if listing.get("nextCursor") or not isinstance(tools, list):
        raise MagpieError("invalid_memory_tools")
    for name, fields in _REQUIRED.items():
        if name == "memory_save" and not write:
            continue
        matches = [t for t in tools if isinstance(t, dict) and t.get("name") == name]
        schema = matches[0].get("inputSchema") if len(matches) == 1 else None
        if (not isinstance(schema, dict) or schema.get("type") != "object"
                or schema.get("required", []) != (["text"] if name == "memory_save" else [])):
            raise MagpieError("unsupported_memory_tool")
        props = schema.get("properties")
        for key, typ in fields.items():
            spec = props.get(key) if isinstance(props, dict) else None
            if not isinstance(spec, dict) or spec.get("type") != typ:
                raise MagpieError("invalid_memory_schema")
            if typ == "array" and spec.get("items") != {"type": "string"}:
                raise MagpieError("invalid_memory_tags")


@asynccontextmanager
async def _transport(config, timeout: float):
    mode = getattr(config, "magpie_memory_transport", "http")
    if mode == "stdio":
        async with local_mcp_client("memory") as send:
            yield send
        return
    url, key = config.magpie_mcp_url, config.magpie_mcp_api_key
    if mode != "http" or not (valid_endpoint(url, key) or valid_endpoint(url, key, service="memory")):
        raise MagpieError("invalid_memory_configuration")
    url = urlsplit(url)._replace(path="/mcp/magpie/memory").geturl()
    async with mcp_http_client(url, key, timeout) as client:
        await initialize(client, url)

        async def send(method: str, params: dict, request_id: int) -> dict:
            return await _post(client, url, method, params, request_id)

        yield send


@dataclass(frozen=True)
class MemoryMatch:
    id: str = field(repr=False)
    updated: str
    tags: frozenset[str]
    text: str = field(repr=False)


class MemoryClient:
    """Read the native Magpie text protocol. Refuse unscoped or ambiguous results."""

    def __init__(self, project: str, send: Rpc, write: bool):
        self.project = project
        self._send = send
        self._write = write
        self._request_id = 2

    async def _call(self, name: str, args: dict) -> dict:
        if name not in _REQUIRED or (name == "memory_save" and not self._write):
            raise MagpieError("unauthorized_memory_tool")
        raise_if_stock_cancelled()
        self._request_id += 1
        result = await self._send("tools/call", {
            "name": name, "arguments": {**args, "project": self.project},
        }, self._request_id)
        if result.get("isError", False) is not False:
            raise MagpieError("memory_tool_failed")
        return result

    async def check_project(self):
        _check_tools(await self._send("tools/list", {}, 2), self._write)
        ctx = (await self._call("memory_context", {})).get("structuredContent")
        project = ctx.get("project") if isinstance(ctx, dict) else None
        if (not isinstance(project, dict) or project.get("key") != self.project
                or project.get("scope") != "project:" + self.project):
            raise MagpieError("memory_project_mismatch")

    async def search(self, tags: list[str], limit: int = 50) -> list[MemoryMatch]:
        result = await self._call("memory_search", {
            "scope": "project", "kind": "episode", "tags": tags, "limit": limit,
        })
        blocks = result.get("content")
        if (not isinstance(blocks, list) or len(blocks) != 1 or not isinstance(blocks[0], dict)
                or blocks[0].get("type") != "text" or not isinstance(blocks[0].get("text"), str)):
            raise MagpieError("invalid_memory_content")
        text = blocks[0]["text"].strip()
        footer = f"(looked in: project {self.project})"
        if text == "Nothing is remembered here yet. " + footer:
            return []
        lines = text.splitlines()
        if not 2 <= len(lines) <= limit + 1 or lines[-1] != footer:
            raise MagpieError("unverified_memory_search")
        matches = []
        seen_ids = set()
        seen_sources = set()
        for line in lines[:-1]:
            row = re.fullmatch(
                r"\[(m_[a-f0-9]{12})\] episode, this project \(" + re.escape(self.project)
                + r"\), (#[a-z0-9-]+(?: #[a-z0-9-]+)*)(?:, pinned)?, "
                r"(\d{4}-\d\d-\d\dT\d\d:\d\d(?:Z|[-+]\d\d:\d\d)): (Daily Stock \[([a-f0-9]{24})\] .+)",
                line,
            )
            if not row:
                raise MagpieError("invalid_memory_record")
            found = frozenset(t[1:] for t in row[2].split())
            if not found.issuperset(tags) or "dsa-item-" + row[5] not in found:
                raise MagpieError("memory_tag_mismatch")
            if row[1] in seen_ids or row[5] in seen_sources:
                raise MagpieError("ambiguous_memory_source")
            seen_ids.add(row[1])
            seen_sources.add(row[5])
            matches.append(MemoryMatch(row[1], row[3], found, row[4]))
        return matches

    async def find_source(self, tags: list[str]) -> MemoryMatch | None:
        """Refuse duplicate or retagged sources before comparison and after saving."""
        current = await self.search([tags[0], tags[2]], limit=2)
        if len(current) > 1 or (current and current[0].tags != set(tags)):
            raise MagpieError("ambiguous_memory_source")
        return current[0] if current else None

    async def save_verified(self, args: dict, current: MemoryMatch | None) -> None:
        if current:
            args = {**args, "id": current.id}
        await self._call("memory_save", args)
        verified = await self.find_source(args["tags"])
        if not verified or verified.text != args["text"] or (current and current.id != verified.id):
            raise MagpieError("memory_write_unconfirmed")


@asynccontextmanager
async def memory_client(config, *, timeout: float, write: bool = False):
    project = config.magpie_memory_project
    if not valid_memory_project(project):
        raise MagpieError("invalid_memory_project")
    async with _transport(config, timeout) as send:
        client = MemoryClient(project, send, write)
        await client.check_project()
        yield client
