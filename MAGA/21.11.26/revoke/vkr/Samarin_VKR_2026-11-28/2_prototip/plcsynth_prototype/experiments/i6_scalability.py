"""Опыт И6: время синтеза в зависимости от размера схемы (синтетические схемы 10…5000 единиц оборудования).

Время ядра синтеза (загрузка и проверка описания, граф, правила, группы, сопоставление, IR, генерация ST)
измеряется отдельно от экспорта PLCopen XML и проверки текста собственным анализатором.
Для каждого размера — медиана из нескольких повторов. Линейная модель t = a + b*N оценивается
методом наименьших квадратов, качество — коэффициентом детерминации R^2.
"""
from __future__ import annotations

import json
import platform
import statistics

import numpy as np

from common import RESULTS, write_csv, write_json
from plcsynth.synth import synthesize
from synthetic import make_scheme

SIZES = [10, 20, 50, 100, 200, 500, 1000, 2000, 5000]
REPEATS = 5
CORE_STAGES = ("load_validate", "build_graph", "normalize", "rules", "groups", "match", "ir", "codegen_st")


def run(sizes=SIZES, repeats=REPEATS) -> dict:
    rows = []
    for n in sizes:
        scheme = make_scheme(n, seed=1)
        core, full, stage_samples = [], [], []
        res = None
        for _ in range(repeats):
            res = synthesize(scheme, plcopen=True, check=True)
            assert res.ok, f"синтез N={n} завершился с ошибками"
            t = res.timings_ms
            core.append(sum(t[s] for s in CORE_STAGES))
            full.append(t["total"])
            stage_samples.append(t)
        st = res.report["stats"]
        vertices = st["devices"] + st["channels_occupied"]
        stages_median = {s: round(statistics.median(x[s] for x in stage_samples), 3) for s in CORE_STAGES}
        rows.append({
            "units": n,
            "devices": st["devices"],
            "channels": st["channels_occupied"],
            "graph_vertices": vertices,
            "edges": len(scheme["connections"]),
            "instances": st["groups_recognized"],
            "coverage": st["channel_coverage"],
            "code_lines": res.st_code.count("\n") + 1,
            "core_ms_median": round(statistics.median(core), 2),
            "core_ms_min": round(min(core), 2),
            "core_ms_max": round(max(core), 2),
            "full_ms_median": round(statistics.median(full), 2),
            **{f"stage_{k}_ms": v for k, v in stages_median.items()},
        })
        print(f"N={n:5d}: ядро {rows[-1]['core_ms_median']:9.1f} мс, полный цикл {rows[-1]['full_ms_median']:9.1f} мс,"
              f" строк кода {rows[-1]['code_lines']}")
    x = np.array([r["units"] for r in rows], dtype=float)
    y = np.array([r["core_ms_median"] for r in rows], dtype=float)
    b, a = np.polyfit(x, y, 1)
    pred = a + b * x
    r2 = 1 - float(np.sum((y - pred) ** 2) / np.sum((y - y.mean()) ** 2))
    yl = np.array([r["code_lines"] for r in rows], dtype=float)
    bl, al = np.polyfit(x, yl, 1)
    r2l = 1 - float(np.sum((yl - (al + bl * x)) ** 2) / np.sum((yl - yl.mean()) ** 2))
    # проверка линейности по наклону в двойном логарифмическом масштабе (для O(N) показатель ~ 1)
    k_log = float(np.polyfit(np.log(x[x >= 100]), np.log(y[x >= 100]), 1)[0])
    write_csv(RESULTS / "i6_scalability.csv", rows)
    summary = {
        "sizes": sizes, "repeats": repeats,
        "fit_core_ms": {"a_ms": round(float(a), 3), "b_ms_per_unit": round(float(b), 5), "r2": round(r2, 5)},
        "loglog_slope_n_ge_100": round(k_log, 3),
        "fit_code_lines": {"a": round(float(al), 2), "b_per_unit": round(float(bl), 3), "r2": round(r2l, 6)},
        "max_units": sizes[-1], "max_core_ms": rows[-1]["core_ms_median"],
        "machine": {"python": platform.python_version(), "processor": platform.processor() or platform.machine(),
                    "system": platform.system()},
    }
    write_json(RESULTS / "i6_summary.json", summary)
    _plot(rows, a, b, r2)
    return summary


def _plot(rows, a, b, r2) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    x = [r["units"] for r in rows]
    y = [r["core_ms_median"] for r in rows]
    lo = [r["core_ms_median"] - r["core_ms_min"] for r in rows]
    hi = [r["core_ms_max"] - r["core_ms_median"] for r in rows]
    fig, ax = plt.subplots(figsize=(7.2, 4.2), dpi=150)
    ax.errorbar(x, y, yerr=[lo, hi], fmt="o", color="#1f4e79", capsize=3, label="медиана, разброс 5 повторов")
    xs = np.linspace(0, max(x), 200)
    ax.plot(xs, a + b * xs, "--", color="#c0504d", linewidth=1.2,
            label=f"t = {a:.1f} + {b:.3f}·N мс,  R² = {r2:.4f}")
    ax.set_xlabel("Число единиц оборудования в схеме N")
    ax.set_ylabel("Время синтеза, мс")
    ax.set_title("Время синтеза растёт линейно с размером схемы")
    ax.grid(True, alpha=0.3)
    ax.legend(loc="upper left", fontsize=9)
    fig.tight_layout()
    fig.savefig(RESULTS / "i6_scalability.png")
    plt.close(fig)


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
