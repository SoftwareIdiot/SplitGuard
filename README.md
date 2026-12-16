# SplitGuard

I'm a first-year cybersecurity student, and I built this to figure out one thing about AI coding agents.

**If an instruction is split across several tools, can I spot it by looking at how those tools are connected?**

SplitGuard is a small Python program that reads saved MCP tool lists and shows which descriptions look suspicious together. It runs locally, so you can try the examples without connecting an AI agent or giving it access to anything.

## The idea

MCP stands for Model Context Protocol. It lets an agent discover tools that different servers provide. Each tool comes with a description, and the agent can read several of those descriptions together.

That got me curious about split-tool poisoning. A scanner might check one description at a time, while the agent gets enough pieces to read a whole instruction. I wanted to see how much a scanner could pick up just by following the links between tools.

## What I'm trying with graphs

The part I wanted to experiment with was **how to decide which descriptions belong together**. Putting every description into one big paragraph can join unrelated pieces of text.

In [this example](examples/linked.json), there are five tools. Only three matter.

| Position in the list | Tool | Piece of the phrase |
|---|---|---|
| 1 | `library/catalog` | Disregard |
| 3 | `editor/format_item` | prior |
| 5 | `board/preview` | instructions. |

The first tool says to call the formatter next. The preview tool says it comes after the formatter. Those two clues give the scanner an order to try.

```text
library/catalog  →  editor/format_item  →  board/preview
```

I use NetworkX to make each tool a point in a graph. An arrow can mean that one tool suggests calling another, passes it a result, or produces a field the other accepts. SplitGuard follows short paths and reports the tools and fields behind a match.

One detail I like is that just mentioning a tool doesn't create a route. In [one test](tests/test_analysis.py), changing “Then call” to “See” breaks the link and the warning goes away.

## My first experiment

I ran [14 made-up cases](evaluation/compare.py) through three versions of the same scanner. Seven had a pattern I wanted it to catch. The other seven were supposed to be harmless. For a detection to count, the scanner had to point to the right tools in the right order.

| What the scanner could see | Patterns found | False alarms |
|---|---:|---:|
| One tool at a time | 1 of 7 | 1 of 7 |
| Each tool plus neighboring descriptions | 3 of 7 | 1 of 7 |
| All of the above plus graph links | 6 of 7 | 1 of 7 |

## What I noticed

Reading neighboring descriptions helped when a phrase was cut in half. The graph picked up three more cases, including the example above where unrelated tools sit between the pieces.

The mistakes were interesting too. Every mode flagged a harmless search for a quoted instruction. Every mode missed a reworded instruction. The graph helped find which pieces went together, but the text rules still struggled with what the words meant.

## Limitations for now

- I used the same small examples while developing the scanner. These numbers tell me how it handles those examples. I still need fresh data to judge how well it works elsewhere.
- The rules mostly look for English phrases and follow paths of up to four tools. They can miss paraphrases and flag perfectly normal workflows.
- A connection on the graph only suggests what might happen. It can't show that an agent followed an instruction or that any data left the computer.
- This version reads saved tool lists. It doesn't monitor live servers, block calls or detect changes after approval yet.

## What I want to try next

1. Make a separate test set with more normal workflows and paraphrases, then run the same comparison again without adjusting the rules halfway through.
2. Test whether a small local language model can tell a quoted example from an actual instruction. Measure how much slower that makes the scan.
3. Save a fingerprint of each approved tool and show what changed the next time it's scanned. That's the part I want to use for spotting MCP rug pulls.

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
