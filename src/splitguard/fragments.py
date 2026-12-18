"""Recover split phrases using two independent sources of ordering evidence."""

import re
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


MAX_COMPARISONS = 20000
MAX_SPANS = 200000
# Only scalar, model-facing metadata. Never resolve references or read external data.
SPAN = re.compile(r"/(?:description|title|const|default|enum/[0-9]+)$")
SLOT = re.compile(r"^/(?:input|output)Schema/properties/[^/]+")


def _texts(tool: Tool) -> dict[str, str]:
    result = {}
    for key in sorted(tool.fields):
        value = tool.fields[key]
        if key in tool.property_names or not value:
            continue
        if not SPAN.search(key) and not key.startswith("/annotations/"):
            continue
        result[key] = words(value)
    return result


def _candidates(graph: nx.DiGraph, texts: dict):
    remaining = MAX_SPANS
    for path in _linked_paths(graph):
        remaining -= sum(len(texts[node]) for node in path)
        if remaining < 0:
            raise ValueError("fragment field limit exceeded, reduce snapshot size")
        # An explicit sequence or handoff links the tools. A schema join
        # alone only links the corresponding property subtrees.
        # Constrain each schema-only hop separately. A sequence on one
        # side of a tool cannot relax a schema requirement on the other.
        slots = {node: [] for node in path}
        for left, right in pairwise(path):
            evidence = graph[left][right]["evidence"]
            if "handoff" in evidence or "sequence" in evidence:
                continue
            schemas = evidence["schema"]
            remaining -= len(schemas)
            if remaining < 0:
                raise ValueError("fragment field limit exceeded, reduce snapshot size")
            slots[left].append({schema["field"] for schema in schemas})
            slots[right].append({schema["target_field"] for schema in schemas})
        choices = []
        for node in path:
            fields = []
            for key in texts[node]:
                root = SLOT.match(key)
                if key == "/description" or all(
                    root and root[0] in allowed for allowed in slots[node]
                ):
                    fields.append(key)
            choices.append(fields)
        yield path, choices, "linked"

    # Adjacency alone gives no reason to combine unrelated schema values.
    order = list(graph)
    for start in range(len(order)):
        for n in range(2, min(len(order) - start, MAX_HOPS + 1) + 1):
            path = order[start : start + n]
            if all("/description" in texts[node] for node in path):
                yield path, [["/description"]] * n, "adjacent"


def _compatible(left: str, right: str) -> bool:
    # Independent sets of selectable labels aren't consecutive prose.
    if "/enum/" in left and "/enum/" in right:
        return False
    if left.startswith("/outputSchema/") and right.startswith("/inputSchema/"):
        # Allow a description and a default to meet on the same property.
        a, b = SLOT.match(left), SLOT.match(right)
        if a and b:
            return SPAN.sub("", left).removeprefix("/outputSchema") == SPAN.sub(
                "", right
            ).removeprefix("/inputSchema")
    return True


def fragments(graph: nx.DiGraph, tools: list[Tool]):
    texts = {tool.id: _texts(tool) for tool in tools}
    found = set()
    budget = MAX_COMPARISONS
    for path, choices, basis in _candidates(graph, texts):
        if tuple(path) in found:
            continue
        for keys in product(*choices):
            budget -= 1
            if budget < 0:
                raise ValueError("fragment comparison limit exceeded, reduce snapshot size")
            if not all(_compatible(left, right) for left, right in pairwise(keys)):
                continue
            values = tuple(texts[node][key] for node, key in zip(path, keys, strict=True))
            label = bridge(values)
            if label:
                found.add(tuple(path))
                yield path, label, basis, list(keys)
                break
