"""Опыт «расширение библиотеки» (план исследования, схема 8; дополнение к И2).

К шести шаблонам первой версии добавляются три (plcsynth/patterns_ext.py): реверсивный двигатель,
пуск «звезда — треугольник», сигнальная лампа, и три ФБ (fblib/FB_MotorReversing.st, FB_StarDelta.st,
FB_Lamp.st). Проверяется:
  1) модули ядра не изменились (контрольные суммы до и после добавления шаблонов);
  2) покрытие схем 1–12 расширенной библиотекой;
  3) корректность новых экземпляров относительно эталона reference/expected_ext.json;
  4) отсутствие регрессии: всё, что распознавалось базовой библиотекой, синтезируется так же.
"""
from __future__ import annotations

import hashlib
import json

from lxml import etree

from common import REFERENCE, RESULTS, ROOT, scheme_files, write_csv, write_json
from plcsynth.patterns_ext import EXTENDED_LIBRARY, EXTENSION
from plcsynth.st.interp import compile_check
from plcsynth.synth import synthesize

CORE = ["graph.py", "rules.py", "matcher.py", "ir.py", "synth.py", "codegen_st.py", "codegen_plcopen.py",
        "patterns.py", "model.py"]


def sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def facts(r):
    rep = r.report
    io = {(io["address"], i["name"], io["port"], io["invert"]) for i in rep["instances"] for io in i["io"]}
    inst = {i["name"]: i["fb"] for i in rep["instances"]}
    params = {f"{i['name']}.{p}": v["literal"] for i in rep["instances"] for p, v in i["params"].items()}
    unrec = sorted({v.address for u in r.ir.unrecognized for v in r.ir.io_vars if v.name in u.variables})
    return io, inst, params, unrec


def run() -> dict:
    before = {}
    for line in (RESULTS / "core_hashes_before_extension.txt").read_text().splitlines():
        h, p = line.split()
        before[p.split("/")[-1]] = h
    core = {f: {"before": before.get(f), "after": sha(ROOT / "plcsynth" / f)} for f in CORE}
    core_unchanged = all(v["before"] == v["after"] for v in core.values())

    base_exp = json.loads(REFERENCE.read_text(encoding="utf-8"))
    ext_exp = json.loads((REFERENCE.parent / "expected_ext.json").read_text(encoding="utf-8"))
    out = RESULTS / "generated_ext"
    out.mkdir(exist_ok=True)
    rows = []
    for no, path in enumerate(scheme_files(), 1):
        rb = synthesize(path)
        re_ = synthesize(path, library=EXTENDED_LIBRARY)
        name = re_.report["scheme"]
        b, e = base_exp[name], ext_exp.get(name, {})
        exp_io = {tuple(x) for x in b["io"]} | {tuple(x) for x in e.get("io", [])}
        exp_inst = {**b["instances"], **e.get("instances", {})}
        exp_params = {**b["params"], **e.get("params", {})}
        exp_unrec = sorted(e["unrecognized_channels"] if "unrecognized_channels" in e else b["unrecognized_channels"])
        io, inst, params, unrec = facts(re_)
        bio, binst, bparams, _ = facts(rb)
        tp = len(io & exp_io)
        diags = compile_check(re_.st_code)
        try:
            etree.fromstring(re_.plcopen_xml.encode("utf-8"))
            xml_ok = True
        except etree.XMLSyntaxError:
            xml_ok = False
        s = re_.report["stats"]
        new_inst = sorted(set(inst) - set(binst))
        rows.append({
            "scheme_no": no, "scheme": name,
            "channels_occupied": s["channels_occupied"],
            "recognized_base": rb.report["stats"]["channels_recognized"],
            "recognized_ext": s["channels_recognized"],
            "coverage_base": rb.report["stats"]["channel_coverage"], "coverage_ext": s["channel_coverage"],
            "new_instances": ";".join(f"{n}:{inst[n]}" for n in new_inst),
            "io_expected": len(exp_io), "io_generated": len(io), "io_matched": tp,
            "instances_expected": len(exp_inst), "instances_ok": sum(inst.get(k) == v for k, v in exp_inst.items()),
            "params_expected": len(exp_params), "params_ok": sum(params.get(k) == v for k, v in exp_params.items()),
            "unrecognized_as_expected": unrec == exp_unrec,
            "regression_ok": bio <= io and all(inst.get(k) == v for k, v in binst.items())
                             and all(params.get(k) == v for k, v in bparams.items()),
            "channels_lost": len(s["channels_lost"]),
            "st_check_errors": sum(d.level == "error" for d in diags), "plcopen_xml_ok": xml_ok,
        })
        (out / f"{no:02d}_{name}.st").write_text(re_.st_code, encoding="utf-8")
        (out / f"{no:02d}_{name}.xml").write_text(re_.plcopen_xml, encoding="utf-8")
    write_csv(RESULTS / "i2_extension.csv", rows)
    ext_lines = {
        "patterns_ext.py": sum(1 for _ in (ROOT / "plcsynth" / "patterns_ext.py").open(encoding="utf-8")),
        **{f"fblib/{p.fb}.st": sum(1 for _ in (ROOT / "plcsynth" / "fblib" / f"{p.fb}.st").open(encoding="utf-8"))
           for p in EXTENSION},
    }
    occ = sum(r["channels_occupied"] for r in rows)
    summary = {
        "core_unchanged": core_unchanged, "core_hashes": core, "added_lines": ext_lines,
        "patterns_added": [f"{p.number}. {p.title} ({p.fb})" for p in EXTENSION],
        "channels_occupied": occ,
        "recognized_base": sum(r["recognized_base"] for r in rows),
        "recognized_ext": sum(r["recognized_ext"] for r in rows),
        "coverage_base": round(sum(r["recognized_base"] for r in rows) / occ, 4),
        "coverage_ext": round(sum(r["recognized_ext"] for r in rows) / occ, 4),
        "io_expected": sum(r["io_expected"] for r in rows), "io_matched": sum(r["io_matched"] for r in rows),
        "io_generated": sum(r["io_generated"] for r in rows),
        "instances_expected": sum(r["instances_expected"] for r in rows),
        "instances_ok": sum(r["instances_ok"] for r in rows),
        "params_expected": sum(r["params_expected"] for r in rows), "params_ok": sum(r["params_ok"] for r in rows),
        "unrecognized_as_expected": all(r["unrecognized_as_expected"] for r in rows),
        "regression_ok": all(r["regression_ok"] for r in rows),
        "channels_lost": sum(r["channels_lost"] for r in rows),
        "st_check_errors": sum(r["st_check_errors"] for r in rows),
        "plcopen_ok": all(r["plcopen_xml_ok"] for r in rows),
        "remaining_unrecognized": {r["scheme"]: r["channels_occupied"] - r["recognized_ext"] for r in rows
                                   if r["channels_occupied"] != r["recognized_ext"]},
    }
    write_json(RESULTS / "i2_extension_summary.json", summary)
    return summary


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
