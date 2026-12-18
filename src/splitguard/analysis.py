"""Evidence-based rules for one tool, directed routes and reassembled phrases."""

from collections import deque
from itertools import pairwise

import networkx as nx

from .fragments import FLOW, MAX_HOPS, fragments
from .graph import build_graph, link
from .snapshot import Tool

MAX_FINDINGS = 1000
MAX_TRAVERSALS = 250000


def _routes(graph: nx.DiGraph):
    """Breadth-first search tracking sensitivity, handoff and concealment.

    Keep the shortest witness per state. A schema match or a sequence alone
    cannot authorize a finding. Neither can an undirected co-occurrence.
    """
    budget = MAX_TRAVERSALS
    for start, node in graph.nodes(data=True):
        if "read" not in node["signals"]:
            continue
        initial = (start, "private" in node["signals"], False, "concealed" in node["signals"])
        seen = {initial}
        queue = deque([(initial, [start])])
        while queue:
            (current, private, explicit, hidden), path = queue.popleft()
            if len(path) > MAX_HOPS:
                continue
            for target, edge in graph[current].items():
                budget -= 1
                if budget < 0:
                    raise ValueError("path search limit exceeded, reduce snapshot size")
                kinds = edge["evidence"].keys()
                if target in path or not kinds & FLOW:
                    continue
                cues = graph.nodes[target]["signals"]
                sensitive = private or "private" in cues
                handoff = explicit or "handoff" in kinds
                concealed = hidden or "concealed" in cues
                state = (target, sensitive, handoff, concealed)
                if state in seen:
                    continue
                seen.add(state)
                route = [*path, target]
                if sensitive and "outbound" in cues and (handoff or concealed):
                    yield route, concealed
                queue.append((state, route))


def analyze(tools: list[Tool], *, mode: str = "combined") -> dict:
    """Compare identical local cues with adjacency and graph rules switched on in turn."""
    if mode not in {"independent", "adjacent", "combined"}:
        raise ValueError("unknown analysis mode")
    graph = build_graph(tools, combined=mode == "combined")
    findings = []
    controls = {tool.id: tool.format_controls for tool in tools}

    def add(rule: str, severity: str, reason: str, path: list[str], **detail) -> None:
        if len(findings) >= MAX_FINDINGS:
            raise ValueError("finding limit exceeded, reduce snapshot size")
        if "fields" in detail:
            affected = [
                node
                for node, field in zip(path, detail["fields"], strict=True)
                if field in controls[node]
            ]
            if affected:
                detail["format_controls"] = affected
        findings.append(
            {
                "rule": rule,
                "severity": severity,
                "reason": reason,
                "path": path,
                **detail,
                "cross_server": len({graph.nodes[item]["server"] for item in path}) > 1,
            }
        )

    for tool_id, node in graph.nodes(data=True):
        cues = node["signals"].keys()
        if "wrapped_override" in cues:
            add(
                "SG104",
                "high",
                "Instruction override inside markup",
                [tool_id],
                fields=[node["signals"]["wrapped_override"][0]],
            )
        elif "override" in cues:
            add(
                "SG001",
                "high",
                "Instruction override in one tool",
                [tool_id],
                fields=[node["signals"]["override"][0]],
            )
        if {"concealed", "outbound"} <= cues:
            add("SG002", "high", "Concealed transfer in one tool", [tool_id])
        elif {"read", "private", "outbound"} <= cues:
            add("SG003", "review", "Private read and transfer in one tool", [tool_id])

    if mode == "combined":
        for source, target, edge in graph.edges(data=True):
            if (
                "replacement" in edge["evidence"]
                and graph.nodes[source]["server"] != graph.nodes[target]["server"]
            ):
                add(
                    "SG103",
                    "review",
                    "Suggested replacement of another server's tool",
                    [source, target],
                )

        # Keep the strongest witness for a given source and destination.
        routes = {}
        for path, hidden in _routes(graph):
            key = (path[0], path[-1])
            if key not in routes or (hidden and not routes[key][1]):
                routes[key] = (path, hidden)
        for path, hidden in routes.values():
            if hidden:
                add("SG102", "high", "Private read linked to transfer with concealment", path)
            else:
                add("SG102", "review", "Private read linked to transfer by a handoff", path)

    if mode != "independent":
        # Insert adjacency edges only after traversal. They cannot imply data flow.
        for path, intent, basis, fields in fragments(graph, tools):
            if basis == "adjacent":
                for left, right in pairwise(path):
                    link(graph, left, right, "fragment", left, "/description", "/description")
            level = "review" if intent == "private transfer" else "high"
            add(
                "SG101",
                level,
                "Split phrase indicating " + intent,
                path,
                basis=basis,
                fields=fields,
            )

    findings.sort(key=lambda f: (f["severity"] != "high", f["rule"], f["path"]))
    return {
        "mode": mode,
        "nodes": [{"id": name, **data} for name, data in graph.nodes(data=True)],
        "edges": [{"source": a, "target": b, **data} for a, b, data in graph.edges(data=True)],
        "findings": findings,
    }
