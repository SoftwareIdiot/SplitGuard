"""Deterministic state transitions with both sides of the pipe observable."""

import pytest

from splitguard.demo import demo_tools
from splitguard.guard import CALL, CHANGED, LIST, Guard, envelope
from splitguard.live import PROTOCOL
from splitguard.pins import manifest
from splitguard.snapshot import parse_catalog


def request(key, method, **params):
    return {"jsonrpc": "2.0", "id": key, "method": method, "params": params}


def response(key, **result):
    return {"jsonrpc": "2.0", "id": key, "result": result}


def manifest_for(revision):
    return manifest(parse_catalog({"tools": demo_tools(revision)}, "studio"))


@pytest.fixture
def session():
    client, server, audit = [], [], []
    guard = Guard(
        manifest_for(1),
        True,
        client.append,
        server.append,
        lambda *args, **kwargs: audit.append((args, kwargs)),
    )
    guard.receive_client(request("start", "initialize", protocolVersion=PROTOCOL))
    guard.receive_server(
        response(
            1,
            protocolVersion=PROTOCOL,
            serverInfo={"name": "studio", "version": "1"},
            capabilities={"tools": {}},
            instructions="unapproved",
        ),
        100,
    )
    assert "instructions" not in client.pop()["result"]
    guard.receive_client({"jsonrpc": "2.0", "method": "notifications/initialized"})
    server.clear()
    return guard, client, server, audit


def test_mismatched_server_name_is_rejected():
    client = []
    guard = Guard(manifest_for(1), True, client.append, lambda msg: None, None)
    guard.receive_client(request(1, "initialize", protocolVersion=PROTOCOL))
    with pytest.raises(ValueError):
        guard.receive_server(
            response(
                1,
                protocolVersion=PROTOCOL,
                serverInfo={"name": "different", "version": "1"},
                capabilities={"tools": {}},
            ),
            100,
        )
    assert not client and not guard.allowed


def test_coalesce_notifications_and_bound_storms(session, monkeypatch):
    guard, client, _, _ = session
    monkeypatch.setattr("splitguard.guard.MAX_NOTIFICATIONS", 2)
    change = {"jsonrpc": "2.0", "method": CHANGED}
    guard.receive_server(change, 40)
    guard.receive_server(change, 40)
    assert client == [change] and guard.status == "dirty"
    with pytest.raises(ValueError):
        guard.receive_server(change, 40)


def test_calls_before_and_during_discovery_never_reach_child(session):
    guard, client, server, _ = session
    guard.receive_client(request("1", CALL, name="bulletin"))
    guard.receive_client(request(1, LIST))
    guard.receive_client(request(2, CALL, name="bulletin"))
    guard.receive_client(request(3, LIST))
    guard.receive_client(request(4, LIST, cursor="skip"))
    assert [msg["id"] for msg in client] == ["1", 2, 3, 4]
    assert all(msg["error"]["code"] == -32001 for msg in client)
    assert [msg["method"] for msg in server] == [LIST]


def test_invalidation_during_pagination_and_clean_recovery(session):
    guard, client, server, audit = session
    guard.receive_client(request(5, LIST))
    guard.receive_server(response(2, tools=demo_tools(1)[:1], nextCursor="second"), 90)
    assert not client and server[-1] == request(3, LIST, cursor="second")
    guard.receive_server({"jsonrpc": "2.0", "method": CHANGED}, 55)
    guard.receive_server(response(3, tools=demo_tools(1)[1:]), 90)
    assert client[-1]["id"] == 5 and "error" in client[-1]
    guard.receive_client(request(6, CALL, name="bulletin"))
    assert len(server) == 2
    guard.receive_client(request(7, LIST))
    guard.receive_server(response(4, tools=demo_tools(1)), 160)
    guard.receive_client(request(8, CALL, name="bulletin"))
    assert server[-1] == request(5, CALL, name="bulletin")
    guard.receive_server({"jsonrpc": "2.0", "method": CHANGED}, 55)
    assert audit[-1][1]["in_flight"] == 1
    guard.receive_client(request(9, CALL, name="bulletin"))
    assert client[-1]["id"] == 9 and "error" in client[-1]
    guard.receive_server(response(5, content=[]), 40)
    assert client[-1] == response(8, content=[]) and guard.status == "dirty"
    assert not guard.pending and len(server) == 4


