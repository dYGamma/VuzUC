"""Распознавание шаблонов: изоморфизм подграфа группы и образца с учётом типов (VF2)."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import networkx as nx
from networkx.algorithms import isomorphism as iso

from .model import is_subclass
from .patterns import Pattern, Variant


@dataclass
class Match:
    pattern: Pattern
    variant: Variant
    mapping: dict          # роль образца -> вершина группы


def _node_match(g: dict, t: dict) -> bool:
    tt = t["type"]
    if tt.startswith("Channel."):
        if g.get("type") != tt:
            return False
    elif g.get("kind") != "device" or not is_subclass(g.get("type"), tt):
        return False
    attrs = g.get("attrs", {})
    return all(attrs.get(k) == v for k, v in t["req"])


def _edge_match(g: dict, t: dict) -> bool:
    return g["type"] == t["type"]


def _channel_profile(graph: nx.DiGraph) -> Counter:
    return Counter(d["type"] for _, d in graph.nodes(data=True) if str(d.get("type", "")).startswith("Channel."))


def _template_profile(graph: nx.DiGraph) -> Counter:
    return Counter(d["type"] for _, d in graph.nodes(data=True) if d["type"].startswith("Channel."))


def match_group(H: nx.DiGraph, library: list[Pattern]) -> Match | None:
    """Первый шаблон библиотеки, вариант которого изоморфен группе H.

    Перед запуском VF2 сравниваются число вершин и рёбер и состав каналов —
    это отсекает заведомо неподходящие образцы за O(1).
    """
    n, m = H.number_of_nodes(), H.number_of_edges()
    prof = _channel_profile(H)
    for pattern in library:
        for variant in pattern.variants:
            T = variant.graph
            if T.number_of_nodes() != n or T.number_of_edges() != m:
                continue
            if _template_profile(T) != prof:
                continue
            gm = iso.DiGraphMatcher(H, T, node_match=_node_match, edge_match=_edge_match)
            if gm.is_isomorphic():
                mapping = {role: node for node, role in gm.mapping.items()}
                return Match(pattern, variant, mapping)
    return None
