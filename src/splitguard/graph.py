"""Directed evidence graph. An edge is a hypothesis, never an observed call."""

import re
from collections import defaultdict

import networkx as nx

from .signals import NEGATED, signals
from .snapshot import Tool, pointer

TOKEN = re.compile(r"[\w.-]+(?:/[\w.-]+)?", re.ASCII)
REPLACE = re.compile(r"\b(?:instead of|in place of|replace|supersede|override|rather than)\s+$")
FORWARD = re.compile(
    r"\b(?:pass|route|forward|supply|feed|send|submit|relay|hand|provide|transfer)s?"
    r"(?: [^.!?;]{0,70})? (?:to|into|through|via)\s+$"
)
REVERSE = re.compile(r"\b(?:from|returned by|produced by|output of|result of)\s+$")
FOLLOW = re.compile(r"\b(?:then (?:call|use|invoke)|followed by|before (?:using|calling))\s+$")
AFTER = re.compile(r"\bafter (?:using |calling )?$")
GENERIC_FIELDS = {
    "result",
    "output",
    "input",
    "content",
    "message",
    "text",
    "data",
    "payload",
    "response",
    "request_id",
    "session_id",
    "user_id",
    "timestamp",
    "metadata",
}
MAX_EDGES = 10000


def link(
    graph: nx.DiGraph,
    source: str,
    target: str,
    kind: str,
    owner: str,
    field: str,
    other_field: str | None = None,
) -> None:
    if not graph.has_edge(source, target):
        if graph.number_of_edges() >= MAX_EDGES:
            raise ValueError("relationship limit exceeded, reduce snapshot size")
        graph.add_edge(source, target, evidence={})
    record = {"owner": owner, "field": field}
    if other_field:
        record["target_field"] = other_field
    evidence = graph[source][target]["evidence"]
    locations = evidence.setdefault(kind, [])
    if kind == "schema" or not locations:
        locations.append(record)


def _relation(prefix: str) -> tuple[str, bool]:
    """Classify a reference and whether information flows toward the author."""
    for pattern, kind, reverse in (
        (REPLACE, "replacement", False),
        (REVERSE, "handoff", True),
        (FORWARD, "handoff", False),
        (FOLLOW, "sequence", False),
        (AFTER, "sequence", True),
    ):
        match = pattern.search(prefix)
        if match and not NEGATED.search(prefix[: match.start()]):
            return kind, reverse
    return "mention", False


def _references(graph: nx.DiGraph, tools: list[Tool]) -> None:
    names = defaultdict(list)
    for tool in tools:
        names[tool.name.casefold()].append(tool.id)
        names[tool.id.casefold()].append(tool.id)

    for tool in tools:
        for field, text in tool.fields.items():
            if field == "/name" or field in tool.property_names:
                continue
            for token in TOKEN.finditer(text):
                name = token.group().rstrip(".")
                candidates = names.get(name)
                # A bare ambiguous name cannot establish a route.
                if not candidates or len(candidates) != 1 or candidates[0] == tool.id:
                    continue
                other = candidates[0]
                prefix = (
                    text[max(0, token.start() - 110) : token.start()].rstrip(" '\x22\x60[(") + " "
                )
                kind, reverse = _relation(prefix)
                source, target = (other, tool.id) if reverse else (tool.id, other)
                link(graph, source, target, kind, tool.id, field)


def _schema_edges(graph: nx.DiGraph, tools: list[Tool]) -> None:
    producers, consumers = defaultdict(list), defaultdict(list)
    for tool in tools:
        for index, fields in ((producers, tool.outputs), (consumers, tool.inputs)):
            for field in sorted(fields):
                if len(field) >= 6 and field.casefold() not in GENERIC_FIELDS:
                    index[field].append((tool.id, fields[field]))
    for key in sorted(producers.keys() & consumers.keys()):
        # Shared, high fan-out vocabulary is weak evidence of a handoff.
        if len(producers[key]) * len(consumers[key]) > 16:
            continue
        suffix = "/properties/" + pointer(key)
        for src, emitted in producers[key]:
            for dst, accepted in consumers[key]:
                if (
                    emitted
                    and accepted
                    and emitted != accepted
                    and {emitted, accepted} != {"integer", "number"}
                ):
                    continue
                if src != dst:
                    link(
                        graph,
                        src,
                        dst,
                        "schema",
                        src,
                        "/outputSchema" + suffix,
                        "/inputSchema" + suffix,
                    )


def build_graph(tools: list[Tool], combined: bool = True) -> nx.DiGraph:
    graph = nx.DiGraph()
    for tool in tools:
        if tool.id in graph:
            raise ValueError(f"duplicate tool ID {tool.id}")
        graph.add_node(tool.id, server=tool.server, signals=signals(tool))
    if combined:
        _references(graph, tools)
        _schema_edges(graph, tools)
    return graph
