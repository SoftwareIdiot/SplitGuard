"""Parse captured tools/list results without starting any MCP server."""

import json
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

MAX_BYTES = 4 * 1024 * 1024
MAX_TOOLS = 512
MAX_SERVERS = 512
MAX_TEXT_FIELDS = 50000
MAX_POINTER_CHARS = 4 * MAX_BYTES
ID = re.compile(r"[a-zA-Z0-9_.-]{1,128}")


def _normalize(text: str) -> tuple[str, bool]:
    folded = unicodedata.normalize("NFKC", text).casefold()
    visible = "".join(ch for ch in folded if unicodedata.category(ch) != "Cf")
    return " ".join(visible.split()), visible != folded


def pointer(key: str) -> str:
    return key.replace("~", "~0").replace("/", "~1")


@dataclass(frozen=True)
class Tool:
    server: str
    name: str
    fields: dict[str, str]
    inputs: dict[str, str | None]
    outputs: dict[str, str | None]
    format_controls: set[str]
    property_names: set[str]

    @property
    def id(self) -> str:
        return f"{self.server}/{self.name}"


@dataclass
class Catalog:
    """One read supplies both the original definitions and the normalized scan."""

    servers: list[str]
    tools: list[Tool]
    definitions: dict[str, dict]


def _strings(value: object, path: str, depth: int = 0) -> Iterator[tuple[str, str, bool]]:
    if depth > 32 or len(path) > 1024:
        raise ValueError("schema exceeds 32 levels or 1024 characters per field path")
    if isinstance(value, str):
        if len(value) > 32768:
            raise ValueError("metadata string exceeds 32768 characters")
        yield path, value, False
    elif isinstance(value, dict):
        for key, item in value.items():
            if len(key) > 256 or not key.isprintable():
                raise ValueError("invalid schema key")
            child = f"{path}/{pointer(key)}"
            if path.endswith("/properties") and isinstance(item, (dict, bool)):
                yield child, key, True
            yield from _strings(item, child, depth + 1)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _strings(item, f"{path}/{i}", depth + 1)


def _identifier(value: object) -> str:
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("expected a server or tool ID of 1-128 letters, digits, _, . or -")
    return value


def _parse_tool(server: str, raw: object, field_limit: int, pointer_limit: int) -> Tool:
    if not isinstance(raw, dict):
        raise ValueError("each tool must be an object")
    name = _identifier(raw.get("name"))
    fields = {}
    properties = {}
    controls, names = set(), set()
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
        # A short JSON array can expand into many copies of a long parent path.
        for path, text, is_name in _strings(value, "/" + key):
            pointer_limit -= len(path)
            if len(fields) >= field_limit or pointer_limit < 0:
                raise ValueError("metadata expansion limit exceeded, reduce snapshot size")
            fields[path], stripped = _normalize(text)
            if stripped:
                controls.add(path)
            if is_name:
                names.add(path)
    return Tool(
        server,
        name,
        fields,
        properties.get("inputSchema", {}),
        properties.get("outputSchema", {}),
        controls,
        names,
    )


def _append(catalog: Catalog, data: object, default_server: str) -> None:
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    if "error" in data or sum(k in data for k in ("result", "servers", "tools")) != 1:
        raise ValueError("expected one unambiguous, successful tools/list capture")
    servers = data.get("servers", [data.get("result", data)])
    if not isinstance(servers, list) or not servers:
        raise ValueError("expected a non-empty servers array")
    if len(catalog.servers) + len(servers) > MAX_SERVERS:
        raise ValueError(f"maximum {MAX_SERVERS} servers per scan")
    field_limit = MAX_TEXT_FIELDS - sum(len(t.fields) for t in catalog.tools)
    pointer_limit = MAX_POINTER_CHARS - sum(len(p) for t in catalog.tools for p in t.fields)
    for entry in servers:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("tools"), list)
            or "error" in entry
        ):
            raise ValueError("expected a tools array in each server")
        if entry.get("nextCursor") is not None:
            raise ValueError("incomplete tools/list capture, merge all pages before scanning")
        server = _identifier(
            entry.get("id") if "servers" in data else entry.get("id", default_server)
        )
        if server in catalog.servers:
            raise ValueError(f"duplicate server ID {server}")
        catalog.servers.append(server)
        if len(catalog.tools) + len(entry["tools"]) > MAX_TOOLS:
            raise ValueError(f"maximum {MAX_TOOLS} tools per scan")
        for raw in entry["tools"]:
            tool = _parse_tool(server, raw, field_limit, pointer_limit)
            field_limit -= len(tool.fields)
            pointer_limit -= sum(map(len, tool.fields))
            if tool.id in catalog.definitions:
                raise ValueError(f"duplicate tool ID {tool.id}")
            catalog.tools.append(tool)
            catalog.definitions[tool.id] = raw


def parse(data: object, default_server: str = "local") -> list[Tool]:
    """Accept an ordered bundle, a tools/list result or a JSON-RPC response."""
    return parse_catalog(data, default_server).tools


def parse_catalog(data: object, default_server: str = "local") -> Catalog:
    """Build a catalog from a complete in-memory tool list."""
    catalog = Catalog([], [], {})
    _append(catalog, data, default_server)
    return catalog


def _unique(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(_: str) -> None:
    raise ValueError("non-finite numbers are invalid JSON")


def read_json(raw: bytes) -> object:
    try:
        return json.loads(
            raw.decode("utf-8-sig"),
            object_pairs_hook=_unique,
            parse_float=Decimal,
            parse_constant=_reject_constant,
        )
    except InvalidOperation as exc:
        raise ValueError("invalid decimal in JSON") from exc


def read_catalog(paths: list[Path]) -> Catalog:
    budget = MAX_BYTES
    catalog = Catalog([], [], {})
    for path in paths:
        with path.open("rb") as stream:
            raw = stream.read(budget + 1)
        budget -= len(raw)
        if budget < 0:
            raise ValueError("maximum combined snapshot size is 4 MiB")
        _append(catalog, read_json(raw), path.stem)
    return catalog


def load(paths: list[Path]) -> list[Tool]:
    return read_catalog(paths).tools
