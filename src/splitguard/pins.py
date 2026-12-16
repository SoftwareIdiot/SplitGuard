"""Create and verify local, versioned fingerprints of approved tool lists."""

import hashlib
import json
import os
import re
from decimal import Decimal
from pathlib import Path

from .snapshot import ID, MAX_SERVERS, MAX_TOOLS, Catalog, read_json

FORMAT = "splitguard/v1"
MAX_LOCK = 1024 * 1024
FIELDS = {"name", "title", "description", "annotations", "inputSchema", "outputSchema"}
SHA256 = re.compile("[a-f0-9]{64}")


def _canonical(value: object) -> str:
    """Sort object keys only. Preserve array order, string contents and decimal precision."""
    if isinstance(value, dict):
        pairs = (json.dumps(k) + ":" + _canonical(value[k]) for k in sorted(value))
        return "{" + ",".join(pairs) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(_canonical, value)) + "]"
    if isinstance(value, Decimal):
        return str(value)
    return json.dumps(value, allow_nan=False)


def _digest(value: object) -> str:
    return hashlib.sha256(_canonical(value).encode("ascii")).hexdigest()


def manifest(catalog: Catalog) -> dict:
    tools = []
    for tool_id, raw in catalog.definitions.items():
        hashes = {k: _digest(raw[k]) for k in sorted(FIELDS & raw.keys())}
        # Unknown extension keys can themselves contain sensitive text.
        extra = {k: v for k, v in raw.items() if k not in FIELDS}
        if extra:
            hashes["extensions"] = _digest(extra)
        tools.append({"id": tool_id, "fields": hashes})
    return {"format": FORMAT, "servers": catalog.servers, "tools": tools}


def write_lock(path: Path, approved: dict) -> None:
    if not approved["tools"]:
        raise ValueError("cannot pin an empty tool list")
    content = (json.dumps(approved, indent=2) + "\n").encode("ascii")
    if len(content) > MAX_LOCK:
        raise ValueError("lock exceeds size limit")
    # O_EXCL protects existing files and symlinks, including concurrent approvals.
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError as exc:
        raise ValueError("lock already exists, choose a new path after review") from exc
    with os.fdopen(fd, "wb") as stream:
        stream.write(content)


def _valid(lock: object) -> bool:
    if not isinstance(lock, dict) or set(lock) != {"format", "servers", "tools"}:
        return False
    servers, tools = lock["servers"], lock["tools"]
    if lock["format"] != FORMAT or not isinstance(servers, list) or not isinstance(tools, list):
        return False
    if not (0 < len(servers) <= MAX_SERVERS and 0 < len(tools) <= MAX_TOOLS):
        return False
    if not all(isinstance(s, str) and ID.fullmatch(s) for s in servers):
        return False
    positions = {server: i for i, server in enumerate(servers)}
    if len(positions) != len(servers):
        return False
    seen = set()
    last = -1
    for entry in tools:
        if not isinstance(entry, dict) or set(entry) != {"id", "fields"}:
            return False
        key, fields = entry["id"], entry["fields"]
        if not isinstance(key, str) or key in seen or not isinstance(fields, dict):
            return False
        server, _, name = key.partition("/")
        if server not in positions or positions[server] < last or not ID.fullmatch(name):
            return False
        if fields.keys() - FIELDS - {"extensions"} or fields.get("name") != _digest(name):
            return False
        if not all(isinstance(h, str) and SHA256.fullmatch(h) for h in fields.values()):
            return False
        seen.add(key)
        last = positions[server]
    return True


def read_lock(path: Path) -> dict:
    with path.open("rb") as stream:
        raw = stream.read(MAX_LOCK + 1)
    if len(raw) > MAX_LOCK:
        raise ValueError("lock exceeds size limit")
    data = read_json(raw)
    if not _valid(data):
        raise ValueError("invalid or unsupported SplitGuard lock")
    return data


def _index(data: dict, kind: str) -> dict:
    if kind == "servers":
        return dict.fromkeys(data[kind])
    return {item["id"]: item["fields"] for item in data[kind]}


def compare(approved: dict, current: dict) -> list[dict]:
    changes = []
    for kind in ("servers", "tools"):
        old, new = _index(approved, kind), _index(current, kind)
        for action, items in (
            ("removed", old.keys() - new.keys()),
            ("added", new.keys() - old.keys()),
        ):
            for item in sorted(items):
                changes.append({"scope": kind, "change": action, "id": item})
        if [x for x in old if x in new] != [x for x in new if x in old]:
            changes.append({"scope": kind, "change": "reordered"})
        if kind == "tools":
            for key in sorted(old.keys() & new.keys()):
                before, after = old[key], new[key]
                fields = sorted(
                    k for k in before.keys() | after.keys() if before.get(k) != after.get(k)
                )
                if fields:
                    changes.append(
                        {"scope": kind, "change": "modified", "id": key, "fields": fields}
                    )
    return changes
