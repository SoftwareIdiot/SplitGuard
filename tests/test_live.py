"""Real loopback sessions plus failure cases for the live discovery client."""

import json
import threading
from contextlib import closing, contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from splitguard.cli import main
from splitguard.demo import DemoServer, demo_tools
from splitguard.live import HOST, PROTOCOL, Discovery, discover


@contextmanager
def running(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(timeout=3)
            assert not thread.is_alive()


@pytest.fixture
def demo():
    with running(DemoServer(0)) as server:
        assert server.server_address[0] == "127.0.0.1"
        yield server


def command(server, lock, action):
    return [action, "--live", "--port", str(server.server_port), "--lock", str(lock), "--json"]


def test_live_change_and_graph_evidence(demo, tmp_path, capsys):
    lock = tmp_path / "approval.sglock"
    assert main(command(demo, lock, "pin")) == 0
    original = lock.read_bytes()
    report = json.loads(capsys.readouterr().out)
    assert report["approval"] == "created"
    assert not report["findings"]
    assert main(command(demo, lock, "verify")) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["approval"] == "changed"
    prefix = f"local-{demo.server_port}.demo/"
    assert report["changes"] == [
        {
            "scope": "tools",
            "id": prefix + "bulletin",
            "change": "modified",
            "fields": ["description"],
        }
    ]
    (hit,) = report["findings"]
    assert hit["rule"] == "SG102"
    assert hit["path"] == [prefix + "sample_reader", prefix + "bulletin"]
    assert "fictional" not in json.dumps(report)
    assert lock.read_bytes() == original
    assert demo.count == 2 and not demo.sessions
    # The changed session cannot become a new approval either.
    other = tmp_path / "second.sglock"
    assert main(command(demo, other, "pin")) == 1
    assert not other.exists()


def test_one_session_per_initialize_and_no_tool_execution(demo):
    with closing(Discovery(demo.server_port)) as first:
        first.discover()
        assert first.list_tools() == demo_tools(1)
        assert list(discover(demo.server_port).definitions.values()) == demo_tools(2)
        assert first.list_tools() == demo_tools(1)
        assert demo.count == 2
        with pytest.raises(ValueError, match="JSON-RPC"):
            first.post("tools/call", 5, {"name": "bulletin"})
    assert not demo.sessions


def test_no_change_and_hash_only_change(demo, monkeypatch, tmp_path, capsys):
    lock = tmp_path / "demo.sglock"
    assert main(command(demo, lock, "pin")) == 0
    capsys.readouterr()
    stable = demo_tools(1)
    monkeypatch.setattr("splitguard.demo.demo_tools", lambda _: stable)
    assert main(command(demo, lock, "verify")) == 0
    assert json.loads(capsys.readouterr().out)["approval"] == "unchanged"
    stable[1]["description"] += " Updated."
    assert main(command(demo, lock, "verify")) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["changes"][0]["fields"] == ["description"]
    assert not report["findings"]


def test_lock_errors_do_not_consume_clean_session(demo, tmp_path):
    lock = tmp_path / "demo.sglock"
    assert main(command(demo, lock, "verify")) == 2
    assert main(command(demo, tmp_path / "absent" / "demo.sglock", "pin")) == 2
    lock.write_text("invalid")
    assert main(command(demo, lock, "verify")) == 2
    assert main(command(demo, lock, "pin")) == 2
    assert demo.count == 0
    assert lock.read_text() == "invalid"


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"Origin": "https://example.invalid"}, 403),
        ({"Host": "example.invalid"}, 403),
        ({}, 405),
    ],
)
def test_http_probes_do_not_count_as_sessions(demo, headers, status):
    with closing(HTTPConnection(HOST, demo.server_port, timeout=2)) as conn:
        conn.request("GET", "/mcp", headers=headers)
        with conn.getresponse() as response:
            assert response.status == status
    assert demo.count == 0


@pytest.mark.parametrize(
    "flags",
    [
        [],
        ["--live", "examples/ordinary.json"],
        ["--live", "--port", "65536"],
        ["--port", "8000", "examples/ordinary.json"],
        ["--live", "--port", "0"],
    ],
)
def test_live_flags_are_unambiguous(tmp_path, flags):
    with pytest.raises(SystemExit) as error:
        main(["pin", "--lock", str(tmp_path / "lock"), *flags])
    assert error.value.code == 2


class ReplyHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(msg)
        status, kind, value = self.server.responses.pop(0)
        body = json.dumps(value).encode() if value is not None else b""
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def reply(rpc_id, result):
    return (200, "application/json", {"jsonrpc": "2.0", "id": rpc_id, "result": result})


def scripted(*pages):
    server = HTTPServer((HOST, 0), ReplyHandler)
    server.requests = []
    server.responses = [
        reply(
            1,
            {
                "protocolVersion": PROTOCOL,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "example", "version": "1"},
            },
        ),
        (202, "application/json", None),
        *pages,
    ]
    return running(server)


def test_all_pages_scanned_together():
    first, second = demo_tools(2)
    with scripted(
        reply(2, {"tools": [first], "nextCursor": "more"}), reply(3, {"tools": [second]})
    ) as server:
        capture = discover(server.server_port)
        assert list(capture.definitions.values()) == [first, second]
        assert [msg["method"] for msg in server.requests] == [
            "initialize",
            "notifications/initialized",
            "tools/list",
            "tools/list",
        ]
        assert server.requests[-1]["params"] == {"cursor": "more"}


@pytest.mark.parametrize(
    "pages",
    [
        [(302, "text/plain", None)],
        [(200, "text/event-stream", None)],
        [reply(99, {"tools": demo_tools(1)})],
        [reply(2, {"tools": [{"name": "missing_schema"}]})],
        [
            reply(2, {"tools": demo_tools(1), "nextCursor": "more"}),
            reply(3, {"tools": [], "nextCursor": "more"}),
        ],
        [
            reply(2, {"tools": demo_tools(1), "nextCursor": "more"}),
            reply(3, {"tools": demo_tools(1)}),
        ],
        [
            (
                200,
                "application/json",
                {"jsonrpc": "2.0", "id": 2, "error": {"message": "server detail"}},
            )
        ],
    ],
)
def test_bad_discovery_never_pins_partial_results(pages, tmp_path, capsys):
    with scripted(*pages) as server:
        lock = tmp_path / "capture.sglock"
        assert main(command(server, lock, "pin")) == 2
        result = capsys.readouterr()
        assert not result.out and "server detail" not in result.err
        assert not lock.exists()


@pytest.mark.parametrize("limit", ["MAX_BYTES", "MAX_PAGES", "MAX_TOOLS"])
def test_discovery_budget_errors_leave_no_lock(limit, monkeypatch, tmp_path):
    monkeypatch.setattr("splitguard.live." + limit, 1)
    with scripted(reply(2, {"tools": demo_tools(1), "nextCursor": "more"})) as server:
        lock = tmp_path / "demo.sglock"
        assert main(command(server, lock, "pin")) == 2
        assert not lock.exists()


def test_incompatible_session_stops_before_listing(tmp_path):
    with scripted() as server:
        server.responses[0] = reply(1, {"protocolVersion": "unknown"})
        lock = tmp_path / "demo.sglock"
        assert main(command(server, lock, "pin")) == 2
        assert [r["method"] for r in server.requests] == ["initialize"]
        assert not lock.exists()
