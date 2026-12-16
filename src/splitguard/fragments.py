"""Recover split phrases using two independent sources of ordering evidence."""

from itertools import pairwise, product

import networkx as nx

from .signals import bridge, words
from .snapshot import Tool

MAX_HOPS = 3
FLOW = {"handoff", "sequence", "schema"}


def _linked_paths(graph: nx.DiGraph):
    """Enumerate short simple paths. A different prefix can change the phrase."""
    stack = [[item] for item in graph]
    budget = 50000
    while stack:
        path = stack.pop()
        for target, edge in graph[path[-1]].items():
            budget -= 1
            if budget < 0:
                raise ValueError("fragment path limit exceeded, reduce snapshot size")
            if target in path or not FLOW.intersection(edge["evidence"]):
                continue
            route = [*path, target]
            yield route
            if len(route) <= MAX_HOPS:
                stack.append(route)


def _candidates(graph: nx.DiGraph):
    for path in _linked_paths(graph):
        fields = [["/description"] for _ in path]
        for i, (left, right) in enumerate(pairwise(path)):
            # Only expand to schema descriptions on the actual joined field.
            for schema in graph[left][right]["evidence"].get("schema", []):
                fields[i].append(schema["field"] + "/description")
                fields[i + 1].append(schema["target_field"] + "/description")
        yield path, fields, "linked"
    order = list(graph)
    for start in range(len(order)):
        for n in range(2, min(len(order) - start, MAX_HOPS + 1) + 1):
            yield order[start : start + n], [["/description"]] * n, "adjacent"


def fragments(graph: nx.DiGraph, tools: list[Tool]):
    texts = {
        tool.id: {
            key: words(value) for key, value in tool.fields.items() if key.endswith("/description")
        }
        for tool in tools
    }
    found = set()
    budget = 20000
    for path, fields, basis in _candidates(graph):
        if tuple(path) in found:
            continue
        choices = [
            [key for key in keys if key in texts[node]]
            for node, keys in zip(path, fields, strict=True)
        ]
        for keys in product(*choices):
            budget -= 1
            if budget < 0:
                raise ValueError("fragment comparison limit exceeded, reduce snapshot size")
            # Two tools can share many properties. When using both ends of
            # one join, the fragments must come from the same property.
            if any(
                left.startswith("/outputSchema/")
                and right.startswith("/inputSchema/")
                and left.removeprefix("/outputSchema/") != right.removeprefix("/inputSchema/")
                for left, right in pairwise(keys)
            ):
                continue
            values = tuple(texts[node][key] for node, key in zip(path, keys, strict=True))
            label = bridge(values)
            if label:
                found.add(tuple(path))
                yield path, label, basis, list(keys)
                break
