"""Временные диаграммы второго этапа опыта И3 (объекты 3–9)."""
from __future__ import annotations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from common import RESULTS  # noqa: E402
from i3_plots import BLUE, GREEN, GREY, INK, RED, _bool_track, _marks, _numbered_events  # noqa: E402


def _line(ax, log, keys, label, colors, styles=None, ylim=None, legend=None):
    t = [r["t"] for r in log]
    for i, k in enumerate(keys):
        ax.plot(t, [r[k] for r in log], color=colors[i], linewidth=1.3 if i == 0 else 1.0,
                linestyle=(styles or ["-"] * len(keys))[i], label=(legend or keys)[i])
    if ylim:
        ax.set_ylim(*ylim)
    ax.set_ylabel(label, rotation=0, ha="right", va="center", fontsize=9)
    ax.grid(True, alpha=0.3)
    if legend:
        ax.legend(loc="upper right", fontsize=7)


def _state(ax, log, key, labels, label="State", color=INK):
    t = [r["t"] for r in log]
    ax.step(t, [r[key] for r in log], where="post", color=color, linewidth=1.4)
    ax.set_yticks(list(range(len(labels))))
    ax.set_yticklabels(labels, fontsize=7)
    ax.set_ylim(-0.4, len(labels) - 0.6)
    ax.set_ylabel(label, rotation=0, ha="right", va="center", fontsize=9)
    ax.grid(True, axis="x", alpha=0.3)


def _figure(log, marks, title, fname, rows, t1=None, height=6.0):
    t1 = t1 or log[-1]["t"]
    log = [r for r in log if r["t"] <= t1]
    fig, axes = plt.subplots(len(rows), 1, figsize=(7.2, height), dpi=150, sharex=True,
                             gridspec_kw={"height_ratios": [h for h, _ in rows]})
    for ax, (_, draw) in zip(axes, rows):
        draw(ax, log)
        _marks(ax, marks, 0, t1)
    axes[-1].set_xlabel("Время, с")
    _numbered_events(fig, axes[0], marks, 0, t1, title)
    fig.tight_layout()
    fig.savefig(RESULTS / fname)
    plt.close(fig)


def plot_all(logs: dict, valve_v1: list) -> None:
    log14, marks14 = logs["С14"]
    for r, r1 in zip(log14, valve_v1):
        r["Alarm_v1"] = r1["Alarm"]
    _figure(log14, marks14, "С14. Смена команды во время хода: FB_Valve версии 1 (ложная авария) и версии 2", "i3_C14_valve_reverse.png", [
                (1.8, lambda ax, lg: _line(ax, lg, ["x"], "положение\nклапана", [BLUE], ylim=(-0.05, 1.05))),
                (1, lambda ax, lg: _bool_track(ax, lg, "QOpen", "QOpen\n(соленоид)")),
                (1, lambda ax, lg: _bool_track(ax, lg, "IsOpen", "IsOpen", GREEN)),
                (1, lambda ax, lg: _bool_track(ax, lg, "IsClosed", "IsClosed", GREEN)),
                (1, lambda ax, lg: _bool_track(ax, lg, "Alarm_v1", "Alarm,\nверсия 1", RED)),
                (1, lambda ax, lg: _bool_track(ax, lg, "Alarm", "Alarm,\nверсия 2", INK)),
            ], height=6.2)
    _figure(*logs["С17"], "С17. Авария ПЧ: команда снята, авария удерживается до сброса", "i3_C17_vfd_fault.png", [
        (2.2, lambda ax, lg: _line(ax, lg, ["freq", "f_ref"], "частота, Гц", [BLUE, GREY], ["-", "--"],
                                   ylim=(-2, 55), legend=["частота ПЧ (модель)", "задание по AO"])),
        (1, lambda ax, lg: _bool_track(ax, lg, "QRun", "QRun\n(пуск ПЧ)")),
        (1, lambda ax, lg: _bool_track(ax, lg, "Running", "Running", GREEN)),
        (1, lambda ax, lg: _bool_track(ax, lg, "Alarm", "Alarm", RED)),
    ], height=5.2)
    _figure(*logs["С21"], "С21. Сигнализаторы уровня: дребезг LSL1 отфильтрован, срабатывание через 500 мс",
            "i3_C21_tank_switches.png", [
                (2.2, lambda ax, lg: _line(ax, lg, ["level", "LT1_Value"], "уровень, м", [BLUE, GREEN], ["-", "--"],
                                           ylim=(0, 5.3), legend=["уровень (модель)", "LT1.Value"])),
                (1, lambda ax, lg: _bool_track(ax, lg, "LSL1_raw", "вход LSL1\n(NC, с дребезгом)", GREY)),
                (1, lambda ax, lg: _bool_track(ax, lg, "LSL1_Q", "LSL1.Q\n(низкий)", RED)),
                (1, lambda ax, lg: _bool_track(ax, lg, "LSH1_Q", "LSH1.Q\n(высокий)", RED)),
            ], height=5.2)
    _figure(*logs["С26"], "С26. Реверс на ходу: снятие «вперёд», пауза 500 мс, включение «назад»",
            "i3_C26_reversing.png", [
                (1, lambda ax, lg: _bool_track(ax, lg, "QFwd", "QFwd")),
                (1, lambda ax, lg: _bool_track(ax, lg, "Ff", "KM1 замкнут\n(«вперёд»)", GREY)),
                (1, lambda ax, lg: _bool_track(ax, lg, "QRev", "QRev", GREEN)),
                (1, lambda ax, lg: _bool_track(ax, lg, "Fr", "KM2 замкнут\n(«назад»)", GREY)),
                (1.6, lambda ax, lg: _state(ax, lg, "State", ["Стоп", "Пуск вп.", "Вперёд", "Пуск наз.", "Назад",
                                                              "Пауза", "Авария"])),
                (1.6, lambda ax, lg: _line(ax, lg, ["speed"], "скорость,\nо.е.", [BLUE], ylim=(-1.1, 1.1))),
            ], t1=8.0, height=6.6)
    _figure(*logs["С28"], "С28. Пуск «звезда — треугольник»: 5 с в «звезде», пауза 50 мс, «треугольник»",
            "i3_C28_star_delta.png", [
                (1, lambda ax, lg: _bool_track(ax, lg, "QLine", "QLine")),
                (1, lambda ax, lg: _bool_track(ax, lg, "QStar", "QStar", GREEN)),
                (1, lambda ax, lg: _bool_track(ax, lg, "Fs", "«звезда»\nзамкнута", GREY)),
                (1, lambda ax, lg: _bool_track(ax, lg, "QDelta", "QDelta", RED)),
                (1.6, lambda ax, lg: _state(ax, lg, "State", ["Стоп", "Звезда", "Пауза", "Пуск Δ", "Работа",
                                                              "Авария"])),
                (1.6, lambda ax, lg: _line(ax, lg, ["speed"], "скорость,\nо.е.", [BLUE], ylim=(-0.05, 1.1))),
            ], t1=9.0, height=6.4)
