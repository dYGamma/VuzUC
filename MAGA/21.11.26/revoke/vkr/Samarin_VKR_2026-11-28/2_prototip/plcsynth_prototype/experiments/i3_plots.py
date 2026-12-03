"""Временные диаграммы опыта И3."""
from __future__ import annotations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from common import RESULTS  # noqa: E402

INK = "#1f2937"
BLUE = "#1f4e79"
RED = "#c0504d"
GREEN = "#2e7d32"
GREY = "#8c8c8c"


def _marks(ax, marks, t0, t1):
    for t, label in marks:
        if t0 <= t <= t1 and label:
            ax.axvline(t, color=GREY, linewidth=0.8, linestyle=":")


def _numbered_events(fig, top_ax, marks, t0, t1, title):
    """Номера событий над верхней осью и их расшифровка под заголовком."""
    import textwrap
    items = [(t, label) for t, label in marks if label and t0 <= t <= t1]
    for k, (t, _label) in enumerate(items, 1):
        top_ax.annotate(str(k), xy=(t, 1.0), xycoords=("data", "axes fraction"), xytext=(0, 3),
                        textcoords="offset points", ha="center", va="bottom", fontsize=8, color=INK,
                        fontweight="bold")
    nb = " "
    legend = "; ".join(f"{k}{nb}—{nb}{label}" for k, (_t, label) in enumerate(items, 1))
    text = title + ("\n" + "\n".join(textwrap.wrap("События: " + legend, 92)) if legend else "")
    fig.suptitle(text, fontsize=9.5, x=0.02, ha="left", linespacing=1.4)


def _bool_track(ax, log, key, label, color=BLUE):
    t = [r["t"] for r in log]
    v = [1 if r[key] else 0 for r in log]
    ax.step(t, v, where="post", color=color, linewidth=1.4)
    ax.set_ylim(-0.25, 1.35)
    ax.set_yticks([0, 1])
    ax.set_ylabel(label, rotation=0, ha="right", va="center", fontsize=9)
    ax.grid(True, axis="x", alpha=0.3)


def motor_figure(log, marks, title, fname, t1):
    log = [r for r in log if r["t"] <= t1]
    fig, axes = plt.subplots(6, 1, figsize=(7.2, 6.4), dpi=150, sharex=True,
                             gridspec_kw={"height_ratios": [1, 1, 1, 1.6, 1.2, 1.6]})
    _bool_track(axes[0], log, "QRun", "QRun\n(катушка)")
    _bool_track(axes[1], log, "RunFb", "RunFb\n(блок-контакт)")
    _bool_track(axes[2], log, "OvlOk", "тепловое реле\n(NC, 1 = норма)")
    t = [r["t"] for r in log]
    axes[3].step(t, [r["State"] for r in log], where="post", color=INK, linewidth=1.4)
    axes[3].set_yticks([0, 1, 2, 3])
    axes[3].set_yticklabels(["Стоп", "Пуск", "Работа", "Авария"], fontsize=8)
    axes[3].set_ylim(-0.4, 3.4)
    axes[3].set_ylabel("State", rotation=0, ha="right", va="center", fontsize=9)
    axes[3].grid(True, axis="x", alpha=0.3)
    axes[4].step(t, [r["AlarmCode"] for r in log], where="post", color=RED, linewidth=1.4)
    axes[4].set_yticks([0, 1, 2, 3])
    axes[4].set_ylim(-0.4, 3.4)
    axes[4].set_ylabel("AlarmCode", rotation=0, ha="right", va="center", fontsize=9)
    axes[4].grid(True, axis="x", alpha=0.3)
    axes[5].plot(t, [r["speed"] for r in log], color=GREEN, linewidth=1.4)
    axes[5].set_ylim(-0.05, 1.1)
    axes[5].set_ylabel("скорость\nдвигателя, о.е.", rotation=0, ha="right", va="center", fontsize=9)
    axes[5].grid(True, alpha=0.3)
    axes[5].set_xlabel("Время, с")
    for ax in axes:
        _marks(ax, marks, 0, t1)
    _numbered_events(fig, axes[0], marks, 0, t1, title)
    fig.tight_layout()
    fig.savefig(RESULTS / fname)
    plt.close(fig)


def pump_figure(log, marks, title, fname, t0=0.0, t1=None):
    t1 = t1 or log[-1]["t"]
    log = [r for r in log if t0 <= r["t"] <= t1]
    t = [r["t"] for r in log]
    fig, axes = plt.subplots(5, 1, figsize=(7.2, 6.2), dpi=150, sharex=True,
                             gridspec_kw={"height_ratios": [2.6, 1, 1, 1, 1]})
    ax = axes[0]
    ax.plot(t, [r["level"] for r in log], color=BLUE, linewidth=1.4, label="уровень в резервуаре (модель)")
    ax.plot(t, [r["LT1_Value"] for r in log], color=GREEN, linewidth=1.0, linestyle="--",
            label="LT1.Value (в программе)")
    for y, txt in ((1.8, "LSH1 = 1,8 м"), (1.6, "LevelHigh = 1,6 м"), (0.4, "LevelLow = 0,4 м")):
        ax.axhline(y, color=RED if y < 1.7 else GREY, linewidth=0.8, linestyle=":")
        ax.text(t[0], y + 0.02, txt, fontsize=7, color=RED if y < 1.7 else GREY, va="bottom")
    ax.set_ylabel("уровень, м", fontsize=9)
    ax.set_ylim(0, 2.3)
    ax.grid(True, alpha=0.3)
    ax.legend(loc="lower right", fontsize=7.5)
    _bool_track(axes[1], log, "M1_Q", "М1 (основной)")
    _bool_track(axes[2], log, "M2_Q", "М2 (резервный)", color=GREEN)
    _bool_track(axes[3], log, "LSH1", "LSH1\n(поплавок)", color=GREY)
    axes[4].step(t, [r["LT1_Status"] for r in log], where="post", color=RED, linewidth=1.4, label="LT1.Status")
    axes[4].step(t, [r["M1_AlarmCode"] for r in log], where="post", color=INK, linewidth=1.0, linestyle="--",
                 label="M1.AlarmCode")
    axes[4].set_ylim(-0.3, 3.3)
    axes[4].set_yticks([0, 1, 2, 3])
    axes[4].set_ylabel("коды", rotation=0, ha="right", va="center", fontsize=9)
    axes[4].legend(loc="upper left", fontsize=7)
    axes[4].grid(True, axis="x", alpha=0.3)
    axes[4].set_xlabel("Время, с")
    for a in axes:
        _marks(a, marks, t0, t1)
    _numbered_events(fig, axes[0], marks, t0, t1, title)
    fig.tight_layout()
    fig.savefig(RESULTS / fname)
    plt.close(fig)


def plot_all(logs: dict) -> None:
    motor_figure(*logs["С2"], "С2. Нет подтверждения пуска: авария через FbTime = 2 с", "i3_C2_no_feedback.png", 3.5)
    motor_figure(*logs["С5"], "С4–С5. Тепловое реле, отклонённый и успешный сброс, повторный пуск",
                 "i3_C5_overload_reset.png", 11.0)
    pump_figure(*logs["С8"], "С8. Отказ основного насоса: резервный включается автоматически",
                "i3_C8_failover.png")
    pump_figure(*logs["С9"], "С9. Обрыв линии датчика уровня: авария и резервная откачка по поплавку LSH1",
                "i3_C9_wire_break.png", 300.0, 900.0)
