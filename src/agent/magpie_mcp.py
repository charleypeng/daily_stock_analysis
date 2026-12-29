"""Bounded Streamable HTTP transport and stock-scoped Magpie web search."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
import json
import math
import os
import re
import threading
from typing import TYPE_CHECKING, Any, Coroutine, Iterator, Optional, TypeVar
from urllib.parse import urlsplit

import httpx

from src.agent.news_evidence import get_current_news_evidence
from src.agent.stock_scope import StockIdentity
from src.agent.tools.execution import check_tool_execution, get_tool_stock_identity
from src.core.stock_execution_context import raise_if_stock_cancelled
from src.llm.native_types import NativeAPIError
from src.llm.sse import iter_sse_events
from src.services.news_citations import NEWS_DOMAINS, PUBLICATION_FIELDS, mentions_subject, public_news_url

if TYPE_CHECKING:
    from src.search_service import SearchResponse, SearchService

_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
_MAX_BYTES = 128 * 1024
_MAX_SECONDS = 8.0
_SLOTS = threading.BoundedSemaphore(4)
_FRAME_END = re.compile(rb"\r\n\r\n|\n\n|\r\r")
_MAX_PAGES = 3
_PAGE_CHARS = 4096
_PUBLICATION_LINE = re.compile(
    r"(?im)^[ \t]*(?:published(?: at| on)?|发布时间|发布日期|公告日期)[ \t]*[:：][ \t]*([^\r\n]*)$"
)
_FETCH_TYPES = {"url": {"string"}, "max_chars": {"integer", "number"}, "offset": {"integer", "number"}}
_SEARCH_TYPES = {
    "query": {"string"}, "count": {"integer", "number"}, "recency_days": {"integer", "number"},
    "allowed_domains": {"array"}, "blocked_domains": {"array"}, "images": {"boolean"},
    "search_context_size": {"string"},
}


class MagpieError(Exception):
    """Only constant diagnostic codes may leave the protocol boundary."""


def valid_memory_project(project: str) -> bool:
    """Use a registered project key. Never send a local directory to a remote host."""
    return bool(
        isinstance(project, str) and len(project) <= 180
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*){2,}", project)
    )


def valid_endpoint(url: str, key: str, *, service: str = "web-search") -> bool:
    """Allow a dedicated endpoint, never a Hub, credential URL or redirect."""
    if not isinstance(url, str) or not isinstance(key, str):
        return False
    if not url or not key or not key.isascii() or not key.isprintable() or " " in key:
        return False
    if len(url) > 2048 or not url.isascii() or not url.isprintable() or any(c in url for c in " \\@?#%"):
        return False
    try:
        parsed = urlsplit(url)
        if service not in {"web-search", "memory"}:
            return False
        if not parsed.hostname or parsed.port == 0 or parsed.path != f"/mcp/magpie/{service}":
            return False
        # Check HTTPX will connect to the very same origin validated above.
        target = httpx.URL(url)
        if target.host != parsed.hostname or target.path != parsed.path:
            return False
        return parsed.scheme == "https" or (
            parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1", "localhost"}
        )
    except (ValueError, httpx.InvalidURL):
        return False


def _matches_option(spec: dict, value: Any) -> bool:
    """Check only the bounds of locally generated options. Never evaluate remote schemas."""
    constraints = spec.keys() - {"type", "description", "title", "default", "examples"}
    if spec["type"] == "array":
        if constraints - {"items", "minItems", "maxItems", "uniqueItems"}:
            return False
        if spec["items"].keys() - {"type", "description", "title"}:
            return False
        unique = spec.get("uniqueItems", False)
        if type(unique) is not bool or (unique and len(set(value)) != len(value)):
            return False
        lower = spec.get("minItems", 0)
        upper = spec.get("maxItems", len(value))
        return type(lower) is int and type(upper) is int and 0 <= lower <= len(value) <= upper

    if constraints - {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"}:
        return False
    for key in constraints:
        bound = spec[key]
        if type(bound) is not int and not (type(bound) is float and math.isfinite(bound)):
            return False
    return (
        spec.get("minimum", value) <= value <= spec.get("maximum", value)
        and spec.get("exclusiveMinimum", -math.inf) < value < spec.get("exclusiveMaximum", math.inf)
    )


def _approved_options(tools: Any, tool_name: str, **options: Any) -> Optional[dict]:
    """Return compatible options for one allowlisted read tool, or None to skip the tool."""
    if tool_name not in ("web_search", "web_fetch") or not isinstance(tools, list):
        return None
    required, allowed = ("query", _SEARCH_TYPES) if tool_name == "web_search" else ("url", _FETCH_TYPES)
    matches = [t for t in tools if isinstance(t, dict) and t.get("name") == tool_name]
    if len(matches) != 1:
        return None
    hints = matches[0].get("annotations", {})
    if not isinstance(hints, dict) or hints.get("readOnlyHint", True) is not True or hints.get("destructiveHint"):
        return None
    schema = matches[0].get("inputSchema")
    if not isinstance(schema, dict) or schema.get("type") != "object" or schema.get("required") != [required]:
        return None
    # Do not send the query against a schema whose constraints we cannot
    # verify locally (references, conditions, commands in extra arguments).
    if schema.keys() - {
        "type", "properties", "required", "additionalProperties", "$schema", "title", "description",
    }:
        return None
    props = schema.get("properties")
    if not isinstance(props, dict) or required not in props or not props.keys() <= allowed.keys():
        return None
    for name, spec in props.items():
        if (not isinstance(spec, dict) or not isinstance(spec.get("type"), str)
                or spec["type"] not in allowed[name]):
            return None
        if name == required and spec.keys() - {"type", "description", "title"}:
            return None
        if spec.keys() & {"$ref", "allOf", "anyOf", "oneOf", "not", "if"}:
            return None
        if spec["type"] == "array":
            items = spec.get("items")
            if not isinstance(items, dict) or items.get("type") != "string":
                return None
        if name in options and not _matches_option(spec, options[name]):
            return None
    return {name: value for name, value in options.items() if name in props}


def _result(payload: Any, request_id: int) -> Optional[dict]:
    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        raise MagpieError("invalid_envelope")
    if "id" not in payload and payload.get("method") in ("notifications/progress", "notifications/message"):
        return None
    if type(payload.get("id")) is not int or payload["id"] != request_id or "method" in payload:
        raise MagpieError("unexpected_message")
    if "error" in payload or not isinstance(payload.get("result"), dict):
        raise MagpieError("rpc_error")
    return payload["result"]


async def _read_result(response: httpx.Response, request_id: int) -> dict:
    mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
    encoding = response.headers.get("content-encoding", "identity")
    if mime not in ("application/json", "text/event-stream") or encoding.lower() != "identity":
        raise MagpieError("unsupported_response")
    buf = bytearray()
    size = 0
    async for data in response.aiter_raw():
        size += len(data)
        if size > _MAX_BYTES:
            raise MagpieError("response_too_large")
        buf.extend(data)
        if mime == "text/event-stream":
            while (end := _FRAME_END.search(buf)) is not None:
                frame = bytes(buf[:end.end()])
                del buf[:end.end()]
                for event in iter_sse_events([frame]):
                    result = _result(json.loads(event.data), request_id)
                    if result is not None:
                        return result
    if mime == "application/json":
        result = _result(json.loads(buf), request_id)
        if result is not None:
            return result
    raise MagpieError("missing_result")


async def _post(client: httpx.AsyncClient, url: str, method: str, params: dict, request_id: int = 0) -> dict:
    try:
        return await _send_http(client, url, method, params, request_id)
    except (asyncio.CancelledError, httpx.TimeoutException):
        # Cancel exactly the in-flight read, never initialization, notifications
        # or a write whose acknowledgement may already have been lost.
        if request_id and method in {"tools/list", "tools/call"} and params.get("name") != "memory_save":
            with suppress(httpx.HTTPError, asyncio.TimeoutError, MagpieError):
                notification = _send_http(client, url, "notifications/cancelled", {"requestId": request_id}, 0)
                await asyncio.wait_for(notification, 0.5)
        raise


async def _send_http(client: httpx.AsyncClient, url: str, method: str, params: dict, request_id: int) -> dict:
    payload = {"jsonrpc": "2.0", "method": method, "params": params}
    if request_id:
        payload["id"] = request_id
    async with client.stream("POST", url, json=payload) as response:
        if response.status_code != (200 if request_id else 202):
            raise MagpieError(f"http_{response.status_code}")
        if not request_id:
            return {}
        if method == "initialize":
            session = response.headers.get("mcp-session-id")
            if session is not None:
                if not re.fullmatch(r"[!-~]{1,256}", session):
                    raise MagpieError("invalid_session")
                client.headers["Mcp-Session-Id"] = session
        return await _read_result(response, request_id)


def _citations(result: dict, key: str) -> Iterator[dict]:
    """Check decoded strings too, including escaped credential echoes in JSON text."""
    for row in search_rows(result):
        citation = {k: row[k] for k in ("title", "url", *PUBLICATION_FIELDS) if k in row}
        if any(isinstance(value, str) and key in value for value in citation.values()):
            raise MagpieError("credential_in_result")
        yield citation


def _tool_content(result: dict) -> tuple[Optional[dict], list]:
    """FastMCP wraps a scalar return in structuredContent.result, also mirrored as text."""
    structured = result.get("structuredContent")
    blocks = result.get("content")
    if isinstance(structured, dict):
        if set(structured) == {"result"} and isinstance(structured["result"], str):
            return None, [{"type": "text", "text": structured["result"]}]
        return structured, []
    return None, blocks if isinstance(blocks, list) else []


def _page_data(result: dict) -> Optional[dict]:
    """Require transport metadata. Never take a redirect decision from Markdown links."""
    page, blocks = _tool_content(result)
    if page is not None:
        return page
    if len(blocks) != 1:
        return None
    block = blocks[0]
    if not isinstance(block, dict) or block.get("type") != "text" or not isinstance(block.get("text"), str):
        return None
    # Native Magpie fetchPart starts with the final URL and an optional
    # title, then a blank line. Never scan the page itself for a URL.
    text = block["text"].replace("\r\n", "\n")
    if text.startswith("URL: "):
        header, separator, body = text.partition("\n\n")
        match = re.fullmatch(r"URL: (\S+)(?:\nTitle: [^\n]*)?", header)
        if not separator or not match:
            return None
        return {"final_url": match[1], "text": body}
    meta = result.get("_meta")
    if isinstance(meta, dict) and "final_url" in meta:
        return {**meta, "text": block["text"]}
    try:
        page = json.loads(block["text"])
    except (ValueError, RecursionError):
        return None
    return page if isinstance(page, dict) else None


def _confirmed_page(result: dict, url: str, identity: StockIdentity, key: str) -> Optional[list]:
    """Corroborate the subject, returning only publication fields, never page content."""
    if result.get("isError", False) is not False:
        return None
    page = _page_data(result)
    if not page or page.get("error"):
        return None
    if not ("final_url" in page or "finalUrl" in page or ("url" in page and page.get("redirects") == [])):
        return None
    dates = []
    for metadata in (page, result.get("_meta", {})):
        if not isinstance(metadata, dict) or metadata.get("location") or metadata.get("redirected", False) is not False:
            return None
        if any(metadata.get(k, []) != [] for k in ("redirects", "redirect_chain", "redirectChain", "history")):
            return None
        if any(metadata.get(k, 200) != 200 for k in ("status", "status_code", "statusCode")):
            return None
        for field in ("url", "final_url", "finalUrl", "requested_url", "requestedUrl"):
            if field in metadata and public_news_url(metadata[field]) != url:
                return None
        dates.extend(metadata[k] for k in PUBLICATION_FIELDS if metadata.get(k) is not None)
    text = page.get("text") or page.get("markdown") or page.get("content")
    if not isinstance(text, str) or key in text:
        return None
    # A symbol found only inside a link target is not a match. Treat an
    # explicit publication line as a date, never copy the surrounding prose.
    visible = re.sub(r"https?://\S+", " ", text[:_PAGE_CHARS], flags=re.I)
    visible = visible.replace("\r\n", "\n").replace("\r", "\n")
    if not mentions_subject(visible, identity.canonical_id):
        return None
    dates.extend(match[1].strip() for match in _PUBLICATION_LINE.finditer(visible))
    return dates


def initialize_params() -> dict:
    return {
        "protocolVersion": _VERSIONS[0], "capabilities": {},
        "clientInfo": {"name": "daily-stock-analysis", "version": "1"},
    }


def protocol_version(hello: dict) -> str:
    capabilities = hello.get("capabilities")
    if (hello.get("protocolVersion") not in _VERSIONS or not isinstance(capabilities, dict)
            or not isinstance(capabilities.get("tools"), dict)):
        raise MagpieError("unsupported_server")
    return hello["protocolVersion"]


@asynccontextmanager
async def local_mcp_client(service: str):
    """Use a fixed local Magpie service chosen by trusted backend code."""
    if service not in ("memory", "artifacts"):
        raise MagpieError("unsupported_local_service")
    # This fixed, user-selected command receives JSON via stdin. Do not pass
    # private data in argv or propagate the application's provider credentials.
    env = {k: os.environ[k] for k in (
        "HOME", "USER", "PATH", "LANG", "TMPDIR", "APPDATA", "LOCALAPPDATA", "USERPROFILE",
        "SYSTEMROOT", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR",
    ) if k in os.environ}
    process = await asyncio.create_subprocess_exec(
        "magpie", "mcp", service, env=env, limit=_MAX_BYTES,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )

    async def send(method: str, params: dict, request_id: int) -> dict:
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if request_id:
            message["id"] = request_id
        process.stdin.write(json.dumps(message).encode() + b"\n")
        await process.stdin.drain()
        if not request_id:
            return {}
        line = await process.stdout.readline()
        result = _result(json.loads(line), request_id)
        if result is None:
            raise MagpieError("missing_result")
        return result

    try:
        protocol_version(await send("initialize", initialize_params(), 1))
        await send("notifications/initialized", {}, 0)
        yield send
    finally:
        process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), timeout=0.5)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
            raise


async def initialize(client: httpx.AsyncClient, url: str) -> None:
    hello = await _post(client, url, "initialize", initialize_params(), 1)
    client.headers["MCP-Protocol-Version"] = protocol_version(hello)
    await _post(client, url, "notifications/initialized", {})


async def _query(
    client: httpx.AsyncClient, url: str, key: str, identity: StockIdentity, service: SearchService,
) -> Optional[SearchResponse]:
    await initialize(client, url)
    request_id = 2
    listing = await _post(client, url, "tools/list", {}, request_id)
    tools = listing.get("tools")
    search = _approved_options(
        tools, "web_search", allowed_domains=list(NEWS_DOMAINS), recency_days=service._effective_news_window_days(),
    )
    if listing.get("nextCursor") or search is None:
        raise MagpieError("search_not_approved")
    fetch = _approved_options(tools, "web_fetch", max_chars=_PAGE_CHARS)
    arguments = {"query": f"{identity.canonical_id} stock news", **search}
    check_tool_execution()
    raise_if_stock_cancelled()
    request_id = 3
    result = await _post(client, url, "tools/call", {
        "name": "web_search", "arguments": arguments,
    }, request_id)
    if result.get("isError", False) is not False:
        raise MagpieError("tool_error")
    evidence = get_current_news_evidence()
    cutoff = evidence.as_of if evidence is not None else None
    response = service.magpie_stock_news(identity, _citations(result, key), as_of=cutoff)
    if not response or fetch is None:
        return response

    verified = []
    for candidate in response.results[:_MAX_PAGES]:
        check_tool_execution()
        raise_if_stock_cancelled()
        request_id += 1
        args = {"url": candidate.url, **fetch}
        page = await _post(client, url, "tools/call", {"name": "web_fetch", "arguments": args}, request_id)
        dates = _confirmed_page(page, candidate.url, identity, key)
        if dates is None:
            continue
        confirmed = service.confirm_magpie_news(candidate, dates, as_of=cutoff)
        if confirmed is not None:
            verified.append(confirmed)
    if not verified:
        raise MagpieError("page_unverified")
    response.results = verified
    return response


@asynccontextmanager
async def mcp_http_client(url: str, key: str, timeout: float):
    headers = {
        "Accept": "application/json, text/event-stream", "Accept-Encoding": "identity",
        "Authorization": f"Bearer {key}",
    }
    async with httpx.AsyncClient(
        headers=headers, trust_env=False, follow_redirects=False, timeout=timeout,
    ) as client:
        try:
            yield client
        finally:
            if "Mcp-Session-Id" in client.headers:
                async def close_session():
                    async with client.stream("DELETE", url):
                        pass

                with suppress(httpx.HTTPError, asyncio.TimeoutError):
                    await asyncio.wait_for(close_session(), 0.5)


_T = TypeVar("_T")


async def wait_for_mcp_read(request: Coroutine[Any, Any, _T], timeout: float) -> _T:
    """Stop a silent web or memory request on tool timeout or stock cancellation."""
    task = asyncio.create_task(request)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    try:
        while not task.done():
            check_tool_execution()
            raise_if_stock_cancelled()
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise MagpieError("deadline_exceeded")
            await asyncio.wait([task], timeout=min(remaining, 0.05))
        return task.result()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def _session(
    url: str, key: str, identity: StockIdentity, service: SearchService, timeout: float,
) -> Optional[SearchResponse]:
    async with mcp_http_client(url, key, timeout) as client:
        return await wait_for_mcp_read(_query(client, url, key, identity, service), timeout)


def search_stock(
    stock_code: str, *, url: str, key: str, service: Optional[SearchService] = None, timeout: float = _MAX_SECONDS,
) -> Optional[SearchResponse]:
    """Called in the synchronous tool worker. Never send model text, names or personal context."""
    if not valid_endpoint(url, key):
        raise MagpieError("invalid_configuration")
    identity = get_tool_stock_identity(stock_code)
    if identity is None or identity.asset_type != "stock":
        raise MagpieError("missing_stock_scope")
    if not re.fullmatch(r"[A-Za-z0-9.^_-]{1,40}", identity.canonical_id):
        raise MagpieError("invalid_stock_id")
    check_tool_execution()
    raise_if_stock_cancelled()
    if not _SLOTS.acquire(blocking=False):
        raise MagpieError("busy")
    try:
        if service is None:
            from src.search_service import get_search_service

            service = get_search_service()
        return asyncio.run(_session(url, key, identity, service, min(timeout, _MAX_SECONDS)))
    except (httpx.HTTPError, httpx.InvalidURL, NativeAPIError, ValueError, RecursionError) as exc:
        raise MagpieError(type(exc).__name__) from None
    finally:
        _SLOTS.release()


def search_rows(payload: dict) -> Iterator[dict]:
    """Read explicit citations only. Skip resources, images and free-form instructions."""
    structured, blocks = _tool_content(payload)
    if structured is not None:
        rows = structured.get("results")
        if isinstance(rows, list):
            yield from (row for row in rows if isinstance(row, dict))
        return
    for block in blocks:
        if not isinstance(block, dict) or block.get("type") != "text":
            continue
        text = block.get("text")
        if not isinstance(text, str):
            continue
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            # Native pagesSaid prints a numbered title and URL, then a
            # snippet that can contain arbitrary Markdown links.
            if text.startswith("1. "):
                for match in re.finditer(r"(?m)^\d{1,2}\. ([^\r\n]{1,240}) — (https://\S{1,2048})\r?$", text):
                    yield {"title": match[1], "url": match[2]}
                continue
            for match in re.finditer(r"\[([^\]\r\n]{1,240})\]\((https://[^\s)]{1,2048})\)", text):
                yield {"title": match[1], "url": match[2]}
            continue
        rows = data.get("results") if isinstance(data, dict) else data
        if isinstance(rows, list):
            yield from (row for row in rows if isinstance(row, dict))
