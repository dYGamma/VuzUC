"""Генератор синтетических схем заданного размера для опыта И6 (масштабируемость).

Единица оборудования выбирается случайно (фиксированное зерно) с весами, близкими к типовому
составу АСУ ТП: дискретные датчики 35 %, аналоговые датчики 20 %, двигатели прямого пуска 20 %,
клапаны 15 %, двигатели с ПЧ 5 %, аналоговые выходы 5 %. Каналы раздаются модулям по порядку:
DI/DO по 16 каналов, AI/AO по 8.
"""
from __future__ import annotations

import random

KINDS = ["di", "ai", "motor", "valve", "vfd", "ao"]
WEIGHTS = [35, 20, 20, 15, 5, 5]
SIZES = {"DI": 16, "DO": 16, "AI": 8, "AO": 8}


def make_scheme(n_units: int, seed: int = 1) -> dict:
    rng = random.Random(seed)
    modules, devices, conns = [], [], []
    counters = {k: 0 for k in SIZES}

    def ch(kind: str) -> str:
        i = counters[kind]
        counters[kind] += 1
        m, idx = divmod(i, SIZES[kind])
        mid = f"{kind}{m + 1}"
        if idx == 0:
            base = m * (SIZES[kind] // 8) if kind in ("DI", "DO") else m * SIZES[kind]
            mod = {"id": mid, "kind": kind, "channels": SIZES[kind], "base": base}
            if kind == "AI":
                mod.update(signal="4-20mA", raw_lo=0, raw_hi=27648)
            if kind == "AO":
                mod.update(signal="0-10V", raw_lo=0, raw_hi=27648)
            modules.append(mod)
        return f"{mid}.{idx}"

    def dev(i, cls, **attrs):
        devices.append({"id": i, "class": cls, "tag": i, **attrs})

    def wire(a, b, t="wire", **attrs):
        conns.append({"from": a, "to": b, "type": t, **attrs})

    prefix = {"di": "BG", "ai": "PT", "motor": "M", "valve": "XV", "vfd": "MF", "ao": "YC"}
    for k in range(1, n_units + 1):
        kind = rng.choices(KINDS, WEIGHTS)[0]
        t = f"{prefix[kind]}{k}"
        if kind == "di":
            dev(t, "ProximitySensor")
            wire(t, ch("DI"))
        elif kind == "ai":
            dev(t, "AnalogSensor", signal="4-20mA", range_lo=0.0, range_hi=10.0)
            wire(t, ch("AI"))
        elif kind == "motor":
            dev(f"{t}K", "Relay")
            dev(f"{t}KM", "Contactor", feedback_timeout_ms=2000)
            dev(f"{t}KK", "ThermalRelay")
            dev(t, "Motor")
            wire(ch("DO"), f"{t}K")
            wire(f"{t}K", f"{t}KM", "drives")
            wire(f"{t}KM", f"{t}KK", "drives")
            wire(f"{t}KK", t, "drives")
            wire(f"{t}KM", ch("DI"), "feedback", contact="NO")
            wire(f"{t}KK", ch("DI"), "feedback", contact="NC")
        elif kind == "valve":
            dev(f"{t}Y", "Solenoid")
            dev(t, "Valve", travel_time_ms=10000)
            dev(f"{t}ZO", "LimitSwitch", position="open")
            dev(f"{t}ZC", "LimitSwitch", position="closed")
            wire(ch("DO"), f"{t}Y")
            wire(f"{t}Y", t, "drives")
            wire(t, f"{t}ZO", "drives")
            wire(t, f"{t}ZC", "drives")
            wire(f"{t}ZO", ch("DI"))
            wire(f"{t}ZC", ch("DI"), contact="NC")
        elif kind == "vfd":
            dev(f"{t}U", "VFD", freq_min=0.0, freq_max=50.0)
            dev(t, "Motor")
            wire(ch("DO"), f"{t}U")
            wire(ch("AO"), f"{t}U")
            wire(f"{t}U", t, "drives")
            wire(f"{t}U", ch("DI"), "feedback", contact="NC")
        else:
            dev(t, "AnalogActuator", range_lo=0.0, range_hi=100.0)
            wire(ch("AO"), t)
    return {"scheme": f"synthetic_{n_units}", "title": f"Синтетическая схема, {n_units} ед. оборудования",
            "plc": {"id": "PLC1", "cycle_ms": 20}, "modules": modules, "devices": devices, "connections": conns}
