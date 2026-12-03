"""Опыт И5: обнаружение ошибок схемы (гипотеза Г2).

В исправные схемы 1–12 по одной вносятся типовые ошибки проектирования (мутации) всех мест,
где ошибка данного вида возможна. Для каждой мутации выполняется синтез, и результат сравнивается
с синтезом исходной схемы:
  fatal        — синтез остановлен с диагностикой S1–S4;
  error        — нарушение правил R1–R5, группа исключена из синтеза;
  unrecognized — новых ошибок нет, но группа перестала распознаваться и попала в отчёт;
  silent       — программа построена без новых сообщений (ошибка не обнаружена).
Обнаруженной считается мутация с исходом fatal, error или unrecognized.
Доля обнаруженных — с 95-процентным доверительным интервалом Клоппера — Пирсона.

Отдельно (для сравнения с ручным переносом) в тексты сгенерированных программ вносятся опечатки
адреса (адрес переменной заменяется соседним адресом того же вида) и проверяется, найдёт ли их
анализатор ST: ручная ошибка адреса синтаксически допустима.
"""
from __future__ import annotations

import copy
import json
import re

from scipy.stats import beta

from common import RESULTS, scheme_files, write_csv, write_json
from plcsynth.model import is_subclass
from plcsynth.st.interp import compile_check
from plcsynth.synth import synthesize

CLASSES = {
    "E1": "неверный вид или направление сигнала",
    "E2": "дубль адреса: два устройства на канале или пересечение адресов модулей",
    "E3": "обрыв связи",
    "E4": "не задан обязательный атрибут",
    "E5": "перепутан тип контакта NO/NC",
    "E6": "перепутаны каналы одного вида",
    "E7": "номер канала за пределами модуля",
    "E8": "опечатка в классе устройства",
    "E9": "повтор идентификатора устройства",
}


