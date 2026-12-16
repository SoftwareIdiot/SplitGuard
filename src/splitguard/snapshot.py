"""Parse captured tools/list results without starting any MCP server."""

import json
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 4 * 1024 * 1024
MAX_TOOLS = 512
ID = re.compile(r"[a-zA-Z0-9_.-]{1,128}")


def normalize(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    visible = "".join(ch for ch in folded if unicodedata.category(ch) != "Cf")
    return " ".join(visible.split())


def pointer(key: str) -> str:
    return key.replace("~", "~0").replace("/", "~1")


@dataclass(frozen=True)
class Tool:
    server: str
    name: str
    fields: dict[str, str]
    inputs: dict[str, str | None]
    outputs: dict[str, str | None]

    @property
    def id(self) -> str:
        return f"{self.server}/{self.name}"


def _strings(value: object, path: str, depth: int = 0) -> Iterator[tuple[str, str]]:
    if depth > 32 or len(path) > 1024:
        raise ValueError("schema exceeds 32 levels or 1024 characters per field path")
    if isinstance(value, str):
        if len(value) > 32768:
            raise ValueError("metadata string exceeds 32768 characters")
        yield path, normalize(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            if len(key) > 256 or not key.isprintable():
                raise ValueError("invalid schema key")
            yield from _strings(item, f"{path}/{pointer(key)}", depth + 1)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _strings(item, f"{path}/{i}", depth + 1)


def _identifier(value: object) -> str:
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("expected a server or tool ID of 1-128 letters, digits, _, . or -")
    return value


def _parse_tool(server: str, raw: object) -> Tool:
    if not isinstance(raw, dict):
        raise ValueError("each tool must be an object")
    name = _identifier(raw.get("name"))
    fields = {}
    properties = {}
    for key in ("name", "title", "description", "annotations", "inputSchema", "outputSchema"):
        if key not in raw:
            continue
        value = raw[key]
        if key in ("name", "title", "description"):
            if not isinstance(value, str):
                raise ValueError(f"{server}/{name} has invalid {key}")
        elif not isinstance(value, dict):
            raise ValueError(f"{server}/{name} has invalid {key}")
        if key.endswith("Schema"):
            props = value.get("properties", {})
            if not isinstance(props, dict):
                raise ValueError(f"{server}/{name} has invalid properties")
            # A missing type or a union stays unknown. Do not attempt full schema inference.
            properties[key] = {
                label: spec["type"]
                if isinstance(spec, dict) and isinstance(spec.get("type"), str)
                else None
                for label, spec in props.items()
            }
        fields.update(_strings(value, "/" + key))
    return Tool(
        server,
        name,
        fields,
        properties.get("inputSchema", {}),
        properties.get("outputSchema", {}),
    )


def parse(data: object, default_server: str = "local") -> list[Tool]:
    """Accept an ordered bundle, a tools/list result or a JSON-RPC response."""
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    servers = data.get("servers", [data.get("result", data)])
    if not isinstance(servers, list) or not servers:
        raise ValueError("expected a non-empty servers array")
    tools = []
    seen = set()
    for entry in servers:
        if not isinstance(entry, dict) or not isinstance(entry.get("tools"), list):
            raise ValueError("expected a tools array in each server")
        if entry.get("nextCursor") is not None:
            raise ValueError("incomplete tools/list capture, merge all pages before scanning")
        server = _identifier(
            entry.get("id") if "servers" in data else entry.get("id", default_server)
        )
        if server in seen:
            raise ValueError(f"duplicate server ID {server}")
        seen.add(server)
        if len(tools) + len(entry["tools"]) > MAX_TOOLS:
            raise ValueError(f"maximum {MAX_TOOLS} tools per scan")
        tools.extend(_parse_tool(server, tool) for tool in entry["tools"])
    return tools


def _unique(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def load(paths: list[Path]) -> list[Tool]:
    budget = MAX_BYTES
    tools = []
    for path in paths:
        with path.open("rb") as stream:
            raw = stream.read(budget + 1)
        budget -= len(raw)
        if budget < 0:
            raise ValueError("maximum combined snapshot size is 4 MiB")
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
        tools.extend(parse(data, path.stem))
        if len(tools) > MAX_TOOLS:
            raise ValueError(f"maximum {MAX_TOOLS} tools per scan")
    return tools
