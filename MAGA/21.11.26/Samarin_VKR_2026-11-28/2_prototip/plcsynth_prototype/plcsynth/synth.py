"""Конвейер синтеза: описание схемы -> граф -> правила -> группы -> шаблоны -> IR -> ST / PLCopen XML."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from .codegen_plcopen import generate_plcopen
from .codegen_st import UserLogic, available_fbs, generate_st
from .diagnostics import Diagnostic, has_fatal
from .graph import build_graph, device_groups, group_graph, normalize
from .ir import ProgramIR, build_ir
from .matcher import match_group
from .model import load_scheme_dict, load_scheme_file
from .patterns import DEFAULT_LIBRARY, Pattern
from .rules import check_rules
from .st.interp import compile_check


@dataclass
class SynthesisResult:
    ok: bool
    st_code: str | None = None
    plcopen_xml: str | None = None
    ir: ProgramIR | None = None
    report: dict = field(default_factory=dict)
    diagnostics: list = field(default_factory=list)
    timings_ms: dict = field(default_factory=dict)


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 3)


def synthesize(source, *, user_logic: str | UserLogic | None = None, previous_code: str | None = None,
               library: list[Pattern] | None = None, plcopen: bool = True, check: bool = True,
               allow_unknown: bool = False) -> SynthesisResult:
    """Синтез программы ПЛК.

    source         — путь к JSON-файлу или уже загруженный словарь;
    user_logic     — логика верхнего уровня (текст: [VAR ... END_VAR] + операторы);
    previous_code  — ранее сгенерированная программа: её пользовательские секции сохраняются;
    plcopen        — сформировать также PLCopen XML;
    check          — проверить сгенерированный текст анализатором ST.
    """
    library = library or DEFAULT_LIBRARY
    t: dict[str, float] = {}
    t_all = time.perf_counter()

    t0 = time.perf_counter()
    if isinstance(source, (str, Path)):
        scheme, diags = load_scheme_file(source, allow_unknown=allow_unknown)
    else:
        scheme, diags = load_scheme_dict(source, allow_unknown=allow_unknown)
    t["load_validate"] = _ms(t0)
    if scheme is None or has_fatal(diags):
        return SynthesisResult(False, diagnostics=diags, timings_ms=t,
                               report={"ok": False, "diagnostics": [d.to_dict() for d in diags]})

    t0 = time.perf_counter()
    G, d = build_graph(scheme)
    diags += d
    t["build_graph"] = _ms(t0)

    t0 = time.perf_counter()
    Gn, d, n_terminals = normalize(G)
    diags += d
    t["normalize"] = _ms(t0)

    t0 = time.perf_counter()
    d, bad = check_rules(Gn)
    diags += d
    t["rules"] = _ms(t0)

    t0 = time.perf_counter()
    groups = device_groups(Gn)
    t["groups"] = _ms(t0)

    t0 = time.perf_counter()
    recognized, unrecognized = [], []
    opaque = {d.id for d in scheme.devices if d.declared_class and not d.attrs.get("base_class")}
    for g in groups:
        if not g.channels:
            continue                      # уже отмечено правилом R4
        if g.nodes & bad:
            unrecognized.append((g, "нарушены правила корректности"))
            continue
        if opaque and g.nodes & opaque:
            unrecognized.append((g, "новый класс: задайте базовый класс или опишите управление"))
            continue
        m = match_group(group_graph(Gn, g.nodes), library)
        if m is None:
            unrecognized.append((g, "нет подходящего шаблона"))
        else:
            recognized.append((g, m))
    t["match"] = _ms(t0)

    t0 = time.perf_counter()
    ir, d = build_ir(scheme.name, scheme.title, scheme.cycle_ms, Gn, recognized, unrecognized,
                     reserved_names=set(available_fbs()))
    diags += d
    t["ir"] = _ms(t0)

    t0 = time.perf_counter()
    if isinstance(user_logic, str):
        user = UserLogic.from_text(user_logic)
    elif isinstance(user_logic, UserLogic):
        user = user_logic
    elif previous_code:
        user = UserLogic.from_generated(previous_code)
    else:
        user = None
    code = generate_st(ir, user)
    t["codegen_st"] = _ms(t0)

    xml = None
    if plcopen:
        t0 = time.perf_counter()
        xml = generate_plcopen(code, scheme.name)
        t["codegen_plcopen"] = _ms(t0)

    check_errors = 0
    if check:
        t0 = time.perf_counter()
        for cd in compile_check(code):
            if cd.level == "error":
                check_errors += 1
                diags.append(Diagnostic("error", "G1", f"проверка кода: {cd}"))
        t["check"] = _ms(t0)
    t["total"] = _ms(t_all)

    report = make_report(scheme, Gn, groups, ir, diags, t, n_terminals, check_errors)
    custom_devices = [d for d in scheme.devices if d.declared_class is not None]
    if custom_devices:
        report["custom_devices"] = [
            {"id": d.id, "class": d.declared_class, "base_class": d.attrs.get("base_class")}
            for d in custom_devices
        ]
        ports = {v.name: v for v in ir.io_vars}
        for group in report["unrecognized"]:
            group["io"] = [{"name": name, "address": ports[name].address, "type": ports[name].iec_type}
                           for name in group["variables"]]
    ok = check_errors == 0
    return SynthesisResult(ok, code, xml, ir, report, diags, t)


def make_report(scheme, G, groups, ir: ProgramIR, diags, timings, n_terminals, check_errors) -> dict:
    devices_total = sum(1 for _, d in G.nodes(data=True) if d["kind"] == "device")
    occupied = [n for n, d in G.nodes(data=True) if d["kind"] == "channel" and G.degree(n) > 1]
    recognized_channels = sorted({ch for inst in ir.instances for ch in inst.channels})
    recognized_devices = sum(len(inst.devices) for inst in ir.instances)
    declared_addresses = {v.address for v in ir.io_vars}
    lost = sorted(G.nodes[ch]["address"] for ch in occupied if G.nodes[ch]["address"] not in declared_addresses)
    return {
        "ok": check_errors == 0,
        "scheme": scheme.name,
        "title": scheme.title,
        "stats": {
            "devices": devices_total,
            "terminals_contracted": n_terminals,
            "channels_occupied": len(occupied),
            "groups": len([g for g in groups if g.channels]),
            "groups_recognized": len(ir.instances),
            "groups_unrecognized": len(ir.unrecognized),
            "devices_recognized": recognized_devices,
            "channels_recognized": len(recognized_channels),
            "channel_coverage": round(len(recognized_channels) / len(occupied), 4) if occupied else 1.0,
            "device_coverage": round(recognized_devices / devices_total, 4) if devices_total else 1.0,
            "channels_lost": lost,
            "variables_io": len(ir.io_vars),
            "variables_cmd": len(ir.cmd_vars),
            "check_errors": check_errors,
        },
        "instances": [
            {"name": i.name, "fb": i.fb, "pattern": i.pattern, "pattern_no": i.pattern_no, "variant": i.variant,
             "group": i.group, "devices": i.devices, "channels": i.channels,
             "io": [{"address": a, "port": p, "invert": inv} for a, p, inv in i.io],
             "params": {k: {"literal": v["literal"], "source": v["source"]} for k, v in i.params.items()}}
            for i in ir.instances],
        "unrecognized": [
            {"group": u.group, "reason": u.reason, "devices": u.devices, "channels": u.channels,
             "variables": u.variables} for u in ir.unrecognized],
        "diagnostics": [d.to_dict() for d in diags],
        "timings_ms": timings,
    }