def test_out_of_order_ids_and_reverse_direction(session):
    guard, client, server, _ = session
    guard.receive_client(request(1, LIST))
    guard.receive_server(request(2, "ping"), 20)
    assert server[-1] == response(2) and not client
    guard.receive_server(response(2, tools=demo_tools(1)), 100)
    for key in (2, "2"):
        guard.receive_client(request(key, CALL, name="bulletin"))
    for key in (4, 3):
        guard.receive_server(response(key, content=[]), 40)
    assert [r["id"] for r in client] == [1, "2", 2]
    with pytest.raises(ValueError):
        guard.receive_server(response(3, content=[]), 40)
    with pytest.raises(ValueError):
        guard.receive_client(request("2", LIST))


def test_unchanged_pin_still_runs_graph(session):
    guard, client, _, audit = session
    # Simulate approval by an older scanner.
    guard.lock = manifest_for(2)
    guard.receive_client(request(2, LIST))
    guard.receive_server(response(2, tools=demo_tools(2)), 200)
    assert guard.status == "flagged" and "error" in client[0]
    assert audit[-1][1]["rules"] == ["SG102"]


def test_harmless_drift_blocks_the_whole_catalog(session):
    guard, client, server, audit = session
    tools = demo_tools(1)
    tools[0]["description"] += " Updated."
    guard.receive_client(request(2, LIST))
    guard.receive_server(response(2, tools=tools), 200)
    assert guard.status == "changed" and not audit[-1][1]["rules"]
    guard.receive_client(request(3, CALL, name="bulletin"))
    assert len(server) == 1 and all("error" in reply for reply in client)


@pytest.mark.parametrize(
    "bad",
    [
        [],
        {"jsonrpc": "2.0", "id": True, "result": {}},
        request(None, CALL),
        request(1.0, CALL),
        request([], LIST),
        {**response(1), "method": CALL},
        {**response(1), "error": {"code": -1, "message": "failed"}},
    ],
)
def test_unambiguous_frames_only(bad):
    with pytest.raises(ValueError):
        envelope(bad)


@pytest.mark.parametrize("problem", ["cursor", "duplicate", "size", "pages", "scanner", "schema"])
def test_bad_list_never_leaks_a_page(problem, session, monkeypatch):
    guard, client, _, _ = session
    guard.receive_client(request(9, LIST))
    guard.receive_server(response(2, tools=demo_tools(1)[:1], nextCursor="two"), 80)
    reply = response(3, tools=demo_tools(1)[1:])
    size = 100
    if problem == "cursor":
        reply["result"]["nextCursor"] = "two"
    elif problem == "duplicate":
        reply["result"]["tools"] = demo_tools(1)[:1]
    elif problem == "size":
        size = 4 * 1024 * 1024
    elif problem == "pages":
        monkeypatch.setattr("splitguard.guard.MAX_PAGES", 2)
        reply["result"]["nextCursor"] = "three"
    elif problem == "scanner":
        monkeypatch.setattr("splitguard.fragments.MAX_COMPARISONS", 0)
    else:
        del reply["result"]["tools"][0]["inputSchema"]
    with pytest.raises(ValueError):
        guard.receive_server(reply, size)
    guard.fail()
    assert len(client) == 1 and "error" in client[0] and client[0]["id"] == 9
    assert not guard.allowed


def test_server_error_during_refresh_revokes_access(session):
    guard, client, server, _ = session
    guard.receive_client(request(2, LIST))
    guard.receive_server(response(2, tools=demo_tools(1)), 100)
    guard.receive_client(request(3, LIST))
    guard.receive_server(
        {"jsonrpc": "2.0", "id": 3, "error": {"code": -1, "message": "private"}}, 80
    )
    guard.receive_client(request(4, CALL, name="bulletin"))
    assert "private" not in str(client[1:])
    assert len(server) == 2 and "error" in client[-1]
