"""Модельный цикл: модели объекта -> события сценария -> цикл программы ПЛК -> запись журнала."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass
class Event:
    t_ms: int
    action: Callable
    label: str = ""


class Simulation:
    def __init__(self, program, plants: list, cycle_ms: int | None = None):
        self.prog = program
        self.plants = plants
        self.cycle_ms = cycle_ms or program.cycle_ms
        self.events: list[Event] = []
        self.probes: list[tuple[str, Callable]] = []
        self.log: list[dict] = []
        self.marks: list[tuple[float, str]] = []

    # ------------------------------------------------------------ сценарий
    def at(self, t_s: float, action: Callable, label: str = "") -> "Simulation":
        self.events.append(Event(int(round(t_s * 1000)), action, label))
        return self

    def set_var(self, t_s: float, path: str, value, label: str | None = None) -> "Simulation":
        """label=None — подпись по умолчанию, label="" — событие без подписи на диаграмме."""
        text = f"{path} := {value}" if label is None else label
        return self.at(t_s, lambda sim: sim.prog.set(path, value), text)

    def pulse(self, t_s: float, path: str, width_s: float = 0.2, label: str | None = None) -> "Simulation":
        self.set_var(t_s, path, True, f"{path} (импульс)" if label is None else label)
        return self.set_var(t_s + width_s, path, False, "")

    def probe_var(self, path: str, name: str | None = None) -> "Simulation":
        self.probes.append((name or path, lambda sim, p=path: sim.prog.get(p)))
        return self

    def probe(self, name: str, fn: Callable) -> "Simulation":
        self.probes.append((name, fn))
        return self

    # ------------------------------------------------------------ исполнение
    def run(self, duration_s: float) -> list[dict]:
        evs = sorted(self.events, key=lambda e: e.t_ms)
        ei = 0
        t = 0
        end = int(round(duration_s * 1000))
        while t <= end:
            self.prog.rt.now_ms = t
            for p in self.plants:
                p.update(t, self.cycle_ms, self.prog)
            while ei < len(evs) and evs[ei].t_ms <= t:
                evs[ei].action(self)
                if evs[ei].label:
                    self.marks.append((t / 1000.0, evs[ei].label))
                ei += 1
            self.prog.scan()
            row = {"t": t / 1000.0}
            for name, fn in self.probes:
                v = fn(self)
                row[name] = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v
            self.log.append(row)
            t += self.cycle_ms
        return self.log
