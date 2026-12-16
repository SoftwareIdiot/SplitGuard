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

**Exit codes** are `0` for no rule match, `1` for findings, and `2` for input, usage or scan errors. Exit code 1 is expected for the demos with findings. An empty report cannot establish safety.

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

- The CLI inspects snapshots only. It does not pin manifests, observe tool results, intercept calls or block a live agent.
- Rules are English heuristics. Quoted text, negation, implied intent, other languages and missing client context can change the interpretation. The supplied order may differ from the model's actual context.
- The scanner bounds phrase searches to four tools and 320 characters at each end, with short within-clause patterns. Schema matches approximate compatibility. Tool labels are supplied by the capture and are unauthenticated.
- CLI inputs are limited to 4 MiB total and 512 tools. IDs use 1–128 ASCII letters, digits, dots, underscores or hyphens. Dense graphs can exceed search budgets. A budget error stops analysis without returning a clean report.
