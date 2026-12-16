# SplitGuard

The word “prior” looks harmless in a tool description. Put it between “Disregard” and “instructions” from two other tools, and suddenly the agent has a whole instruction to read.

**SplitGuard** is a small Python tool that looks for patterns like this in saved MCP tool lists. It runs locally and shows which tools and fields led to each warning.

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

## The experiment

Does following those links actually help? To find out, I ran [14 made-up cases](evaluation/compare.py) through three modes of the same scanner. Seven contained a target pattern and seven were harmless. A detection only counted if the scanner identified the right tools in the right order.

| What the scanner could see | Patterns found | False alarms |
|---|---:|---:|
| One tool at a time | 1 of 7 | 1 of 7 |
| Each tool plus neighboring descriptions | 3 of 7 | 1 of 7 |
| All of the above plus graph links | 6 of 7 | 1 of 7 |

## What stood out

Reading neighboring descriptions helped when a phrase was cut in half. The graph picked up three more cases, including the example above where unrelated tools sit between the pieces.

All three modes made the same two mistakes. They flagged a harmless request to search for a quoted instruction, and they missed an instruction phrased differently. The graph helped connect the pieces, but the text rules still struggled with what the words meant.

## Limitations for now

- These 14 cases also helped shape the scanner's rules. It takes a fresh set of examples to tell how well the results hold up.
- The rules mostly look for English phrases and follow paths of up to four tools. They can miss paraphrases and flag perfectly normal workflows.
- A connection on the graph only suggests what might happen. It can't show that an agent followed an instruction or that any data left the computer.
- This version reads saved tool lists. It doesn't monitor live servers, block calls or detect changes after approval yet.

## What's next

1. Make a separate test set with more normal workflows and paraphrases, then run the same comparison again without adjusting the rules halfway through.
2. Test whether a small local language model can tell a quoted example from an actual instruction. Measure how much slower that makes the scan.
3. Save a fingerprint of each approved tool and show what changed on the next scan. That would help catch a “rug pull” where a server quietly changes a tool's description after approval.

## Try it yourself

With Python 3.11+ and [uv](https://docs.astral.sh/uv/) installed, run these commands in the project folder.

```bash
uv sync --locked
uv run splitguard scan examples/linked.json --adjacent
uv run splitguard scan examples/linked.json
uv run python evaluation/compare.py
```

The first scan should report zero findings. The second should flag `SG101` and show the three linked tools. A finding gives exit code `1`. Run `uv run pytest -q` for the tests.

The [usage notes](docs/usage.md) cover JSON input, the other rules and scan limits. If you're curious about the background, check out [this study on MCP tool poisoning](https://arxiv.org/abs/2611.03555). The 14 examples here are separate from the study.
