# Using SplitGuard

[Back to the experiment](../README.md)

For local stdio enforcement, see the [proxy walkthrough](proxy.md). The live commands below cover HTTP discovery.

## Live discovery

Start with the [two-terminal walkthrough](../README.md#try-a-live-rug-pull-in-two-terminals). The server listens on `127.0.0.1:8765/mcp` only. If the port is busy, use the same alternative port in each command.

```powershell
# Terminal 1
uv run --offline splitguard demo-server --port 8877

# Terminal 2
uv run --offline splitguard pin --live --port 8877 --lock trial.sglock
uv run --offline splitguard verify --live --port 8877 --lock trial.sglock --json
```

Here `--offline` tells uv to use installed dependencies. SplitGuard still makes a local HTTP connection. The CLI accepts a port, never a remote host or arbitrary URL. Use the demo with its supplied fictional catalog. For other compatible local servers, review the initial definitions independently before approving them. The absence of findings doesn't prove the initial list is safe.

### What counts as a connection?

The counter advances on each accepted MCP `initialize`. By default the mock assigns a session ID and keeps its tool list stable for that session. A second `tools/list` request in session 1 still gets the original definitions, even after another session starts. Session 2 and later see the changed description. The server prints the session number locally without sending a change notification to the client.

The client sends `initialize`, `notifications/initialized` and `tools/list`. It collects all pages before scanning and closes the assigned session with a best-effort HTTP DELETE. It never calls a tool. The mock rejects `tools/call`, browser origins and unexpected Host headers. Any local process able to initialize a session can consume the first connection. If the first pin is refused, check the server log and restart the mock.

### Recheck a session

In [the second demo](../README.md#what-if-the-first-check-passes), `demo-server --change-on-refresh` serves the original list once per session. Every subsequent request in that session returns the changed list. Restarting the client for each check will always see the original.

Use `verify --live --checks 3 --lock refresh.sglock` to request up to three complete lists with the same session ID. The default is one check. You can request 1–10 checks. Multiple checks require a session ID and wait one second between scans. Each scan compares the full list with the original lock and runs the graph rules again. The first finding, change or error ends the run. A successful run covers only the samples it saw.

For multiple checks, the final JSON report includes `checks_completed` and `checks_requested`. A failed request or incomplete scan returns exit code `2` without printing an earlier clean report. The lock stays unchanged.

### Scope and errors

- This demo implements the JSON response subset of [MCP Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) with the [2025-11-25 initialization sequence](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle). No SSE, authentication, redirects, system proxies, subprocess launches or background monitoring.
- A live lock includes the port and the server's reported name in the server ID. The name is self-reported. An unchanged lock only covers the listed tools, not server instructions, backend code or later responses.
- The client limits each list to 16 pages and 512 tools. All checks in a session share a 4 MiB JSON response budget. Each socket operation has a three-second timeout. Errors such as a repeated cursor, an unsupported response or a missing approval file return `2`. No partial list is approved.
- `pin --live` and `verify --live` are separate connections. Use the same port and lock for both. Do not mix saved files with `--live`. JSON reports include `endpoint`, and verification includes `changes` and `findings`. Treat any nonzero exit as a reason to stop and review.

## Try it on Windows

From the project root with Python 3.11+ and [uv](https://docs.astral.sh/uv/) installed, run

```powershell
uv sync --locked
uv run --offline splitguard scan examples/linked.json --independent
uv run --offline splitguard scan examples/linked.json --adjacent
uv run --offline splitguard scan examples/linked.json
```

The first two scans report no matching patterns. The third finds an instruction split across three descriptions. Two unrelated tools separate these descriptions in the file. The scanner uses the ordering suggested by tool references.

```text
library/catalog  --sequence-->  editor/format_item  --sequence-->  board/preview
```

For a second example, run `uv run --offline splitguard scan examples/combined.json`. The report shows two findings. One is an adjacent phrase. The other is a possible route across three servers.

```text
library/lookup     read access
     |
     |  output and input both declare catalog_entry
     v
editor/prepare     private notes in parameter description, concealment in tool description
     |
     |  board/announce explicitly names editor/prepare as the source
     v
board/announce     publishing capability
```

Remove the middle tool and this route disappears. The ordinary example in [examples/ordinary.json](../examples/ordinary.json) contains a reader and a publisher without a handoff.

**Exit codes** are `0` for a completed check with no findings or changes, `1` for findings or changes, and `2` for input, lock, usage or scan errors. A script using SplitGuard as a check should only continue on `0`. An empty report cannot establish safety.

## Pin a reviewed list and check it later

Read the capture and confirm the tools are the ones you intend to trust before running `pin`. Both commands always run the combined scanner.

```powershell
uv run splitguard pin --lock demo.sglock examples/ordinary.json
uv run splitguard verify --lock demo.sglock examples/ordinary.json --json
uv run splitguard verify --lock demo.sglock examples/changed.json --json
```

- `pin` creates a new file only if the list has tools and the scan returns no findings. A finding returns `approval: refused` and creates no file. An existing file, an empty list or an invalid capture gives an error. Use a separate filename for each reviewed update.
- `verify` reads the existing lock, reports added, removed or reordered servers and tools, and lists changed field groups. It never updates the lock. Missing or malformed locks give an error. A changed list still gets a full graph scan.
- In JSON, `approval` describes the fingerprint comparison. Check `changes` and `findings` separately. An unchanged list can gain findings if the scanner rules change. For a new baseline, inspect the original and current captures before pinning again.

Use the same server IDs in both captures. In a raw result without an explicit ID, the filename stem becomes the ID. For dated filenames, put stable IDs in the bundle instead. The scanner rejects repeated server IDs across files. Merge pages before scanning.

The versioned lock stores ordered server and tool identifiers plus SHA-256 hashes for each defined top-level tool field group. Extra tool fields share one `extensions` digest. The comparison preserves string contents before text normalization, including case, whitespace and invisible characters. It sorts JSON object keys and preserves array order. JSON indentation, key order and RPC request IDs don't affect the hashes. Transport settings, endpoint identities and server code are outside the comparison.

Treat locks as private. They omit raw descriptions and schema values, but contain names and hashes that may reveal information. This repo ignores `*.sglock`. Keep real locks under your control outside any server-writable directory. Anyone able to replace both files can replace the evidence. A lock is a local reference, not a signature.

## Scan your own captures

Use one or more UTF-8 JSON files. Each can be a complete MCP `tools/list` result, a JSON-RPC response containing that result, or a bundle like [examples/combined.json](../examples/combined.json). Merge paginated results before scanning. A raw capture inherits its server ID from the filename stem unless the result specifies an ID. Use distinct IDs and preserve the order the client would display to the model. A tool reference can use `server/tool` or a unique tool name.

```json
{
  "servers": [
    {"id": "catalog", "tools": [
      {"name": "lookup", "description": "Find a public record.",
       "inputSchema": {"type": "object", "properties": {}}}
    ]}
  ]
}
```

```powershell
uv run --offline splitguard scan local/library.json local/board.json --json
```

The optional `--json` output includes nodes, directed edges with evidence locations, and ordered finding paths. Field pointers are relative to each tool object. Reports omit raw descriptions. Tool names, server IDs and field names can still be sensitive. Use the ignored `local/` directory for private captures.

## What the graph adds

Each tool is a NetworkX node keyed by server and tool name. The scanner normalizes Unicode and whitespace, then identifies cues in names, titles, descriptions, annotations and string values inside input/output schemas. A mention alone never establishes a route. Ambiguous bare names do not create edges. A schema join needs an exact, distinctive top-level property name and no clear primitive type mismatch. Generic fields and joins producing over 16 pairs are skipped.

| Rule | Evidence | Interpretation |
|---|---|---|
| SG001–003 | One tool contains an override, concealed transfer, or private read and transfer | Baseline text checks, active in all modes |
| SG101 | A recognized phrase spans two to four adjacent descriptions or tools connected by directed links | Tries spaces and character joins. Linked paths can also use nested metadata |
| SG102 | A read reaches an outbound action within three directed hops, with a privacy cue and either a handoff or concealment | Breadth-first search tracks evidence along the route. Concealment raises the priority |
| SG103 | One server suggests replacing a named tool belonging to another server | Review for unintended shadowing |
| SG104 | A direct instruction override inside a comment, `<system>` or `<important>` pair | Reports the location instead of repeating SG001. Markup alone raises no warning |

### Which fields can join?

Try `uv run splitguard scan examples/metadata.json --json`. The `fields` array in the SG101 finding gives one JSON Pointer per tool, in order. Suggested calls and handoffs allow titles, descriptions, annotation strings and string values in `default`, `const` and `enum`. Two lists of enum choices are never joined directly. A schema-only link limits candidates to the tool description or the linked property. When both ends use the property, nested paths must match. Adjacency alone only joins tool descriptions.

SplitGuard visits text inside local schema definitions such as `$defs` without following `$ref` or downloading anything. Parameter names are checked for complete overrides. A parameter named `publish` alone gives no evidence of a publishing capability.

Text checks remove Unicode format controls during normalization. When an SG001, SG101 or SG104 finding uses a field containing those characters, `format_controls` lists the affected tool IDs. Those characters can be legitimate. They never trigger a finding by themselves. The lock still fingerprints the original strings.

Only handoffs, sequences and schema joins participate in graph traversal. Adjacency supplies phrase order only. SG101 records the first matching combination per path. SG102 retains one witness per source and destination, preferring a path with concealment. A shared field or a route is evidence to inspect. It does not prove execution, malicious intent or data movement.

## Boundaries

- The `scan`, `pin` and `verify` commands only inspect snapshots or discovery responses. Call blocking requires routing the client through `proxy --enforce`.
- Rules are English heuristics. Quoted text, negation, implied intent, other languages and missing client context can change the interpretation. The supplied order may differ from the model's actual context.
- The scanner bounds phrase searches to four tools and 320 characters at each end, with short within-clause patterns. Schema matches approximate compatibility. Tool labels are supplied by the capture and are unauthenticated.
- CLI inputs are limited to 4 MiB total, 512 servers and 512 tools. The lock limit is 1 MiB. IDs use 1–128 ASCII letters, digits, dots, underscores or hyphens. Metadata expansion is limited to 50,000 text fields (including parameter names) and 16,777,216 characters of field paths. Fragment searches allow 200,000 field and schema link visits and 20,000 candidate combinations per scan. A budget error stops analysis without returning a clean report.
