"""One tools-only MCP session. All transitions run on the same event loop."""

import time
from dataclasses import dataclass, field

from .analysis import analyze
from .live import MAX_PAGES, PROTOCOL
from .pins import compare, manifest
from .snapshot import ID, MAX_BYTES, MAX_TOOLS, parse_catalog

MAX_PENDING = 32
MAX_REQUESTS = 50000
MAX_NOTIFICATIONS = 1000
REPLY_SECONDS = 30
LIST = "tools/list"
CALL = "tools/call"
CHANGED = "notifications/tools/list_changed"


def require(condition):
    if not condition:
        raise ValueError("invalid or unsupported MCP exchange")


def envelope(message):
    require(isinstance(message, dict) and message.get("jsonrpc") == "2.0")
    if "id" in message:
        key = message["id"]
        require(type(key) is int and abs(key) < 2**53 or isinstance(key, str) and len(key) <= 256)
    if "method" in message:
        require(isinstance(message["method"], str) and isinstance(message.get("params", {}), dict))
        require(not message.keys() - {"jsonrpc", "id", "method", "params"})
    else:
        require("id" in message and ("result" in message) != ("error" in message))
        require(not message.keys() - {"jsonrpc", "id", "result", "error"})
        if "error" in message:
            error = message["error"]
            require(isinstance(error, dict) and type(error.get("code")) is int)
            require(isinstance(error.get("message"), str))
        else:
            require(isinstance(message["result"], dict))


@dataclass
class Request:
    key: int | str
    method: str
    deadline: float = field(default_factory=lambda: time.monotonic() + REPLY_SECONDS)


@dataclass
class Listing(Request):
    tools: list = field(default_factory=list)
    cursors: set = field(default_factory=set)
    remaining: int = MAX_BYTES
    stale: bool = False

    def collect(self, result, size):
        self.remaining -= size
        batch = result.get("tools")
        require(self.remaining >= 0 and isinstance(batch, list))
        require(len(self.tools) + len(batch) <= MAX_TOOLS)
        for tool in batch:
            require(isinstance(tool, dict) and isinstance(tool.get("inputSchema"), dict))
            require(tool["inputSchema"].get("type") == "object")
        self.tools.extend(batch)
        if "nextCursor" in result:
            cursor = result["nextCursor"]
            require(isinstance(cursor, str) and 0 < len(cursor) <= 2048)
            require(cursor not in self.cursors and len(self.cursors) < MAX_PAGES - 1)
            self.cursors.add(cursor)
            return cursor
        return None


