"""Расширение библиотеки шаблонов: реверсивный двигатель, пуск «звезда — треугольник», сигнальная лампа.

Опыт «проверка расширения библиотеки» (план исследования, схема 8): новый тип оборудования
добавляется описанием образца и файлом ФБ (fblib/), алгоритм синтеза при этом не меняется.
Модули ядра (model, graph, rules, matcher, ir, synth, codegen_*) этим файлом не затрагиваются.

Топологически симметричные элементы (контакторы «вперёд» и «назад», «звезда» и «треугольник»)
различаются атрибутом роли role — по одной топологии их не различить.
"""
from __future__ import annotations

from .patterns import (DEFAULT_LIBRARY, Command, IOBinding, Param, Pattern, TEdge, TNode, Variant,
                       _START_STOP_RESET)

REVERSING = Pattern(
    pid="motor_reversing", number=7, title="Реверсивный двигатель", fb="FB_MotorReversing",
    variants=[Variant("два контактора, общее тепловое реле", [
        TNode("cmd_f", "Channel.DO"), TNode("cmd_r", "Channel.DO"),
        TNode("kmf", "Contactor", (("role", "forward"),)), TNode("kmr", "Contactor", (("role", "reverse"),)),
        TNode("kk", "ThermalRelay"), TNode("m", "Motor"),
        TNode("fb_f", "Channel.DI"), TNode("fb_r", "Channel.DI"), TNode("fb_ovl", "Channel.DI")],
        [TEdge("cmd_f", "kmf", "wire"), TEdge("cmd_r", "kmr", "wire"),
         TEdge("kmf", "kk", "drives"), TEdge("kmr", "kk", "drives"), TEdge("kk", "m", "drives"),
         TEdge("kmf", "fb_f", "feedback"), TEdge("kmr", "fb_r", "feedback"), TEdge("kk", "fb_ovl", "feedback")])],
    io=[IOBinding("QFwd", "cmd_f", "out", "Q_Fwd", comment="forward contactor coil"),
        IOBinding("QRev", "cmd_r", "out", "Q_Rev", comment="reverse contactor coil"),
        IOBinding("FbFwd", "fb_f", "in", "I_FbFwd", invert_edge=("kmf", "fb_f"), comment="forward aux contact"),
        IOBinding("FbRev", "fb_r", "in", "I_FbRev", invert_edge=("kmr", "fb_r"), comment="reverse aux contact"),
        IOBinding("Overload", "fb_ovl", "in", "I_Ovl", invert_edge=("kk", "fb_ovl"), comment="thermal relay contact")],
    params=[Param("FbTime", "TIME", lambda c: c.attr("kmf", "feedback_timeout_ms", 2000),
                  "контактор «вперёд».feedback_timeout_ms, по умолчанию 2000 мс"),
            Param("PauseTime", "TIME", lambda c: c.attr("m", "reverse_pause_ms", 500),
                  "двигатель.reverse_pause_ms, по умолчанию 500 мс")],
    commands=[Command("CmdFwd", "BOOL", "Fwd", "start forward (rising edge)"),
              Command("CmdRev", "BOOL", "Rev", "start reverse (rising edge)"),
              Command("CmdStop", "BOOL", "Stop", "stop command"),
              Command("CmdReset", "BOOL", "Reset", "alarm reset")],
    status=["Running", "Direction", "Alarm", "AlarmCode", "State"],
    instance_role="m",
)

STAR_DELTA = Pattern(
    pid="star_delta", number=8, title="Пуск «звезда — треугольник»", fb="FB_StarDelta",
    variants=[Variant("линейный, «звезда», «треугольник», тепловое реле", [
        TNode("cmd_l", "Channel.DO"), TNode("cmd_s", "Channel.DO"), TNode("cmd_d", "Channel.DO"),
        TNode("kml", "Contactor", (("role", "line"),)), TNode("kms", "Contactor", (("role", "star"),)),
        TNode("kmd", "Contactor", (("role", "delta"),)), TNode("kk", "ThermalRelay"), TNode("m", "Motor"),
        TNode("fb_l", "Channel.DI"), TNode("fb_s", "Channel.DI"), TNode("fb_d", "Channel.DI"),
        TNode("fb_ovl", "Channel.DI")],
        [TEdge("cmd_l", "kml", "wire"), TEdge("cmd_s", "kms", "wire"), TEdge("cmd_d", "kmd", "wire"),
         TEdge("kml", "kk", "drives"), TEdge("kk", "m", "drives"), TEdge("kms", "m", "drives"),
         TEdge("kmd", "m", "drives"),
         TEdge("kml", "fb_l", "feedback"), TEdge("kms", "fb_s", "feedback"), TEdge("kmd", "fb_d", "feedback"),
         TEdge("kk", "fb_ovl", "feedback")])],
    io=[IOBinding("QLine", "cmd_l", "out", "Q_Line", comment="line contactor coil"),
        IOBinding("QStar", "cmd_s", "out", "Q_Star", comment="star contactor coil"),
        IOBinding("QDelta", "cmd_d", "out", "Q_Delta", comment="delta contactor coil"),
        IOBinding("FbLine", "fb_l", "in", "I_FbLine", invert_edge=("kml", "fb_l"), comment="line aux contact"),
        IOBinding("FbStar", "fb_s", "in", "I_FbStar", invert_edge=("kms", "fb_s"), comment="star aux contact"),
        IOBinding("FbDelta", "fb_d", "in", "I_FbDelta", invert_edge=("kmd", "fb_d"), comment="delta aux contact"),
        IOBinding("Overload", "fb_ovl", "in", "I_Ovl", invert_edge=("kk", "fb_ovl"), comment="thermal relay contact")],
    params=[Param("StarTime", "TIME", lambda c: c.attr("m", "star_time_ms", 5000),
                  "двигатель.star_time_ms, по умолчанию 5000 мс"),
            Param("SwitchPause", "TIME", lambda c: c.attr("m", "switch_pause_ms", 50),
                  "двигатель.switch_pause_ms, по умолчанию 50 мс"),
            Param("FbTime", "TIME", lambda c: c.attr("kml", "feedback_timeout_ms", 1000),
                  "линейный контактор.feedback_timeout_ms, по умолчанию 1000 мс")],
    commands=_START_STOP_RESET,
    status=["Running", "Alarm", "AlarmCode", "State"],
    instance_role="m",
)

LAMP = Pattern(
    pid="lamp", number=9, title="Сигнальная лампа", fb="FB_Lamp",
    variants=[Variant("DO -> лампа", [TNode("ch", "Channel.DO"), TNode("l", "Lamp")], [TEdge("ch", "l", "wire")])],
    io=[IOBinding("Q", "ch", "out", "Q", comment="lamp output")],
    params=[Param("HalfPeriod", "TIME", lambda c: c.attr("l", "flash_half_ms", 500),
                  "лампа.flash_half_ms, по умолчанию 500 мс")],
    commands=[Command("Cmd", "BOOL", "On", "lamp on"),
              Command("Flash", "BOOL", "Flash", "TRUE = flashing")],
    status=[],
    instance_role="l",
)

EXTENSION: list[Pattern] = [REVERSING, STAR_DELTA, LAMP]
EXTENDED_LIBRARY: list[Pattern] = [*DEFAULT_LIBRARY, *EXTENSION]
