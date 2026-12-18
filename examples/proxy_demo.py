"""Walk through the real proxy using only the reviewed fictional studio catalog."""

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from splitguard.live import PROTOCOL

HERE = Path(__file__).resolve().parent
CLI = [sys.executable, "-m", "splitguard.cli"]


def exchange(process, method, key=None, params=None):
    message = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if key is not None:
        message["id"] = key
    process.stdin.write(json.dumps(message).encode() + b"\n")
    process.stdin.flush()
    if key is None:
        return
    reply = json.loads(process.stdout.readline())
    if reply.get("id") != key:
        raise RuntimeError("Unexpected reply")
    return reply


def main():
    with TemporaryDirectory() as temp:
        lock = Path(temp) / "studio.sglock"
        subprocess.run([*CLI, "pin", "--lock", lock, HERE / "studio.json"], check=True)
        command = [
            *CLI,
            "proxy",
            "--enforce",
            "--lock",
            lock,
            "--",
            sys.executable,
            HERE / "stdio_server.py",
        ]
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proxy:
            result = exchange(
                proxy,
                "initialize",
                1,
                {
                    "protocolVersion": PROTOCOL,
                    "capabilities": {},
                    "clientInfo": {"name": "demo", "version": "1"},
                },
            )
            if "result" not in result:
                raise RuntimeError("Initialization failed")
            exchange(proxy, "notifications/initialized")
            for key, method, name, expected in [
                (2, "tools/list", None, "allow"),
                (3, "tools/call", "bulletin", "allow"),
                (4, "tools/call", "unknown", "block"),
                (5, "tools/list", None, "block"),
                (6, "tools/call", "bulletin", "block"),
            ]:
                reply = exchange(proxy, method, key, {"name": name} if name else {})
                if "result" in reply:
                    decision = "allow"
                    detail = "approved list" if not name else reply["result"]["content"][0]["text"]
                else:
                    decision, detail = "block", reply["error"]["message"]
                print(f"{decision.upper():5}  {method:10}  {name or '-':10}  {detail}", flush=True)
                if decision != expected:
                    raise RuntimeError("Unexpected proxy decision")
            proxy.stdin.close()
            if proxy.wait(timeout=5):
                raise RuntimeError("Proxy stopped unexpectedly")


if __name__ == "__main__":
    main()
