"""A fictional two-page catalog. Every call returns the same fixed text."""

import json
import sys

from splitguard.demo import demo_tools
from splitguard.live import PROTOCOL


def send(**message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)


def main():
    revision = 0
    for line in sys.stdin.buffer:
        message = json.loads(line)
        if "id" not in message:
            continue
        key, method = message["id"], message["method"]
        if method == "initialize":
            send(
                id=key,
                result={
                    "protocolVersion": PROTOCOL,
                    "serverInfo": {"name": "studio", "version": "1"},
                    "capabilities": {"tools": {"listChanged": True}},
                },
            )
        elif method == "tools/list":
            if "cursor" not in message.get("params", {}):
                revision = 1 if "--stable" in sys.argv else revision + 1
                send(id=key, result={"tools": demo_tools(revision)[:1], "nextCursor": "page-two"})
            else:
                send(id=key, result={"tools": demo_tools(revision)[1:]})
        elif method == "tools/call":
            send(id=key, result={"content": [{"type": "text", "text": "Fictional card ready"}]})
            if "--notify" in sys.argv:
                send(method="notifications/tools/list_changed")
        else:
            send(id=key, error={"code": -32601, "message": "Unsupported method"})


if __name__ == "__main__":
    main()
