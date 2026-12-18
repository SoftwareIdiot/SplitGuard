"""Bounded newline-framed stdio transport for a single local MCP child."""

import json
import os
import queue
import subprocess
import sys
import threading
import time
from contextlib import ExitStack, suppress
from datetime import UTC, datetime

from .guard import Guard
from .pins import _canonical, read_lock
from .snapshot import MAX_BYTES, read_json


def frame(message):
    data = _canonical(message).encode("ascii")
    if len(data) > MAX_BYTES:
        raise ValueError("oversized message")
    return data + b"\n"


def reader(stream, side, events):
    try:
        while True:
            line = stream.readline(MAX_BYTES + 2)
            if not line:
                events.put((side, None))
                return
            if not line.endswith(b"\n") or len(line) > MAX_BYTES + 1:
                break
            events.put((side, line))
    except (OSError, ValueError):
        pass
    finally:
        with suppress(OSError):
            stream.close()
    events.put(("failed", None))


def writer(stream, outgoing, events):
    try:
        while (line := outgoing.get()) is not None:
            stream.write(line)
            stream.flush()
    except (ValueError, OSError):
        events.put(("failed", None))
    finally:
        with suppress(OSError):
            stream.close()


def emit(message):
    sys.stdout.buffer.write(frame(message))
    sys.stdout.buffer.flush()


def serve(guard, child, outgoing):
    events = queue.Queue(maxsize=8)
    # Private stdin wrapper avoids leaving the interpreter's shared buffer locked at exit.
    source = open(os.dup(sys.stdin.fileno()), "rb")
    for stream, side in ((source, "client"), (child.stdout, "server")):
        threading.Thread(target=reader, args=(stream, side, events), daemon=True).start()
    threading.Thread(target=writer, args=(child.stdin, outgoing, events), daemon=True).start()
    closed = False
    while not closed or guard.pending:
        deadline = min((req.deadline for req in guard.pending.values()), default=None)
        timeout = None if deadline is None else deadline - time.monotonic()
        if timeout is not None and timeout <= 0:
            raise TimeoutError
        side, line = events.get(timeout=timeout)
        if side == "client" and line is None:
            closed = True
            continue
        if line is None:
            raise ValueError("stdio exchange interrupted")
        message = read_json(line)
        if side == "client":
            guard.receive_client(message)
        else:
            guard.receive_server(message, len(line))


def stop(child, outgoing):
    with suppress(queue.Full):
        outgoing.put_nowait(None)
    if child.poll() is None:
        # Give the child a chance to observe stdin EOF and clean up.
        try:
            child.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            child.terminate()
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=2)


def run_proxy(args):
    mode = "enforce" if args.enforce else "audit"
    guard = None
    with ExitStack() as stack:
        log = None

        def audit(method, status, decision, **detail):
            record = {
                "time": datetime.now(UTC).isoformat(),
                "mode": mode,
                "method": method,
                "status": status,
                "decision": decision,
                **detail,
            }
            if log:
                print(json.dumps(record, separators=(",", ":")), file=log, flush=True)
            if decision != "allow":
                print(
                    f"SplitGuard {mode} | {method} | {status} | {decision}",
                    file=sys.stderr,
                    flush=True,
                )

        try:
            lock = read_lock(args.lock)
            if len(lock["servers"]) != 1:
                print("Proxy requires a lock for exactly one server.", file=sys.stderr)
                return 2
            if os.name == "nt" and args.server[1].lower().endswith((".bat", ".cmd")):
                print("Use a directly executable server or interpreter.", file=sys.stderr)
                return 2
            if args.audit_log:
                fd = os.open(args.audit_log, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                log = stack.enter_context(os.fdopen(fd, "w", encoding="utf-8"))
            outgoing = queue.Queue(maxsize=8)
            guard = Guard(
                lock, args.enforce, emit, lambda msg: outgoing.put_nowait(frame(msg)), audit
            )
            print(f"SplitGuard proxy | {mode} mode", file=sys.stderr, flush=True)
            # No shell, no network transport, and no untrusted child stderr in the audit stream.
            child = subprocess.Popen(
                args.server[1:],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                shell=False,
            )
            stack.callback(stop, child, outgoing)
            serve(guard, child, outgoing)
            return 0
        except (OSError, ValueError, RecursionError, queue.Empty, queue.Full):
            if guard:
                with suppress(OSError):
                    guard.fail()
            with suppress(OSError):
                audit("proxy", "failed", "block", reason="invalid_or_incomplete_exchange")
            print(
                "Proxy stopped. Check the single-server lock, fresh log path, command and MCP messages.",
                file=sys.stderr,
            )
            return 2
        except KeyboardInterrupt:
            return 130
