# A local stdio guard for one tool server

[Back to SplitGuard](../README.md) · [Snapshot and HTTP commands](usage.md)

A scanner can tell you that a server changed. What if a client still has a tool name cached? With enforcement enabled, SplitGuard checks the name again before it forwards the call.

```text
MCP client  ⇄  SplitGuard proxy  ⇄  one local stdio server
                       ↓
              approved .sglock
```

## Run the example

From the repo root, run `uv sync --locked` and then `uv run --offline python examples/proxy_demo.py`. The script creates a temporary lock from [studio.json](../examples/studio.json), starts the proxy in enforcement mode and acts as the MCP client. The [mock](../examples/stdio_server.py) can only return a fixed sentence for a call. Its second list changes the description on page two.

To connect your own client to this mock, first review the two definitions in `examples/studio.json` and create a fresh lock.

```bash
uv run --offline splitguard pin --lock studio.sglock examples/studio.json
```

Configure the client to start this command from the repo root. It waits for JSON-RPC input on stdin. Running it by itself in a terminal won't start an interactive demo.

```bash
uv run --offline splitguard proxy --lock studio.sglock --enforce --audit-log studio.jsonl -- python examples/stdio_server.py
```

Use a fresh filename for each audit log or omit `--audit-log`. To try a benign notification, add `--notify --stable` after `stdio_server.py`. The mock signals a change after every call but returns the original list each time.

## Using your own server

1. Choose an executable you already trust. The proxy starts that program with your account's permissions, working directory and inherited environment. It doesn't prevent file access or network access. Keep credentials out of command arguments. Use an isolated account or environment if appropriate.
2. Review a complete saved `tools/list` result from that server. Merge all pages and set the capture's top-level `id` to its exact `serverInfo.name`, as in the example. Pin that single-server capture. A multi-server bundle or an HTTP lock tied to a port won't work here. Keep the approval somewhere the child cannot write.
3. Configure the MCP client's executable as `splitguard` from the installed environment. Pass `proxy`, `--lock`, the absolute lock path, `--enforce`, `--`, the absolute server executable and its arguments as separate arguments. Use a direct interpreter for scripts. The proxy doesn't need an API key, a model or a listening port.
4. Make sure the client requests a complete list on startup and again when notified. It must use the proxy for every call. Review changes independently and restart with a new lock only after approval. The proxy never writes the lock.

## What the proxy decides

| Event | Default audit mode | With `--enforce` |
|---|---|---|
| Complete list matches the lock and passes the graph scan | Forward the list | Forward the list and enable its names |
| Complete list differs or raises a finding | Warn and forward | Withhold the entire list and disable all names |
| Client requests a name outside the approved list | Warn and forward | Return a JSON-RPC error locally |
| Client calls before discovery, during a refresh, or after invalidation | Warn and forward after initialization | Return a JSON-RPC error locally |
| Invalid frames, broken pagination, exhausted scan budget or timeout | Stop the session | Stop the session |

A refresh suspends the previous approval immediately. SplitGuard fetches every page, runs the combined scanner and compares the ordered manifest. It only sends one assembled list. A second concurrent list request or a client-supplied cursor gets an error. A change notification during pagination invalidates the pending result. The client must request a fresh list. Repeated notifications while already invalidated are coalesced.

A matching refresh restores access. Calls already dispatched can finish and return their results. Blocking a later request cannot reverse an earlier side effect. A blocked call or list gets a JSON-RPC error with the original client ID and code `-32001`. The session can continue after a policy denial. A fatal exchange error ends the proxy with exit code `2`.

## Protocol and privacy boundaries

- This is a tools-only subset of [MCP stdio](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) for protocol `2025-11-25`. It handles initialization, ping, [tool discovery and calls](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) and `notifications/tools/list_changed`. UTF-8 JSON-RPC messages occupy one line each. Request IDs are remapped upstream. The proxy returns a minimal initialization result without server instructions. It omits extra list metadata.
- No resources, prompts, sampling, tasks, progress forwarding, cancellation forwarding or batching. Unsupported requests receive errors. The proxy ignores other notifications. The separate HTTP client remains discovery-only.
- The frame limit is 4 MiB. A listing has a combined 4 MiB input limit, 16 pages and 512 tools. A request has a 30-second reply deadline shared across pages. A session allows 32 pending requests, 50,000 client requests and 1,000 list change notifications. Client request IDs must be unique strings of at most 256 characters or integers in the safe JSON range.
- Standard output carries protocol messages only. The proxy discards child stderr and writes its own warnings to stderr. The optional JSONL log records UTC time, mode, method, status, decision and, when applicable, tool name, rule IDs, reason or in-flight count. It omits arguments, raw descriptions, results and request IDs. Tool names can still be sensitive. The log is created exclusively and ignored by Git.
- The proxy checks the most recently observed catalog. It doesn't force a new list before every call. It can't detect a silent backend change behind identical metadata, inspect prompt injection in arguments or results, or authenticate the program behind a server name. One proxy cannot infer paths through a different proxy's tools.
