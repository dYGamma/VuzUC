"""Опыт И4: трудоёмкость переноса данных «схема → код» (гипотеза Г2).

Сравниваются три способа получить одну и ту же программу (слой ввода-вывода и вызовов ФБ;
библиотека ФБ и логика верхнего уровня одинаковы во всех способах и не учитываются):
  РУЧНОЙ     — инженер пишет слой сам: объявления переменных с адресами, экземпляры ФБ, вызовы
               с привязками и параметрами, задачу;
  СИНТЕЗ-Б   — схемы нет в электронном виде: инженер вводит описание схемы (модули, устройства,
               атрибуты, связи), остальное делает синтез;
  СИНТЕЗ-А   — схема выгружается из САПР вместе с перечнем элементов; вручную вводятся только
               наладочные параметры, которых нет на схеме (времена контроля, фильтры, пределы частоты).
Счёт воспроизводим: значения и символы считаются по тексту программы и по описанию схемы.
Время оценивается по модели KLM (Card, Moran, Newell, 1980): T = 1,35 с × M + 0,28 с × K,
где M — число вводимых значений (на каждое — одна мыслительная операция: найти значение на схеме),
K — число нажатий клавиш (непробельные символы и перевод строки). K = 0,28 с — средний
непрофессиональный машинописец (40 слов/мин). Ошибки, исправления и поиск по документации не
учитываются, поэтому оценка — нижняя граница времени для обоих способов.
"""
from __future__ import annotations

import json
import re

from common import RESULTS, scheme_files, write_csv, write_json
from plcsynth.synth import synthesize

T_M, T_K = 1.35, 0.28
COMMISSIONING = {"feedback_timeout_ms", "travel_time_ms", "filter_ms", "freq_min", "freq_max", "star_time_ms",
                 "switch_pause_ms", "reverse_pause_ms", "flash_half_ms", "level_m"}
INFO_ONLY = {"title", "unit", "power_kw", "purpose", "model"}       # справочные атрибуты, в программу не попадают


def transfer_layer(code: str) -> list[str]:
    """Строки слоя ввода-вывода и вызовов: PROGRAM main и CONFIGURATION без комментариев и пустых строк."""
    body = code[code.index("PROGRAM main"):]
    body = re.sub(r"\(\*.*?\*\)", "", body, flags=re.S)
    return [ln.strip() for ln in body.splitlines() if ln.strip()]


def manual_counts(code: str) -> dict:
    values = 0
    for ln in transfer_layer(code):
        if re.match(r"^\w+\s+AT\s+%\S+\s*:\s*\w+;$", ln):
            values += 3                                   # имя, адрес, тип
        elif re.match(r"^\w+\s*:\s*\w+;$", ln):
            values += 2                                   # имя, тип (команда или экземпляр ФБ)
        elif re.match(r"^\w+\s*:=\s*\w+\.\w+;$", ln):
            values += 1                                   # выход блока -> переменная канала
        elif re.match(r"^\w+\s*:=\s*.+[,)];?$", ln):
            values += 1 + (" NOT " in f" {ln} ")          # привязка или значение параметра; инверсия
        elif ln.startswith("TASK"):
            values += 1                                   # период цикла
    lines = transfer_layer(code)
    keys = sum(len(re.sub(r"\s", "", ln)) + 1 for ln in lines)
    return {"values": values, "keys": keys, "lines": len(lines)}


def scheme_counts(data: dict) -> tuple[dict, dict]:
    """Ввод описания схемы (СИНТЕЗ-Б) и только наладочных параметров (СИНТЕЗ-А)."""
    vals: list[str] = []
    comm: list[str] = []
    vals.append(str(data.get("plc", {}).get("cycle_ms", "")))
    for m in data["modules"]:
        # вид сигнала дискретных модулей на программу не влияет и не вводится
        vals += [str(v) for k, v in m.items() if k not in INFO_ONLY and not (k == "signal" and m["kind"] in ("DI", "DO"))]
    for d in data["devices"]:
        for k, v in d.items():
            if k in INFO_ONLY or (k == "tag" and v == d["id"]):      # обозначение вводится один раз
                continue
            vals.append(str(v))
            if k in COMMISSIONING:
                comm.append(str(v))
    for c in data["connections"]:
        vals += [str(v) for v in c.values()]
    comm.append(str(data.get("plc", {}).get("cycle_ms", "")))
    b = {"values": len(vals), "keys": sum(len(v) + 1 for v in vals)}
    a = {"values": len(comm), "keys": sum(len(v) + 1 for v in comm)}
    return b, a


def klm(c: dict) -> float:
    return T_M * c["values"] + T_K * c["keys"]


def run() -> dict:
    rows = []
    for no, path in enumerate(scheme_files(), 1):
        data = json.loads(path.read_text(encoding="utf-8"))
        r = synthesize(path, plcopen=False, check=False)
        man = manual_counts(r.st_code)
        b, a = scheme_counts(data)
        s = r.report["stats"]
        rows.append({
            "scheme_no": no, "scheme": data["scheme"], "channels": s["channels_occupied"],
            "manual_values": man["values"], "manual_keys": man["keys"], "manual_lines": man["lines"],
            "manual_klm_min": round(klm(man) / 60, 1),
            "synth_b_values": b["values"], "synth_b_keys": b["keys"], "synth_b_klm_min": round(klm(b) / 60, 1),
            "synth_a_values": a["values"], "synth_a_keys": a["keys"], "synth_a_klm_min": round(klm(a) / 60, 2),
            "ratio_values_b": round(man["values"] / b["values"], 2),
            "ratio_values_a": round(man["values"] / a["values"], 1),
            "ratio_time_b": round(klm(man) / klm(b), 2), "ratio_time_a": round(klm(man) / klm(a), 1),
        })
    write_csv(RESULTS / "i4_effort.csv", rows)

    def tot(key):
        return sum(r[key] for r in rows)

    man_t = T_M * tot("manual_values") + T_K * tot("manual_keys")
    b_t = T_M * tot("synth_b_values") + T_K * tot("synth_b_keys")
    a_t = T_M * tot("synth_a_values") + T_K * tot("synth_a_keys")
    summary = {
        "model": {"M_s": T_M, "K_s": T_K, "source": "Card, Moran, Newell 1980, KLM"},
        "schemes": len(rows), "channels": tot("channels"),
        "manual": {"values": tot("manual_values"), "keys": tot("manual_keys"), "lines": tot("manual_lines"),
                   "klm_h": round(man_t / 3600, 2)},
        "synth_b": {"values": tot("synth_b_values"), "keys": tot("synth_b_keys"), "klm_h": round(b_t / 3600, 2)},
        "synth_a": {"values": tot("synth_a_values"), "keys": tot("synth_a_keys"), "klm_h": round(a_t / 3600, 3)},
        "ratio_values_b": round(tot("manual_values") / tot("synth_b_values"), 2),
        "ratio_values_a": round(tot("manual_values") / tot("synth_a_values"), 1),
        "ratio_time_b": round(man_t / b_t, 2), "ratio_time_a": round(man_t / a_t, 1),
        "manual_per_channel_s": round(man_t / tot("channels"), 1),
        "synth_b_per_channel_s": round(b_t / tot("channels"), 1),
        "synth_a_per_channel_s": round(a_t / tot("channels"), 1),
    }
    write_json(RESULTS / "i4_summary.json", summary)
    return summary


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