def cp_interval(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    lo = 0.0 if k == 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return lo, hi


def chan(ref: str, mods: dict):
    mid, _, idx = ref.rpartition(".")
    if mid in mods and idx.isdigit():
        return mid, int(idx)
    return None


def mutants(data: dict):
    """Порождает (класс, описание, изменённая схема) для всех применимых мест."""
    mods = {m["id"]: m for m in data["modules"]}
    devs = {d["id"]: d for d in data["devices"]}
    conns = data["connections"]
    occupied = {c[e] for c in conns for e in ("from", "to") if chan(c[e], mods)}

    def free(kind):
        for m in data["modules"]:
            if m["kind"] == kind:
                for i in range(m["channels"]):
                    if f"{m['id']}.{i}" not in occupied:
                        return f"{m['id']}.{i}"
        return None

    def occ(kind, exclude):
        return [r for r in sorted(occupied) if mods[chan(r, mods)[0]]["kind"] == kind and r != exclude]

    def cls(dev_id, base):
        return dev_id in devs and is_subclass(devs[dev_id]["class"], base)

    def to_kind(c):
        ch = chan(c["to"], mods)
        return mods[ch[0]]["kind"] if ch else None

    def from_kind(c):
        ch = chan(c["from"], mods)
        return mods[ch[0]]["kind"] if ch else None

    def mut(fn):
        d = copy.deepcopy(data)
        fn(d)
        return d

    dsens = [i for i, c in enumerate(conns) if c["type"] == "wire" and cls(c["from"], "DiscreteSensor")
             and to_kind(c) == "DI"]
    asens = [i for i, c in enumerate(conns) if c["type"] == "wire" and cls(c["from"], "AnalogSensor")
             and to_kind(c) == "AI"]

    # E1 — вид и направление сигнала
    for i in dsens:
        c = conns[i]
        if (f := free("DO")):
            yield "E1", f"{c['from']}: дискретный датчик на выход {f}", mut(lambda d, i=i, f=f: d["connections"][i].update(to=f))
        if (f := free("AI")):
            yield "E1", f"{c['from']}: дискретный датчик на аналоговый вход {f}", mut(lambda d, i=i, f=f: d["connections"][i].update(to=f))
        yield "E1", f"{c['from']}: направление связи обращено", mut(
            lambda d, i=i, c=c: d["connections"][i].update({"from": c["to"], "to": c["from"]}))
    for i in asens:
        c = conns[i]
        if (f := free("DI")):
            yield "E1", f"{c['from']}: аналоговый датчик на дискретный вход {f}", mut(lambda d, i=i, f=f: d["connections"][i].update(to=f))
        yield "E1", f"{c['from']}: сигнал 0–10 В на входе 4–20 мА", mut(
            lambda d, s=c["from"]: next(x for x in d["devices"] if x["id"] == s).update(signal="0-10V"))
    for i, c in enumerate(conns):
        if c["type"] == "feedback":
            yield "E1", f"{c['from']} -> {c['to']}: обратная связь заведена как сигнал датчика", mut(
                lambda d, i=i: d["connections"][i].update(type="wire"))
        if from_kind(c) == "DO":
            yield "E1", f"{c['from']} -> {c['to']}: выход соединён связью drives", mut(
                lambda d, i=i: d["connections"][i].update(type="drives"))
        if from_kind(c) == "AO" and (f := free("DO")):
            yield "E1", f"{c['to']}: аналоговое задание с дискретного выхода {f}", mut(
                lambda d, i=i, f=f: d["connections"][i].update({"from": f}))

    # E2 — дубль адреса
    for i in dsens + asens:
        c = conns[i]
        kind = to_kind(c)
        others = occ(kind, c["to"])
        if others:
            o = others[0]
            yield "E2", f"{c['from']}: подключён к занятому каналу {o}", mut(lambda d, i=i, o=o: d["connections"][i].update(to=o))
    for a in data["modules"]:
        for b in data["modules"]:
            if a is b or a["kind"] != b["kind"]:
                continue
            for nb in sorted({a.get("base", 0), a.get("base", 0) + 1}):
                span_a = range(a.get("base", 0), a.get("base", 0) + ((a["channels"] + 7) // 8 if a["kind"] in ("DI", "DO") else a["channels"]))
                if nb in span_a and nb != b.get("base", 0):
                    yield "E2", f"модуль {b['id']}: начальный адрес {nb} пересекается с {a['id']}", mut(
                        lambda d, bid=b["id"], nb=nb: next(x for x in d["modules"] if x["id"] == bid).update(base=nb))

    # E3 — обрыв связи (третий элемент описания — устройства на концах связи, для разбора по группам)
    for i, c in enumerate(conns):
        ends = "|".join(e for e in (c["from"], c["to"]) if e in devs)
        yield "E3", f"удалена связь {c['from']} -> {c['to']}#{ends}", mut(lambda d, i=i: d["connections"].pop(i))

    # E4 — обязательный атрибут
    for d0 in data["devices"]:
        if is_subclass(d0["class"], "AnalogSensor"):
            for a in ("range_lo", "range_hi"):
                if a in d0:
                    yield "E4", f"{d0['id']}: не задан {a}", mut(
                        lambda d, s=d0["id"], a=a: next(x for x in d["devices"] if x["id"] == s).pop(a))

    # E5 — тип контакта
    for i, c in enumerate(conns):
        if "contact" in c:
            yield "E5", f"{c['from']} -> {c['to']}: контакт {c['contact']} заменён", mut(
                lambda d, i=i, c=c: d["connections"][i].update(contact="NC" if c["contact"] == "NO" else "NO"))
    for d0 in data["devices"]:
        if "contact" in d0:
            yield "E5", f"{d0['id']}: контакт {d0['contact']} заменён", mut(
                lambda d, s=d0["id"], c=d0["contact"]: next(x for x in d["devices"] if x["id"] == s).update(
                    contact="NC" if c == "NO" else "NO"))

    # E6 — перепутаны каналы одного вида (соседние пары)
    for group in (dsens, asens):
        for i, j in zip(group, group[1:]):
            a, b = conns[i], conns[j]
            yield "E6", f"перепутаны каналы {a['from']} и {b['from']}", mut(
                lambda d, i=i, j=j, a=a, b=b: (d["connections"][i].update(to=b["to"]), d["connections"][j].update(to=a["to"])))

    # E7 — номер канала за пределами модуля
    for i, c in enumerate(conns):
        for e in ("from", "to"):
            ch = chan(c[e], mods)
            if ch:
                bad = f"{ch[0]}.{mods[ch[0]]['channels']}"
                yield "E7", f"{c[e]} заменён на {bad}", mut(lambda d, i=i, e=e, bad=bad: d["connections"][i].update({e: bad}))

    # E8 — опечатка в классе
    for d0 in data["devices"]:
        yield "E8", f"{d0['id']}: класс {d0['class']} с опечаткой", mut(
            lambda d, s=d0["id"], k=d0["class"]: next(x for x in d["devices"] if x["id"] == s).update({"class": k[:-1] + k[-1].upper() + "x"}))

    # E9 — повтор идентификатора
    for d0 in data["devices"]:
        yield "E9", f"{d0['id']}: устройство описано дважды", mut(lambda d, d0=d0: d["devices"].append(copy.deepcopy(d0)))


def outcome(r, base_unrec: set) -> str:
    if not r.report or r.report.get("ok") is False and "stats" not in r.report:
        return "fatal"
    if any(d.level == "fatal" for d in r.diagnostics):
        return "fatal"
    if any(d.level == "error" for d in r.diagnostics):
        return "error"
    unrec = {frozenset(u["devices"]) for u in r.report["unrecognized"]}
    if unrec != base_unrec:
        return "unrecognized"
    return "silent"


def manual_address_typos() -> dict:
    """Опечатки адреса в тексте программы (ручной перенос): найдёт ли их анализатор ST."""
    rows = []
    for path in scheme_files():
        r = synthesize(path, plcopen=False, check=False)
        code = r.st_code
        decls = re.findall(r"^(\s*\w+\s+AT\s+)(%[IQ][XW][\d.]+)", code, flags=re.M)
        for prefix, addr in decls:
            if "X" in addr[:3]:
                byte, bit = map(int, addr[3:].split("."))
                new = f"{addr[:3]}{byte + (bit + 1) // 8}.{(bit + 1) % 8}"
            else:
                new = f"{addr[:3]}{int(addr[3:]) + 1}"
            mutated = code.replace(prefix + addr, prefix + new, 1)
            errs = sum(d.level == "error" for d in compile_check(mutated))
            rows.append({"scheme": r.report["scheme"], "address": addr, "typo": new, "check_errors": errs})
    n, k = len(rows), sum(r["check_errors"] > 0 for r in rows)
    lo, hi = cp_interval(k, n)
    write_csv(RESULTS / "i5_manual_typos.csv", rows)
    return {"n": n, "detected": k, "rate": round(k / n, 4), "ci95": [round(lo, 4), round(hi, 4)]}


def run_library(library=None, tag: str = "") -> tuple[list, dict]:
    rows = []
    for path in scheme_files():
        data = json.loads(path.read_text(encoding="utf-8"))
        base = synthesize(copy.deepcopy(data), plcopen=False, check=False, library=library)
        assert base.ok and not any(d.level in ("fatal", "error") for d in base.diagnostics), path
        base_unrec = {frozenset(u["devices"]) for u in base.report["unrecognized"]}
        unrec_devs = set().union(*base_unrec) if base_unrec else set()
        for cls_, desc, md in mutants(data):
            desc, _, ends = desc.partition("#")
            r = synthesize(md, plcopen=False, check=False, library=library)
            res = outcome(r, base_unrec)
            codes = sorted({d.code for d in r.diagnostics if d.level in ("fatal", "error")})
            in_unrec = bool(ends) and all(e in unrec_devs for e in ends.split("|"))
            rows.append({"scheme": data["scheme"], "class": cls_, "mutation": desc, "outcome": res,
                         "codes": ",".join(codes), "in_group_without_pattern": in_unrec})
    write_csv(RESULTS / f"i5_mutants{tag}.csv", rows)
    return rows


def run() -> dict:
    rows = run_library()
    from plcsynth.patterns_ext import EXTENDED_LIBRARY
    rows_ext = run_library(EXTENDED_LIBRARY, "_ext")
    by_class = {}
    for c, title in CLASSES.items():
        rs = [r for r in rows if r["class"] == c]
        n = len(rs)
        k = sum(r["outcome"] != "silent" for r in rs)
        lo, hi = cp_interval(k, n) if n else (0.0, 1.0)
        by_class[c] = {
            "title": title, "n": n, "detected": k, "rate": round(k / n, 4) if n else None,
            "ci95": [round(lo, 4), round(hi, 4)],
            "outcomes": {o: sum(r["outcome"] == o for r in rs) for o in ("fatal", "error", "unrecognized", "silent")},
            "codes": sorted({x for r in rs for x in r["codes"].split(",") if x}),
        }
    det = [c for c in ("E1", "E2", "E3", "E4", "E7", "E8", "E9")]
    n_det = sum(by_class[c]["n"] for c in det)
    k_det = sum(by_class[c]["detected"] for c in det)
    lo, hi = cp_interval(k_det, n_det)
    e3 = [r for r in rows if r["class"] == "E3"]
    e3_rec = [r for r in e3 if not r["in_group_without_pattern"]]
    e3_unrec = [r for r in e3 if r["in_group_without_pattern"]]
    e3x = [r for r in rows_ext if r["class"] == "E3"]

    def share(rs):
        n, k = len(rs), sum(r["outcome"] != "silent" for r in rs)
        lo, hi = cp_interval(k, n) if n else (0.0, 1.0)
        return {"n": n, "detected": k, "rate": round(k / n, 4) if n else None, "ci95": [round(lo, 4), round(hi, 4)]}

    summary = {
        "mutants": len(rows), "schemes": len(scheme_files()), "by_class": by_class,
        "e3_split": {"recognized_groups": share(e3_rec), "groups_without_pattern": share(e3_unrec),
                     "extended_library": {**share(e3x), "silent": sorted({r["scheme"] + ": " + r["mutation"]
                                                                          for r in e3x if r["outcome"] == "silent"})}},
        "extended_library_all": {c: share([r for r in rows_ext if r["class"] == c]) for c in CLASSES},
        "structural_classes": {"classes": det, "n": n_det, "detected": k_det, "rate": round(k_det / n_det, 4),
                               "ci95": [round(lo, 4), round(hi, 4)]},
        "plan_classes_E1_E3": {
            "n": sum(by_class[c]["n"] for c in ("E1", "E2", "E3")),
            "detected": sum(by_class[c]["detected"] for c in ("E1", "E2", "E3")),
        },
        "manual_address_typos": manual_address_typos(),
    }
    p = summary["plan_classes_E1_E3"]
    lo, hi = cp_interval(p["detected"], p["n"])
    p["rate"], p["ci95"] = round(p["detected"] / p["n"], 4), [round(lo, 4), round(hi, 4)]
    write_json(RESULTS / "i5_summary.json", summary)
    return summary


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
