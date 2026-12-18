"""Exercise the complete stdin → proxy → mock → proxy → stdout pipeline."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from splitguard.cli import main
from splitguard.guard import CHANGED
from splitguard.live import PROTOCOL
from splitguard.pins import manifest, write_lock
from splitguard.snapshot import MAX_BYTES, read_catalog

ROOT = Path(__file__).resolve().parents[1]
CLI = [sys.executable, "-m", "splitguard.cli", "proxy"]
MOCK = [sys.executable, str(ROOT / "examples" / "stdio_server.py")]


@pytest.fixture
def lock(tmp_path):
    path = tmp_path / "studio.sglock"
    write_lock(path, manifest(read_catalog([ROOT / "examples" / "studio.json"])))
    return path


def launch(lock, *flags, child=MOCK):
    return [*CLI, "--lock", str(lock), *flags, "--", *child]


def exchange(process, method, key=None, **params):
    message = {"jsonrpc": "2.0", "method": method, "params": params}
    if key is not None:
        message["id"] = key
    process.stdin.write(json.dumps(message).encode() + b"\n")
    process.stdin.flush()
    if key is not None:
        reply = json.loads(process.stdout.readline())
        assert reply["id"] == key
        return reply


def initialize(process):
    reply = exchange(
        process,
        "initialize",
        1,
        protocolVersion=PROTOCOL,
        capabilities={},
        clientInfo={"name": "test", "version": "1"},
    )
    assert reply["result"]["serverInfo"]["name"] == "studio"
    exchange(process, "notifications/initialized")


def finish(process):
    process.stdin.close()
    assert process.wait(timeout=5) == 0
    assert not process.stdout.read()
    return process.stderr.read().decode()


@pytest.mark.parametrize("enforce", [True, False])
def test_two_page_drift_and_private_audit(lock, enforce):
    before = lock.read_bytes()
    log = lock.with_suffix(".jsonl")
    flags = ["--audit-log", str(log)]
    if enforce:
        flags.append("--enforce")
    with subprocess.Popen(
        launch(lock, *flags), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as p:
        initialize(p)
        listed = exchange(p, "tools/list", "1")
        assert len(listed["result"]["tools"]) == 2 and "nextCursor" not in listed["result"]
        clean = exchange(p, "tools/call", 2, name="bulletin", arguments={"test": "private-marker"})
        assert clean["result"]["content"][0]["text"] == "Fictional card ready"
        unknown = exchange(p, "tools/call", 3, name="missing")
        changed = exchange(p, "tools/list", 4)
        after = exchange(p, "tools/call", 5, name="bulletin")
        for reply in (unknown, changed, after):
            if enforce:
                assert reply["error"]["code"] == -32001 and "result" not in reply
            else:
                assert "result" in reply
        diagnostics = finish(p)
    assert before == lock.read_bytes()
    events = [json.loads(line) for line in log.read_text().splitlines()]
    action = "block" if enforce else "warn"
    assert [e["decision"] for e in events] == ["allow", "allow", action, action, action]
    assert events[2]["reason"] == "undisclosed"
    assert events[3]["rules"] == ["SG102"] and events[3]["status"] == "changed"
    assert action in diagnostics
    for marker in ("private-marker", "Fictional card ready", "private notes", "page-two"):
        assert marker not in log.read_text() + diagnostics


def test_benign_notification_blocks_then_recovers(lock):
    child = [*MOCK, "--notify", "--stable"]
    with subprocess.Popen(
        launch(lock, "--enforce", child=child),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as p:
        initialize(p)
        for key, method in enumerate(("prompts/list", "resources/read"), 2):
            assert exchange(p, method, key)["error"]["code"] == -32601
        assert "error" in exchange(p, "tools/call", 4, name="bulletin")
        for key in (5, 8):
            assert "result" in exchange(p, "tools/list", key)
            assert "result" in exchange(p, "tools/call", key + 1, name="bulletin")
            assert json.loads(p.stdout.readline()) == {"jsonrpc": "2.0", "method": CHANGED}
            assert "error" in exchange(p, "tools/call", key + 2, name="bulletin")
        finish(p)


@pytest.mark.parametrize(
    "line",
    [b"[]\n", b'{"id":1,"id":2}\n', b"\xff\n", b"{}", b"x" * (MAX_BYTES + 2) + b"\n"],
    ids=["batch", "duplicate", "encoding", "partial", "oversized"],
)
def test_invalid_input_terminates_without_forwarding(lock, line):
    result = subprocess.run(launch(lock, "--enforce"), input=line, capture_output=True, timeout=10)
    assert result.returncode == 2 and not result.stdout
    assert b"Traceback" not in result.stderr


def test_server_crash_fails_pending_request_without_leaking_diagnostics(lock):
    child = [sys.executable, "-c", "import sys;input();print('private-error', file=sys.stderr)"]
    msg = {
        "jsonrpc": "2.0",
        "id": "pending",
        "method": "initialize",
        "params": {"protocolVersion": PROTOCOL},
    }
    result = subprocess.run(
        launch(lock, "--enforce", child=child),
        input=json.dumps(msg).encode() + b"\n",
        capture_output=True,
        timeout=10,
    )
    assert result.returncode == 2 and b"private-error" not in result.stderr
    reply = json.loads(result.stdout)
    assert reply["id"] == "pending" and "error" in reply


def test_cli_requires_explicit_child_and_fresh_audit_file(lock, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("must validate lock and log before launch")

    monkeypatch.setattr(subprocess, "Popen", unexpected)
    with pytest.raises(SystemExit):
        main(["proxy", "--lock", str(lock), "python"])
    before = lock.read_bytes()
    assert main(launch(lock, "--audit-log", str(lock))[3:]) == 2
    assert lock.read_bytes() == before
    assert main(launch(lock.with_suffix(".missing"))[3:]) == 2
    multiple = lock.with_name("multiple.sglock")
    write_lock(multiple, manifest(read_catalog([ROOT / "examples" / "ordinary.json"])))
    assert main(launch(multiple)[3:]) == 2
