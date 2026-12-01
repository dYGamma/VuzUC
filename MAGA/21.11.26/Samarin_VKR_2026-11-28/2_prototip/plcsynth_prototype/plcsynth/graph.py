"""Графовая модель схемы: построение, нормализация (свёртка клемм), группы устройств.

Вершины: ПЛК, модули, каналы модулей, полевые устройства.
Рёбра: contains (ПЛК -> модуль -> канал) и полевые связи wire / drives / feedback,
направленные от источника сигнала к приёмнику.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import networkx as nx

from .diagnostics import Diagnostic
from .model import FIELD_EDGE_TYPES, Scheme, channel_ref


def build_graph(s: Scheme) -> tuple[nx.DiGraph, list[Diagnostic]]:
    diags: list[Diagnostic] = []
    G = nx.DiGraph(name=s.name)
    plc_id = s.plc["id"]
    G.add_node(plc_id, kind="plc", type="PLC", attrs=dict(s.plc), label=plc_id)
    for m in s.modules:
        G.add_node(m.id, kind="module", type=f"IOModule.{m.kind}", attrs=dict(m.attrs),
                   label=m.id, base=m.base, ch_kind=m.kind)
        G.add_edge(plc_id, m.id, type="contains", attrs={})
        for i in range(m.channels):
            cid = channel_ref(m.id, i)
            G.add_node(cid, kind="channel", type=f"Channel.{m.kind}", ch_kind=m.kind, index=i,
                       module=m.id, address=m.address(i), attrs={}, label=cid)
            G.add_edge(m.id, cid, type="contains", attrs={})
    for d in s.devices:
        G.add_node(d.id, kind="device", type=d.cls, attrs=dict(d.attrs), tag=d.tag, label=d.tag)
    for c in s.connections:
        if G.has_edge(c.src, c.dst):
            diags.append(Diagnostic("warning", "S5", f"повторное соединение {c.src} -> {c.dst} пропущено",
                                    [c.src, c.dst]))
            continue
        G.add_edge(c.src, c.dst, type=c.type, attrs=dict(c.attrs))
    return G, diags


def normalize(G: nx.DiGraph) -> tuple[nx.DiGraph, list[Diagnostic], int]:
    """Свёртка клемм: клемма прозрачна, связь "A -> клемма -> B" заменяется на "A -> B".

    Тип и атрибуты результирующей связи берутся у входящей связи (например,
    feedback с контактом NC), атрибуты исходящей дополняют их.
    Возвращает новый граф, диагностику и число свёрнутых клемм.
    """
    H = G.copy()
    diags: list[Diagnostic] = []
    terminals = [n for n, d in H.nodes(data=True) if d.get("type") == "Terminal"]
    removed = 0
    for t in terminals:
        ins = list(H.in_edges(t, data=True))
        outs = list(H.out_edges(t, data=True))
        for _, _, d in ins + outs:
            if d["type"] == "drives":
                diags.append(Diagnostic("warning", "N2", f"клемма {t} участвует в связи типа drives", [t]))
        if not ins or not outs:
            diags.append(Diagnostic("warning", "N1", f"клемма {t} подключена только с одной стороны — пропущена",
                                    [t]))
        for u, _, din in ins:
            for _, v, dout in outs:
                if u == v:
                    continue
                attrs = dict(dout.get("attrs", {}))
                attrs.update(din.get("attrs", {}))
                if H.has_edge(u, v):
                    diags.append(Diagnostic("warning", "N3", f"после свёртки клеммы {t} связь {u} -> {v} дублируется",
                                            [u, v]))
                    continue
                H.add_edge(u, v, type=din["type"], attrs=attrs, via=[*din.get("via", []), t, *dout.get("via", [])])
        H.remove_node(t)
        removed += 1
    return H, diags, removed


def field_edges(G: nx.DiGraph):
    """Полевые связи (без contains)."""
    for u, v, d in G.edges(data=True):
        if d["type"] in FIELD_EDGE_TYPES:
            yield u, v, d


@dataclass
class Group:
    """Группа устройства: компонента связности полевых связей вместе с каналами ПЛК."""
    gid: int
    nodes: frozenset
    channels: list = field(default_factory=list)
    devices: list = field(default_factory=list)


def device_groups(G: nx.DiGraph) -> list[Group]:
    """Компоненты связности неориентированного графа полевых связей.

    Рёбра принадлежности (contains) исключаются, поэтому каналы одного модуля
    не связывают разные устройства. Сложность O(|V| + |E|).
    """
    U = nx.Graph()
    for u, v, _ in field_edges(G):
        U.add_edge(u, v)
    for n, d in G.nodes(data=True):
        if d["kind"] == "device":
            U.add_node(n)
    groups = []
    for comp in nx.connected_components(U):
        chans = sorted((n for n in comp if G.nodes[n]["kind"] == "channel"),
                       key=lambda c: (G.nodes[c]["module"], G.nodes[c]["index"]))
        devs = sorted(n for n in comp if G.nodes[n]["kind"] == "device")
        groups.append(Group(0, frozenset(comp), chans, devs))

    def order(g: Group):
        if g.channels:
            first = g.channels[0]
            return (0, G.nodes[first]["module"], G.nodes[first]["index"])
        return (1, g.devices[0] if g.devices else "", 0)

    groups.sort(key=order)
    for i, g in enumerate(groups, 1):
        g.gid = i
    return groups


def group_graph(G: nx.DiGraph, nodes) -> nx.DiGraph:
    """Индуцированный подграф группы, только полевые связи."""
    nodes = set(nodes)
    H = nx.DiGraph()
    for n in nodes:
        H.add_node(n, **G.nodes[n])
    for u, v, d in G.edges(nodes, data=True):
        if v in nodes and d["type"] in FIELD_EDGE_TYPES:
            H.add_edge(u, v, **d)
    return H
