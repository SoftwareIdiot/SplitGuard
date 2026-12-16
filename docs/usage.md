# Using SplitGuard

[Back to the experiment](../README.md)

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
| SG101 | A recognized phrase spans two to four adjacent descriptions or tools connected by directed links | Tries spaces and character joins. For linked schemas, also considers descriptions of the matched fields |
| SG102 | A read reaches an outbound action within three directed hops, with a privacy cue and either a handoff or concealment | Breadth-first search tracks evidence along the route. Concealment raises the priority |
| SG103 | One server suggests replacing a named tool belonging to another server | Review for unintended shadowing |

Only handoffs, sequences and schema joins participate in graph traversal. Adjacency supplies phrase order only. SG101 records the first matching combination per path. SG102 retains one witness per source and destination, preferring a path with concealment. A shared field or a route is evidence to inspect. It does not prove execution, malicious intent or data movement.

## Boundaries

- The CLI inspects and pins saved snapshots only. It cannot observe tool results, intercept calls or block a live agent.
- Rules are English heuristics. Quoted text, negation, implied intent, other languages and missing client context can change the interpretation. The supplied order may differ from the model's actual context.
- The scanner bounds phrase searches to four tools and 320 characters at each end, with short within-clause patterns. Schema matches approximate compatibility. Tool labels are supplied by the capture and are unauthenticated.
- CLI inputs are limited to 4 MiB total, 512 servers and 512 tools. The lock limit is 1 MiB. IDs use 1–128 ASCII letters, digits, dots, underscores or hyphens. Metadata expansion is limited to 50,000 string fields and 16,777,216 characters of field paths. Dense graphs can exceed search budgets. A budget error stops analysis without returning a clean report.
