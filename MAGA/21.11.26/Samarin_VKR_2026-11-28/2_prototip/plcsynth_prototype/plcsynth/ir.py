"""Промежуточное представление (IR) программы, не зависящее от языка вывода, и его построение."""
from __future__ import annotations

from dataclasses import dataclass, field

import networkx as nx

from .diagnostics import Diagnostic
from .graph import Group
from .matcher import Match
from .naming import NameRegistry
from .patterns import Ctx, MissingAttribute, Pattern

CHANNEL_IEC_TYPE = {"DI": "BOOL", "DO": "BOOL", "AI": "INT", "AO": "INT"}


@dataclass
class Var:
    name: str
    iec_type: str
    address: str | None = None
    comment: str = ""
    section: str = "io"          # io | cmd
    channel: str | None = None
    device: str | None = None


@dataclass
class FBInstance:
    name: str
    fb: str
    pattern: str
    pattern_no: int
    variant: str
    group: int
    variant_no: int = 1
    inputs: list = field(default_factory=list)     # (порт, выражение ST)
    outputs: list = field(default_factory=list)    # (порт, переменная)
    params: dict = field(default_factory=dict)     # порт -> {"value", "literal", "source"}
    io: list = field(default_factory=list)         # (адрес, порт, инверсия)
    devices: list = field(default_factory=list)
    channels: list = field(default_factory=list)


@dataclass
class UnrecognizedGroup:
    group: int
    reason: str
    devices: list
    channels: list
    variables: list


@dataclass
class ProgramIR:
    scheme: str
    title: str
    cycle_ms: int
    io_vars: list = field(default_factory=list)
    cmd_vars: list = field(default_factory=list)
    instances: list = field(default_factory=list)
    unrecognized: list = field(default_factory=list)

    @property
    def fb_types(self) -> list[str]:
        seen = []
        for inst in self.instances:
            if inst.fb not in seen:
                seen.append(inst.fb)
        return seen


def st_literal(value, iec_type: str) -> str:
    """Значение параметра -> литерал ST нужного типа."""
    if iec_type == "TIME":
        return f"T#{int(round(float(value)))}ms"
    if iec_type == "BOOL":
        return "TRUE" if value else "FALSE"
    if iec_type in ("INT", "DINT", "UINT"):
        return str(int(value))
    if iec_type in ("REAL", "LREAL"):
        x = float(value)
        if x != x or x in (float("inf"), float("-inf")):
            raise ValueError(f"недопустимое вещественное значение {value}")
        s = repr(x)
        if "e" in s or "E" in s:
            s = f"{x:.6E}"
        elif "." not in s:
            s += ".0"
        return s
    raise ValueError(f"тип {iec_type} не поддерживается для литерала")


def _channel_label(G: nx.DiGraph, ch: str, device_hint: str = "") -> str:
    nd = G.nodes[ch]
    return f"{ch} {nd['ch_kind']}" + (f" <- {device_hint}" if device_hint else "")


def build_ir(scheme_name: str, title: str, cycle_ms: int, G: nx.DiGraph,
             recognized: list[tuple[Group, Match]], unrecognized: list[tuple[Group, str]],
             reserved_names: set[str]) -> tuple[ProgramIR, list[Diagnostic]]:
    ir = ProgramIR(scheme_name, title, cycle_ms)
    diags: list[Diagnostic] = []
    names = NameRegistry(reserved_names)
    pending_unrec = list(unrecognized)

    for group, match in recognized:
        pat: Pattern = match.pattern
        ctx = Ctx(G, match.mapping)
        # параметры считаются до выдачи имён: при нехватке атрибута (R5) группа не синтезируется
        try:
            params = {}
            for p in pat.params:
                value = p.fn(ctx)
                params[p.port] = {"value": value, "literal": st_literal(value, p.iec_type), "source": p.source}
        except MissingAttribute as ex:
            diags.append(Diagnostic("error", "R5", f"у {ex.element} нет обязательного атрибута «{ex.attr}» —"
                                                   f" шаблон «{pat.title}» не применён", [ex.element]))
            pending_unrec.append((group, f"R5: нет атрибута {ex.element}.{ex.attr}"))
            continue
        except (ValueError, TypeError) as ex:
            diags.append(Diagnostic("error", "R5", f"недопустимое значение атрибута в группе {group.gid}: {ex}",
                                    group.devices))
            pending_unrec.append((group, f"R5: {ex}"))
            continue

        main_node = match.mapping[pat.instance_role]
        tag = G.nodes[main_node].get("tag") or main_node
        inst_name = names.unique(tag)
        inst = FBInstance(name=inst_name, fb=pat.fb, pattern=pat.pid, pattern_no=pat.number,
                          variant=match.variant.name, group=group.gid,
                          variant_no=pat.variants.index(match.variant) + 1,
                          devices=[G.nodes[d].get("label", d) for d in group.devices], channels=list(group.channels))
        # команды верхнего уровня
        for cmd in pat.commands:
            vname = names.unique(f"{inst_name}_{cmd.suffix}")
            ir.cmd_vars.append(Var(vname, cmd.iec_type, comment=f"{inst_name}: {cmd.comment}", section="cmd",
                                   device=inst_name))
            inst.inputs.append((cmd.port, vname))
        # каналы
        out_assign = []
        for b in pat.io:
            ch = match.mapping[b.role]
            nd = G.nodes[ch]
            vname = names.unique(f"{inst_name}_{b.suffix}")
            ir.io_vars.append(Var(vname, CHANNEL_IEC_TYPE[nd["ch_kind"]], nd["address"],
                                  comment=f"{ch} {nd['ch_kind']}: {inst_name} {b.comment}",
                                  channel=ch, device=inst_name))
            invert = bool(b.invert_edge) and ctx.contact(*b.invert_edge) == "NC"
            if b.direction == "in":
                inst.inputs.append((b.port, f"NOT {vname}" if invert else vname))
            else:
                out_assign.append((b.port, vname))
            inst.io.append((nd["address"], b.port, invert))
        for port, prm in params.items():
            inst.inputs.append((port, prm["literal"]))
        inst.outputs = out_assign
        inst.params = params
        ir.instances.append(inst)

    # нераспознанные группы: только переменные каналов, ничего не теряется молча
    pending_unrec.sort(key=lambda x: x[0].gid)
    for group, reason in pending_unrec:
        variables = []
        for ch in group.channels:
            nd = G.nodes[ch]
            neigh = [x for x in nx.all_neighbors(G, ch) if G.nodes[x]["kind"] == "device"]
            hint = G.nodes[neigh[0]].get("tag", neigh[0]) if neigh else ch
            vname = names.unique(f"{hint}_{nd['ch_kind']}")
            v = Var(vname, CHANNEL_IEC_TYPE[nd["ch_kind"]], nd["address"],
                    comment=f"{ch} {nd['ch_kind']}: NOT RECOGNIZED (group {group.gid})", channel=ch, device=hint)
            ir.io_vars.append(v)
            variables.append(vname)
        ir.unrecognized.append(UnrecognizedGroup(group.gid, reason,
                                                 [G.nodes[d].get("label", d) for d in group.devices],
                                                 list(group.channels), variables))
        if group.channels:
            diags.append(Diagnostic("warning", "M1", f"группа {group.gid} не распознана ({reason}); для её каналов"
                                                     " созданы только переменные",
                                    [G.nodes[d].get("label", d) for d in group.devices]))
    return ir, diags
