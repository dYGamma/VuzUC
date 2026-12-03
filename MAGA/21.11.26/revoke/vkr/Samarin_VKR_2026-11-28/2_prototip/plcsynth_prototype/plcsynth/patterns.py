"""Библиотека типовых шаблонов: подграф-образец -> функциональный блок + правила параметризации.

Шаблон p = (H, FB, mu): H — один или несколько вариантов типизированного подграфа-образца,
FB — функциональный блок из fblib, mu — правила, по которым атрибуты схемы становятся
параметрами блока (Param), а каналы — его входами и выходами (IOBinding).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import networkx as nx


class MissingAttribute(Exception):
    """Обязательный атрибут схемы отсутствует (нарушение правила R5)."""

    def __init__(self, element: str, attr: str):
        super().__init__(f"{element}.{attr}")
        self.element = element
        self.attr = attr


_MISSING = object()


@dataclass(frozen=True)
class TNode:
    role: str
    type: str                      # "Channel.DI" ... или класс устройства
    attrs: tuple = ()              # пары (атрибут, значение), которые должны совпасть


@dataclass(frozen=True)
class TEdge:
    src: str
    dst: str
    type: str


@dataclass
class Variant:
    name: str
    nodes: list
    edges: list
    _graph: nx.DiGraph | None = field(default=None, repr=False)

    @property
    def graph(self) -> nx.DiGraph:
        if self._graph is None:
            g = nx.DiGraph()
            for n in self.nodes:
                g.add_node(n.role, type=n.type, req=n.attrs)
            for e in self.edges:
                g.add_edge(e.src, e.dst, type=e.type)
            self._graph = g
        return self._graph


@dataclass
class IOBinding:
    port: str                      # порт ФБ
    role: str                      # роль канала в образце
    direction: str                 # "in": канал -> ФБ, "out": ФБ -> канал
    suffix: str                    # суффикс имени переменной канала
    invert_edge: tuple | None = None   # (src, dst): инвертировать сигнал, если контакт NC
    comment: str = ""


@dataclass
class Param:
    port: str
    iec_type: str                  # TIME (значение в мс) | REAL | INT | BOOL
    fn: Callable[["Ctx"], Any]
    source: str                    # откуда берётся значение (для отчёта и диссертации)


@dataclass
class Command:
    port: str
    iec_type: str
    suffix: str
    comment: str


@dataclass
class Pattern:
    pid: str
    number: int
    title: str
    fb: str
    variants: list
    io: list
    params: list
    commands: list
    status: list
    instance_role: str


class Ctx:
    """Доступ к атрибутам элементов группы по ролям образца (для правил параметризации)."""

    def __init__(self, G: nx.DiGraph, mapping: dict):
        self.G = G
        self.m = mapping

    def node(self, role: str) -> dict:
        return self.G.nodes[self.m[role]]

    def label(self, role: str) -> str:
        return self.node(role).get("label", self.m[role])

    def attr(self, role: str, name: str, default=_MISSING):
        a = self.node(role).get("attrs", {})
        if name in a:
            return a[name]
        if default is _MISSING:
            raise MissingAttribute(self.label(role), name)
        return default

    def module_attr(self, ch_role: str, name: str, default=_MISSING):
        mod = self.G.nodes[self.node(ch_role)["module"]]
        a = mod.get("attrs", {})
        if name in a:
            return a[name]
        if default is _MISSING:
            raise MissingAttribute(mod.get("label", "?"), name)
        return default

    def contact(self, src: str, dst: str) -> str:
        """Тип контакта сигнала: атрибут связи, иначе атрибут устройства-источника, иначе NO."""
        e = self.G.edges[self.m[src], self.m[dst]]
        c = e.get("attrs", {}).get("contact")
        if c is None:
            c = self.node(src).get("attrs", {}).get("contact", "NO")
        return c


def _raw_lo(role: str):
    return lambda c: c.module_attr(role, "raw_lo", 0)


def _raw_hi(role: str):
    return lambda c: c.module_attr(role, "raw_hi", 27648)


def _fault_lo(c: Ctx) -> int:
    lo, hi = c.module_attr("ch", "raw_lo", 0), c.module_attr("ch", "raw_hi", 27648)
    return max(-32768, round(lo - 0.025 * (hi - lo)))        # 3,6 мА


def _fault_hi(c: Ctx) -> int:
    lo, hi = c.module_attr("ch", "raw_lo", 0), c.module_attr("ch", "raw_hi", 27648)
    return min(32767, round(hi + 0.0625 * (hi - lo)))         # 21 мА


_MOTOR_IO = [
    IOBinding("QRun", "cmd", "out", "Q_Run", comment="contactor coil command"),
    IOBinding("RunFb", "fb_run", "in", "I_RunFb", invert_edge=("km", "fb_run"), comment="contactor aux contact"),
    IOBinding("Overload", "fb_ovl", "in", "I_Ovl", invert_edge=("kk", "fb_ovl"), comment="thermal relay contact"),
]
_START_STOP_RESET = [
    Command("CmdStart", "BOOL", "Start", "start command (rising edge)"),
    Command("CmdStop", "BOOL", "Stop", "stop command"),
    Command("CmdReset", "BOOL", "Reset", "alarm reset"),
]

MOTOR_DIRECT = Pattern(
    pid="motor_direct", number=1, title="Двигатель прямого пуска", fb="FB_MotorDirect",
    variants=[
        Variant("с промежуточным реле", [
            TNode("cmd", "Channel.DO"), TNode("k", "Relay"), TNode("km", "Contactor"),
            TNode("kk", "ThermalRelay"), TNode("m", "Motor"),
            TNode("fb_run", "Channel.DI"), TNode("fb_ovl", "Channel.DI")],
            [TEdge("cmd", "k", "wire"), TEdge("k", "km", "drives"), TEdge("km", "kk", "drives"),
             TEdge("kk", "m", "drives"), TEdge("km", "fb_run", "feedback"), TEdge("kk", "fb_ovl", "feedback")]),
        Variant("без промежуточного реле", [
            TNode("cmd", "Channel.DO"), TNode("km", "Contactor"), TNode("kk", "ThermalRelay"),
            TNode("m", "Motor"), TNode("fb_run", "Channel.DI"), TNode("fb_ovl", "Channel.DI")],
            [TEdge("cmd", "km", "wire"), TEdge("km", "kk", "drives"), TEdge("kk", "m", "drives"),
             TEdge("km", "fb_run", "feedback"), TEdge("kk", "fb_ovl", "feedback")]),
    ],
    io=_MOTOR_IO,
    params=[Param("FbTime", "TIME", lambda c: c.attr("km", "feedback_timeout_ms", 2000),
                  "контактор.feedback_timeout_ms, по умолчанию 2000 мс")],
    commands=_START_STOP_RESET,
    status=["Running", "Alarm", "AlarmCode", "State"],
    instance_role="m",
)

VFD = Pattern(
    pid="vfd", number=2, title="Двигатель с частотным преобразователем", fb="FB_VFD",
    variants=[Variant("ПЧ с аварийным контактом", [
        TNode("run", "Channel.DO"), TNode("sp", "Channel.AO"), TNode("vfd", "VFD"),
        TNode("m", "Motor"), TNode("flt", "Channel.DI")],
        [TEdge("run", "vfd", "wire"), TEdge("sp", "vfd", "wire"), TEdge("vfd", "m", "drives"),
         TEdge("vfd", "flt", "feedback")])],
    io=[IOBinding("QRun", "run", "out", "Q_Run", comment="drive run command"),
        IOBinding("SpeedRaw", "sp", "out", "Q_Speed", comment="frequency reference"),
        IOBinding("Fault", "flt", "in", "I_Fault", invert_edge=("vfd", "flt"), comment="drive fault contact")],
    params=[Param("FreqMin", "REAL", lambda c: c.attr("vfd", "freq_min", 0.0), "ПЧ.freq_min, по умолчанию 0 Гц"),
            Param("FreqMax", "REAL", lambda c: c.attr("vfd", "freq_max", 50.0), "ПЧ.freq_max, по умолчанию 50 Гц"),
            Param("RawLo", "INT", _raw_lo("sp"), "AO-модуль.raw_lo, по умолчанию 0"),
            Param("RawHi", "INT", _raw_hi("sp"), "AO-модуль.raw_hi, по умолчанию 27648")],
    commands=[*_START_STOP_RESET, Command("SpeedSp", "REAL", "SpeedSp", "frequency setpoint, Hz")],
    status=["Running", "Alarm"],
    instance_role="m",
)

VALVE = Pattern(
    pid="valve", number=3, title="Клапан с концевыми выключателями", fb="FB_Valve",
    variants=[Variant("соленоид и два концевика", [
        TNode("cmd", "Channel.DO"), TNode("y", "Solenoid"), TNode("v", "Valve"),
        TNode("zo", "LimitSwitch", (("position", "open"),)),
        TNode("zc", "LimitSwitch", (("position", "closed"),)),
        TNode("fo", "Channel.DI"), TNode("fc", "Channel.DI")],
        [TEdge("cmd", "y", "wire"), TEdge("y", "v", "drives"), TEdge("v", "zo", "drives"),
         TEdge("v", "zc", "drives"), TEdge("zo", "fo", "wire"), TEdge("zc", "fc", "wire")])],
    io=[IOBinding("QOpen", "cmd", "out", "Q_Open", comment="solenoid command"),
        IOBinding("FbOpen", "fo", "in", "I_Open", invert_edge=("zo", "fo"), comment="limit switch OPEN"),
        IOBinding("FbClosed", "fc", "in", "I_Closed", invert_edge=("zc", "fc"), comment="limit switch CLOSED")],
    params=[Param("TravelTime", "TIME", lambda c: c.attr("v", "travel_time_ms", 10000),
                  "клапан.travel_time_ms, по умолчанию 10000 мс")],
    commands=[Command("CmdOpen", "BOOL", "Open", "TRUE = open, FALSE = close"),
              Command("CmdReset", "BOOL", "Reset", "alarm reset")],
    status=["IsOpen", "IsClosed", "Alarm", "AlarmCode"],
    instance_role="v",
)

ANALOG_INPUT = Pattern(
    pid="analog_input", number=4, title="Аналоговый датчик 4–20 мА", fb="FB_AnalogInput",
    variants=[Variant("датчик -> AI", [TNode("s", "AnalogSensor"), TNode("ch", "Channel.AI")],
                      [TEdge("s", "ch", "wire")])],
    io=[IOBinding("Raw", "ch", "in", "I_Raw", comment="analog input, raw")],
    params=[Param("RawLo", "INT", _raw_lo("ch"), "AI-модуль.raw_lo, по умолчанию 0"),
            Param("RawHi", "INT", _raw_hi("ch"), "AI-модуль.raw_hi, по умолчанию 27648"),
            Param("EngLo", "REAL", lambda c: c.attr("s", "range_lo"), "датчик.range_lo (обязательно)"),
            Param("EngHi", "REAL", lambda c: c.attr("s", "range_hi"), "датчик.range_hi (обязательно)"),
            Param("RawFaultLo", "INT", _fault_lo, "уровень 3,6 мА по NAMUR NE 43"),
            Param("RawFaultHi", "INT", _fault_hi, "уровень 21 мА по NAMUR NE 43")],
    commands=[],
    status=["Value", "Fault", "Status"],
    instance_role="s",
)

ANALOG_OUTPUT = Pattern(
    pid="analog_output", number=5, title="Аналоговый выход", fb="FB_AnalogOutput",
    variants=[Variant("AO -> исполнитель", [TNode("ch", "Channel.AO"), TNode("a", "AnalogActuator")],
                      [TEdge("ch", "a", "wire")])],
    io=[IOBinding("Raw", "ch", "out", "Q_Raw", comment="analog output, raw")],
    params=[Param("EngLo", "REAL", lambda c: c.attr("a", "range_lo", 0.0), "исполнитель.range_lo, по умолчанию 0"),
            Param("EngHi", "REAL", lambda c: c.attr("a", "range_hi", 100.0),
                  "исполнитель.range_hi, по умолчанию 100"),
            Param("RawLo", "INT", _raw_lo("ch"), "AO-модуль.raw_lo, по умолчанию 0"),
            Param("RawHi", "INT", _raw_hi("ch"), "AO-модуль.raw_hi, по умолчанию 27648")],
    commands=[Command("Setpoint", "REAL", "Sp", "output setpoint, engineering units")],
    status=[],
    instance_role="a",
)

DIGITAL_INPUT = Pattern(
    pid="digital_input", number=6, title="Дискретный датчик", fb="FB_DigitalInput",
    variants=[Variant("датчик -> DI", [TNode("s", "DiscreteSensor"), TNode("ch", "Channel.DI")],
                      [TEdge("s", "ch", "wire")])],
    io=[IOBinding("RawIn", "ch", "in", "I", comment="discrete input")],
    params=[Param("Invert", "BOOL", lambda c: c.contact("s", "ch") == "NC", "контакт NC -> инверсия"),
            Param("FilterTime", "TIME", lambda c: c.attr("s", "filter_ms", 20),
                  "датчик.filter_ms, по умолчанию 20 мс")],
    commands=[],
    status=["Q"],
    instance_role="s",
)

DEFAULT_LIBRARY: list[Pattern] = [MOTOR_DIRECT, VFD, VALVE, ANALOG_INPUT, ANALOG_OUTPUT, DIGITAL_INPUT]