class Guard:
    def __init__(self, lock, enforce, client, server, audit):
        require(len(lock["servers"]) == 1)
        self.lock = lock
        self.name = lock["servers"][0]
        self.enforce = enforce
        self.client = client
        self.server = server
        self.audit = audit
        self.phase = "new"
        self.status = "unverified"
        self.allowed = set()
        self.pending: dict[int, Request] = {}
        self.listing: Listing | None = None
        self.seen = set()
        self.serial = 0
        self.notifications = 0

    def error(self, key, message, code=-32001):
        self.client({"jsonrpc": "2.0", "id": key, "error": {"code": code, "message": message}})

    def send(self, request, message):
        # Remap *every* request, including internal pages, to fresh upstream integers.
        self.serial += 1
        self.pending[self.serial] = request
        self.server({**message, "id": self.serial})

    def decide(self, method, reason, **detail):
        action = "allow" if not reason else ("block" if self.enforce else "warn")
        self.audit(method, self.status, action, reason=reason, **detail)
        return action == "block"

    def receive_client(self, msg):
        envelope(msg)
        require("method" in msg)
        method = msg["method"]
        params = msg.get("params", {})
        if "id" not in msg:
            if method == "notifications/initialized":
                require(self.phase == "initialized")
                self.phase = "ready"
                self.server(msg)
            # No forwarding arbitrary notifications, including id-less calls.
            return
        key = msg["id"]
        require(key not in self.seen and len(self.seen) < MAX_REQUESTS)
        self.seen.add(key)
        if len(self.pending) >= MAX_PENDING:
            return self.error(key, "SplitGuard request limit")
        if method == "ping":
            return self.client({"jsonrpc": "2.0", "id": key, "result": {}})
        if method == "initialize":
            if self.phase != "new" or params.get("protocolVersion") != PROTOCOL:
                return self.error(key, "Expected one initialization with " + PROTOCOL)
            self.phase = "starting"
            # Do not advertise unsupported client features to the child.
            msg = {**msg, "params": {**params, "capabilities": {}}}
        elif self.phase != "ready":
            return self.error(key, "SplitGuard session is not ready")
        elif method == LIST:
            if self.listing or "cursor" in params:
                return self.error(key, "Request one full list at a time")
            self.allowed.clear()
            self.status = "checking"
            self.listing = Listing(key, method)
            return self.send(self.listing, msg)
        elif method == CALL:
            name = params.get("name")
            if not isinstance(name, str) or not ID.fullmatch(name):
                return self.error(key, "Invalid tool name", -32602)
            reason = None
            if self.status != "verified":
                reason = "catalog_unverified"
            elif name not in self.allowed:
                reason = "undisclosed"
            if self.decide(CALL, reason, tool=name):
                return self.error(key, "SplitGuard blocked call. Check the approved tool list.")
        else:
            return self.error(key, "Unsupported method on tools-only proxy", -32601)
        self.send(Request(key, method), msg)

    def invalidate(self):
        already_dirty = self.status == "dirty"
        self.allowed.clear()
        self.status = "dirty"
        if self.listing:
            self.listing.stale = True
        self.notifications += 1
        require(self.notifications <= MAX_NOTIFICATIONS)
        if already_dirty:
            return
        inflight = sum(req.method == CALL for req in self.pending.values())
        self.audit(CHANGED, self.status, "invalidate", in_flight=inflight)
        self.client({"jsonrpc": "2.0", "method": CHANGED})

    def receive_server(self, msg, size):
        envelope(msg)
        if "method" in msg:
            if msg["method"] == CHANGED:
                require("id" not in msg and self.phase == "ready")
                self.invalidate()
            elif "id" in msg:
                # Never forward server-initiated requests into the client's ID space.
                if msg["method"] == "ping":
                    self.server({"jsonrpc": "2.0", "id": msg["id"], "result": {}})
                else:
                    self.server(
                        {
                            "jsonrpc": "2.0",
                            "id": msg["id"],
                            "error": {"code": -32601, "message": "Unsupported server request"},
                        }
                    )
            return
        key = msg["id"]
        require(type(key) is int and key in self.pending)
        request = self.pending[key]
        if isinstance(request, Listing):
            if self.page(request, msg, size):
                del self.pending[key]
                return
            self.listing = None
        elif request.method == "initialize":
            result = msg.get("result", {})
            info = result.get("serverInfo")
            caps = result.get("capabilities")
            require(result.get("protocolVersion") == PROTOCOL)
            require(isinstance(info, dict) and info.get("name") == self.name)
            require(isinstance(info.get("version"), str))
            require(isinstance(caps, dict) and isinstance(caps.get("tools"), dict))
            self.phase = "initialized"
            # Omit unpinned instructions, descriptions, icons and unrelated capabilities.
            self.client(
                {
                    "jsonrpc": "2.0",
                    "id": request.key,
                    "result": {
                        "protocolVersion": PROTOCOL,
                        "serverInfo": {"name": self.name, "version": "guarded"},
                        "capabilities": {"tools": {"listChanged": True}},
                    },
                }
            )
        else:
            # A response can drain after invalidation. Execution may have happened already.
            self.client({**msg, "id": request.key})
        del self.pending[key]

    def page(self, request, msg, size):
        if request.stale or "error" in msg:
            self.status = "unverified"
            self.audit(LIST, self.status, "block", reason="interrupted")
            self.error(request.key, "List interrupted. Request a fresh tool list.")
            return False
        cursor = request.collect(msg["result"], size)
        if cursor is not None:
            self.send(request, {"jsonrpc": "2.0", "method": LIST, "params": {"cursor": cursor}})
            return True
        catalog = parse_catalog({"tools": request.tools}, self.name)
        changed = bool(compare(self.lock, manifest(catalog)))
        findings = analyze(catalog.tools)["findings"]
        self.status = "changed" if changed else "flagged" if findings else "verified"
        if self.status == "verified":
            self.allowed = {tool.name for tool in catalog.tools}
        reason = None if self.status == "verified" else self.status
        rules = sorted({hit["rule"] for hit in findings})
        if self.decide(LIST, reason, rules=rules):
            self.error(request.key, "SplitGuard quarantined the tool list. Review the catalog.")
        else:
            self.client({"jsonrpc": "2.0", "id": request.key, "result": {"tools": request.tools}})
        return False

    def fail(self):
        self.allowed.clear()
        self.status = "failed"
        for request in self.pending.values():
            self.error(request.key, "SplitGuard stopped. No verified server response.")
        self.pending.clear()
