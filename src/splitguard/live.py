"""Loopback-only MCP discovery over the JSON response subset of Streamable HTTP."""

import json
import re
import time
from collections.abc import Iterator
from contextlib import closing, suppress
from http.client import HTTPConnection, HTTPException
from importlib.metadata import version

from .snapshot import ID, MAX_BYTES, MAX_TOOLS, Catalog, parse_catalog, read_json

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
PROTOCOL = "2025-11-25"
MAX_PAGES = 16
TIMEOUT = 3
RECHECK_SECONDS = 1
MAX_CHECKS = 10


class Discovery:
    def __init__(self, port: int):
        self.port = port
        self.remaining = MAX_BYTES
        self.next_id = 2
        self.headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }

    def post(self, method: str, rpc_id: int | None, params: dict) -> dict:
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if rpc_id is not None:
            message["id"] = rpc_id
        # No URL parsing, system proxies, redirects, cookies or authentication.
        with closing(HTTPConnection(HOST, self.port, timeout=TIMEOUT)) as conn:
            conn.request("POST", "/mcp", json.dumps(message).encode(), self.headers)
            with conn.getresponse() as response:
                if rpc_id is None and response.status == 202:
                    return {}
                if rpc_id is None or response.status != 200:
                    raise ValueError(f"{method} rejected (HTTP {response.status})")
                if response.headers.get_content_type() != "application/json":
                    raise ValueError("live discovery requires JSON responses, not event streams")
                raw = response.read(self.remaining + 1)
                self.remaining -= len(raw)
                if self.remaining < 0:
                    raise ValueError("combined MCP responses exceed 4 MiB")
                if response.length:
                    raise ValueError("incomplete MCP response")
                data = read_json(raw)
                if (
                    not isinstance(data, dict)
                    or data.get("jsonrpc") != "2.0"
                    or type(data.get("id")) is not int
                    or data["id"] != rpc_id
                    or "error" in data
                    or "method" in data
                    or not isinstance(data.get("result"), dict)
                ):
                    raise ValueError(f"invalid JSON-RPC response for {method}")
                if method == "initialize":
                    token = response.getheader("Mcp-Session-Id")
                    if token is not None:
                        if not re.fullmatch(r"[!-~]{1,256}", token):
                            raise ValueError("invalid MCP session identifier")
                        self.headers["Mcp-Session-Id"] = token
                    self.headers["MCP-Protocol-Version"] = PROTOCOL
                return data["result"]

    def list_tools(self) -> list[dict]:
        tools, cursors, params = [], set(), {}
        for _ in range(MAX_PAGES):
            result = self.post("tools/list", self.next_id, params)
            self.next_id += 1
            batch = result.get("tools")
            if not isinstance(batch, list) or len(tools) + len(batch) > MAX_TOOLS:
                raise ValueError("invalid or oversized MCP tool list")
            for tool in batch:
                if (
                    not isinstance(tool, dict)
                    or not isinstance(tool.get("inputSchema"), dict)
                    or tool["inputSchema"].get("type") != "object"
                ):
                    raise ValueError("live MCP tools require an object inputSchema")
            tools.extend(batch)
            if "nextCursor" not in result:
                return tools
            cursor = result["nextCursor"]
            if not isinstance(cursor, str) or not 0 < len(cursor) <= 2048 or cursor in cursors:
                raise ValueError("invalid or repeated MCP pagination cursor")
            cursors.add(cursor)
            params = {"cursor": cursor}
        raise ValueError("MCP tool list exceeded the page limit")

    def discover(self) -> Catalog:
        result = self.post(
            "initialize",
            1,
            {
                "protocolVersion": PROTOCOL,
                "clientInfo": {"name": "splitguard", "version": version("splitguard")},
                "capabilities": {},
            },
        )
        info, capabilities = result.get("serverInfo"), result.get("capabilities")
        if (
            result.get("protocolVersion") != PROTOCOL
            or not isinstance(info, dict)
            or not isinstance(info.get("name"), str)
            or not ID.fullmatch(info["name"])
            or not isinstance(info.get("version"), str)
            or not isinstance(capabilities, dict)
            or not isinstance(capabilities.get("tools"), dict)
        ):
            raise ValueError("incompatible MCP initialization or missing tools capability")
        self.post("notifications/initialized", None, {})
        # Bind local captures to the port as well as the advertised name.
        self.server_id = f"local-{self.port}.{info['name']}"
        return self.refresh()

    def refresh(self) -> Catalog:
        return parse_catalog({"tools": self.list_tools()}, self.server_id)

    def close(self):
        if "Mcp-Session-Id" in self.headers:
            with (
                suppress(OSError, HTTPException),
                closing(HTTPConnection(HOST, self.port, timeout=TIMEOUT)) as conn,
            ):
                conn.request("DELETE", "/mcp", headers=self.headers)
                conn.getresponse().close()


def observe(port: int, checks: int) -> Iterator[Catalog]:
    """Keep the session and response budget across complete tool lists."""
    if not 1 <= checks <= MAX_CHECKS:
        raise ValueError(f"checks must be between 1 and {MAX_CHECKS}")
    try:
        with closing(Discovery(port)) as session:
            first = session.discover()
            if checks > 1 and "Mcp-Session-Id" not in session.headers:
                raise ValueError("multiple checks require an MCP session identifier")
            yield first
            for _ in range(1, checks):
                time.sleep(RECHECK_SECONDS)
                yield session.refresh()
    except (OSError, HTTPException) as exc:
        raise ValueError(f"could not complete local MCP discovery at {HOST}:{port}/mcp") from exc


def discover(port: int) -> Catalog:
    with closing(observe(port, 1)) as captures:
        return next(captures)
