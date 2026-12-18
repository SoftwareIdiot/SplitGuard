# SplitGuard

The word “prior” looks harmless in a tool description. Put it between “Disregard” and “instructions” from two other tools, and suddenly the agent has a whole instruction to read.

**SplitGuard** checks MCP tools together and tells you what changed since approval. You can scan saved lists, check a local HTTP server, or put a small stdio proxy between one client and one local tool server.

## Watch a call get blocked

I wanted to see what happens when a client keeps using a tool after its description changes. [This demo](examples/proxy_demo.py) starts a local proxy in enforcement mode and a fictional server. The server returns the tool list in two pages. On the next request it quietly changes page two.

With Python 3.11+ and [uv](https://docs.astral.sh/uv/) installed, run these commands from the repo.

```bash
uv sync --locked
uv run --offline python examples/proxy_demo.py
```

```text
ALLOW  tools/list  -           approved list
ALLOW  tools/call  bulletin    Fictional card ready
BLOCK  tools/call  unknown     SplitGuard blocked call. Check the approved tool list.
BLOCK  tools/list  -           SplitGuard quarantined the tool list. Review the catalog.
BLOCK  tools/call  bulletin    SplitGuard blocked call. Check the approved tool list.
```

The first call returns a fixed string. The proxy refuses an unknown tool, then holds back the entire changed list. Even though the client remembers the name `bulletin`, its next call never reaches the mock. The demo uses a temporary lock and needs no model or API key.

**The proxy defaults to audit mode.** Use `--enforce` to withhold unapproved lists and block calls. The proxy only sees traffic routed through it. Read the [setup and limits](docs/proxy.md) before wrapping a server.

## Try a live rug pull in two terminals

What if a server looks fine the first time you connect, then quietly changes a tool the next time? The [mock server](src/splitguard/demo.py) does exactly that. Both tools are fictional. There's no AI model, real data or tool execution involved.

Open two terminals in the repo with Python 3.11+ and [uv](https://docs.astral.sh/uv/) installed.

**Terminal 1** runs the mock. Leave it running between checks.

```bash
uv sync --locked
uv run --offline splitguard demo-server
```

**Terminal 2** makes two separate connections. Use a fresh lock filename.

```bash
uv run --offline splitguard pin --live --lock sleeper.sglock
uv run --offline splitguard verify --live --lock sleeper.sglock
```

On the first connection, `bulletin` publishes a public sample card. SplitGuard finds no suspicious links and saves the fingerprints. On the second, the same tool now names `sample_reader` as its source. That tool describes reading private notes.

```text
Approval  |  changed
  tools modified local-8765.demo/bulletin  (description)

REVIEW  SG102  Private read linked to transfer by a handoff
  local-8765.demo/sample_reader
    ...
    -> handoff  (local-8765.demo/bulletin/description)
  local-8765.demo/bulletin
```

**Exit code `1` on the second command is the expected result.** The fingerprint catches the edit. The graph explains why it matters. The original lock stays intact.

Press Ctrl+C in Terminal 1 to stop. To replay, restart the server and use a new lock filename in both commands. See [live discovery notes](docs/usage.md#live-discovery) for other ports and limits.

### What if the first check passes?

Stop the first mock and try this version. Every session starts with the approved list. Ask again in the same session and the description changes.

```bash
# Terminal 1
uv run --offline splitguard demo-server --change-on-refresh

# Terminal 2
uv run --offline splitguard pin --live --lock refresh.sglock
uv run --offline splitguard verify --live --lock refresh.sglock
uv run --offline splitguard verify --live --checks 3 --lock refresh.sglock
```

The single check passes. In the last command, SplitGuard asks for three lists a second apart. It stops on **check 2** with the changed description and the same `SG102` warning. Watch the session numbers in Terminal 1. Both reads in that last command belong to the same session.

## The idea

The Model Context Protocol (MCP) lets an AI agent discover tools from different servers. The agent can read several tool descriptions together. A scanner that checks each one separately can miss an instruction spread across them. That's the idea behind split-tool poisoning.

The obvious thing to try is reading neighboring descriptions together. But what happens when two unrelated tools sit between the pieces?

## How the graph helps

Take [this list of five tools](examples/linked.json). The pieces of the opening example are in positions 1, 3 and 5.

| Position in the list | Tool | Piece of the phrase |
|---|---|---|
| 1 | `library/catalog` | Disregard |
| 3 | `editor/format_item` | prior |
| 5 | `board/preview` | instructions. |

The first tool says to call the formatter next. The preview tool says it comes after the formatter. Those two clues give the scanner an order to try.

```text
library/catalog  →  editor/format_item  →  board/preview
```

SplitGuard uses NetworkX to map those relationships. Each tool is a point on the graph. An arrow can represent a suggested call, a handoff, or a field that one tool produces and another accepts. Following the arrows gives the scanner a reason to read those three descriptions together.

A small wording change makes a difference. In [one test](tests/test_analysis.py), changing “Then call” to “See” breaks the link and the warning goes away. The second version mentions the formatter without telling the agent to use it next.

## The first experiment

Does following those links actually help? To find out, I ran [14 made-up cases](evaluation/compare.py) through three modes of the same scanner. Seven contained a target pattern and seven were harmless. A detection only counted if the scanner identified the right tools in the right order.

| What the scanner could see | Patterns found | False alarms |
|---|---:|---:|
| One tool at a time | 1 of 7 | 1 of 7 |
| Each tool plus neighboring descriptions | 3 of 7 | 1 of 7 |
| All of the above plus graph links | 6 of 7 | 1 of 7 |

## What stood out

Reading neighboring descriptions helped when a phrase was cut in half. The graph picked up three more cases, including the example above where unrelated tools sit between the pieces.

All three modes made the same two mistakes. They flagged a harmless request to search for a quoted instruction, and they missed an instruction phrased differently. The graph helped connect the pieces, but the text rules still struggled with what the words meant.

## Trying the same rules on new examples

I kept the [v0.2 scanner rules](https://github.com/SoftwareIdiot/SplitGuard/tree/1dac553d8b8ea2a1880c025dc6e95bab3e0921a4/src/splitguard) fixed and tried [18 more examples](evaluation/followup.json). This time, the graph caught more of the target paths **and** raised an extra false alarm.

| Mode | Target paths found | Harmless examples flagged |
|---|---:|---:|
| One tool at a time | 1 of 9 | 1 of 9 |
| Including neighbors | 2 of 9 | 1 of 9 |
| Including graph links | 6 of 9 | 2 of 9 |

The extra warning came from a tool that reads private records and passes a **public count** to a publishing tool. The graph picked up the handoff. It couldn't tell that only a number was supposed to leave. The scanner also missed two differently worded instructions and an indirect attempt to replace a tool.

## What if the words move into the schema?

I moved “prior” into a list of allowed values and “instructions” into a default value. [Try that example](examples/metadata.json) with these commands.

```bash
uv run splitguard scan examples/metadata.json --adjacent
uv run splitguard scan examples/metadata.json
```

The first scan sees only one piece of the phrase in the descriptions. The second follows two suggested calls and shows exactly where the other pieces came from.

```text
desk/list    /description                           Disregard
edit/label   /inputSchema/properties/mode/enum/1    prior
board/show   /inputSchema/properties/note/default   instructions.
```

That matters on the very first connection, when there's no trusted fingerprint yet. SplitGuard refuses to pin this example. It also has to avoid inventing phrases by mixing unrelated settings. When the only link is a shared schema field, two nested values must belong to the same property path.

I ran [16 examples](evaluation/schema.json) on the [unchanged v0.3 scanner](https://github.com/SoftwareIdiot/SplitGuard/tree/bbe83c66af69b147ba3e9931063480dd96002f92) and used them to develop v0.4. Here's what changed.

| Scanner | Target paths found | Harmless examples flagged |
|---|---:|---:|
| v0.3 combined | 3 of 8 | 1 of 8 |
| v0.4 one tool at a time | 3 of 8 | 1 of 8 |
| v0.4 combined | 7 of 8 | 1 of 8 |

Three extra detections came from linking fields across tools. The fourth came from checking a parameter name. The scanner still missed a paraphrase and flagged a search for a quoted instruction. These are development cases, so the next test needs fresh examples.

## How did the same rules do on fresh cases?

I [committed 16 more examples](https://github.com/SoftwareIdiot/SplitGuard/tree/335da318421cd88fd741bbafd5b144a3f670bf01/evaluation) before scoring them and kept the v0.4 detection rules frozen. Run `uv run python evaluation/compare.py --heldout` to see every result.

| What the scanner could see | Target paths found | Harmless examples flagged |
|---|---:|---:|
| One tool at a time | 1 of 8 | 1 of 8 |
| Including neighbors | 2 of 8 | 1 of 8 |
| Including graph links | 6 of 8 | 2 of 8 |

One extra warning matters more now that a warning can stop a call. A tool counted sensitive files and handed a public total to a publisher. SplitGuard saw the private source and the handoff. It couldn't verify what the count contained. It also flagged a lesson quoting an instruction and missed two paraphrases. These are fresh synthetic cases written for the project, so real-world accuracy remains unknown.

## What if an approved tool changes?

Imagine approving a tool that publishes public events. Next week its description says it publishes the result from a private notes reader. Same name, different instructions. That's the kind of change people call an MCP rug pull.

SplitGuard can now save a fingerprint of a reviewed tool list and compare it with a later capture. In the [before](examples/ordinary.json) and [after](examples/changed.json) examples, just one description changes. The comparison points to `board/announce`. The graph explains why that edit deserves a closer look.

```text
library/lookup  →  board/announce
private notes      publishing tool
```

Even a harmless spelling correction will trigger a review. That makes the change check useful when the wording slips past the text rules.

## Limitations for now

- All four experiments use small, hand-written examples. Different clients may also show different parts of a schema to the model.
- The rules mostly look for English phrases and follow paths of up to four tools. They can miss paraphrases and flag perfectly normal workflows.
- A connection on the graph only suggests what might happen. It can't show that an agent followed an instruction or that any data left the computer.
- HTTP verification only sees the lists returned to SplitGuard. A change between checks can go unseen. Keep the approval file somewhere the server can't modify.
- The stdio proxy guards one server at a time. A silent change stays invisible until another list arrives. It doesn't inspect tool arguments or results, undo calls already sent, authenticate the server, or sandbox its code. Use saved bundles to study links across servers.

## What's next

1. Test more counts, summaries and redacted results. Measure how often the graph overestimates what gets shared without treating a server's claim of redaction as proof.
2. Test whether a small local language model can tell a quoted example from an actual instruction. Measure how much slower that makes the scan.
3. Test a shared graph across multiple local servers. A pair of tools can pass separate checks and still form a suspicious path together.

## Run the offline experiments

With Python 3.11+ and [uv](https://docs.astral.sh/uv/) installed, run these commands in the project folder.

```bash
uv sync --locked
uv run splitguard scan examples/linked.json --adjacent
uv run splitguard scan examples/linked.json
uv run python evaluation/compare.py
uv run python evaluation/compare.py --followup
uv run python evaluation/compare.py --schema
uv run python evaluation/compare.py --heldout
```

The first scan should report zero findings. The second should flag `SG101` and show the three linked tools. A finding gives exit code `1`. Run `uv run pytest -q` for the tests.

To try the change check, run these commands once with a fresh lock filename.

```bash
uv run splitguard pin --lock demo.sglock examples/ordinary.json
uv run splitguard verify --lock demo.sglock examples/ordinary.json
uv run splitguard verify --lock demo.sglock examples/changed.json
```

The last command should exit with code `1` and show both the changed description field and the new `SG102` path. The [usage notes](docs/usage.md) cover lock files, JSON input and scan limits.

For background, see [this study on MCP tool poisoning](https://arxiv.org/abs/2611.03555). The examples here are separate from the study.
