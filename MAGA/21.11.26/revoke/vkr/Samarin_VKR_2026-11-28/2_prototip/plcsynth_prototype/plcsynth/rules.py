"""Правила корректности схемы R1–R4 (R5 — полнота атрибутов — проверяется при параметризации)."""
from __future__ import annotations

from collections import defaultdict

import networkx as nx

from .diagnostics import Diagnostic
from .graph import field_edges
from .model import CLASS_PARENT, is_subclass
from .naming import sanitize

DO_TARGETS = ("Relay", "Contactor", "Solenoid", "VFD", "Lamp")
AO_TARGETS = ("VFD", "AnalogActuator")


def _is_channel(G, n) -> bool:
    return G.nodes[n]["kind"] == "channel"


def check_rules(G: nx.DiGraph) -> tuple[list[Diagnostic], set]:
    """Возвращает диагностику и множество вершин, участвующих в нарушениях.

    Группа, содержащая такую вершину, не синтезируется (исключается целиком).
    """
    diags: list[Diagnostic] = []
    bad: set = set()

    def violation(code: str, msg: str, *nodes) -> None:
        diags.append(Diagnostic("error", code, msg, [G.nodes[n].get("label", n) for n in nodes]))
        bad.update(nodes)

    # ---- R1: совместимость сигналов
    for u, v, d in field_edges(G):
        tu, tv = G.nodes[u]["type"], G.nodes[v]["type"]
        unknown_u = G.nodes[u]["kind"] == "device" and tu not in CLASS_PARENT
        unknown_v = G.nodes[v]["kind"] == "device" and tv not in CLASS_PARENT
        et = d["type"]
        if _is_channel(G, u):
            kind = G.nodes[u]["ch_kind"]
            if kind in ("DI", "AI"):
                violation("R1", f"входной канал {u} не может быть источником сигнала", u, v)
            elif et != "wire":
                violation("R1", f"канал {u} соединяется с устройством только проводом (wire)", u, v)
            elif kind == "DO" and not unknown_v and not any(is_subclass(tv, t) for t in DO_TARGETS):
                violation("R1", f"к дискретному выходу {u} подключён {tv} — ожидалось реле, контактор,"
                                " соленоид, ПЧ или лампа", u, v)
            elif kind == "AO" and not unknown_v and not any(is_subclass(tv, t) for t in AO_TARGETS):
                violation("R1", f"к аналоговому выходу {u} подключён {tv} — ожидался ПЧ или аналоговый"
                                " исполнительный механизм", u, v)
        if _is_channel(G, v):
            kind = G.nodes[v]["ch_kind"]
            if kind in ("DO", "AO"):
                violation("R1", f"выходной канал {v} не может быть приёмником сигнала", u, v)
            elif kind == "DI":
                if et == "wire" and not unknown_u and not is_subclass(tu, "DiscreteSensor"):
                    violation("R1", f"к дискретному входу {v} проводом подключён {tu} — ожидался дискретный"
                                    " датчик (сигнал состояния исполнителя — связь feedback)", u, v)
                elif et == "feedback" and not unknown_u and not is_subclass(tu, "Actuator"):
                    violation("R1", f"связь feedback на {v} должна идти от исполнительного устройства", u, v)
                elif et == "drives":
                    violation("R1", f"связь drives не может заканчиваться на канале {v}", u, v)
            elif kind == "AI":
                if et != "wire" or (not unknown_u and not is_subclass(tu, "AnalogSensor")):
                    violation("R1", f"к аналоговому входу {v} подключён {tu} — ожидался аналоговый датчик", u, v)
                else:
                    mod = G.nodes[G.nodes[v]["module"]]
                    m_sig = mod["attrs"].get("signal", "4-20mA")
                    s_sig = G.nodes[u]["attrs"].get("signal", "4-20mA" if tu in CLASS_PARENT else m_sig)
                    if s_sig != m_sig:
                        violation("R1", f"сигнал датчика {G.nodes[u]['label']} ({s_sig}) не совпадает с типом"
                                        f" входа модуля {mod['label']} ({m_sig})", u, v)
        if not _is_channel(G, u) and not _is_channel(G, v) and et == "feedback":
            violation("R1", f"связь feedback {u} -> {v} должна заканчиваться на дискретном входе", u, v)

    # ---- R2: одно устройство на канал
    for n, nd in G.nodes(data=True):
        if nd["kind"] != "channel":
            continue
        deg = sum(1 for _ in G.in_edges(n)) + sum(1 for _ in G.out_edges(n))
        deg -= 1  # ребро contains от модуля
        shared = G.nodes[nd["module"]]["attrs"].get("shared_channels", [])
        if deg > 1 and nd["index"] not in shared:
            neigh = [x for x in nx.all_neighbors(G, n) if G.nodes[x]["kind"] == "device"]
            violation("R2", f"к каналу {n} подключено несколько устройств: {', '.join(neigh)}", n, *neigh)

    # ---- R3: уникальность адресов и имён
    by_addr = defaultdict(list)
    occupied = set()
    for n, nd in G.nodes(data=True):
        if nd["kind"] == "channel":
            by_addr[nd["address"]].append(n)
            if G.degree(n) > 1:
                occupied.add(n)
    for addr, chans in by_addr.items():
        if len(chans) > 1 and any(c in occupied for c in chans):
            violation("R3", f"адрес {addr} совпадает у каналов {', '.join(chans)} (пересечение адресов модулей)",
                      *[c for c in chans if c in occupied])
    by_tag = defaultdict(list)
    for n, nd in G.nodes(data=True):
        if nd["kind"] == "device":
            by_tag[sanitize(nd.get("tag") or n).upper()].append(n)
    for tag, devs in by_tag.items():
        if len(devs) > 1:
            diags.append(Diagnostic("warning", "R3", f"устройства {', '.join(devs)} дают одинаковое имя {tag};"
                                                      " имена экземпляров будут уточнены суффиксом", devs))

    # ---- R4: достижимость — каждое устройство связано с каналом ПЛК
    U = nx.Graph()
    for u, v, _ in field_edges(G):
        U.add_edge(u, v)
    for n, nd in G.nodes(data=True):
        if nd["kind"] == "device":
            U.add_node(n)
    for comp in nx.connected_components(U):
        if not any(G.nodes[n]["kind"] == "channel" for n in comp):
            devs = sorted(comp)
            violation("R4", f"устройства не связаны ни с одним каналом ПЛК: {', '.join(devs)}", *devs)
    return diags, bad
