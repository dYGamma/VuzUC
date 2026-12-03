"""Опыт И1 (корректность синтеза) и опыт И2 (покрытие шаблонами) на схемах 1–12.

Декабрьский этап: И1 — схемы 1–6, И2 — схемы 1–8 (сводки "i1" и "i2" сохранены в прежнем виде).
Второй этап: схемы 9–12 (комбинированные установки) — сводки "i1_9_12", "i2_9_12" и итог по 12 схемам.

И1: сгенерированная программа сравнивается с эталоном, составленным вручную по схеме:
  - привязки каналов (адрес, экземпляр, порт ФБ, инверсия) — точность и полнота;
  - экземпляры ФБ (имя, тип);
  - значения параметров;
  - проверка текста анализатором ST (синтаксис и типы) и корректность PLCopen XML.
И2: доля каналов и устройств, распознанных шаблонами; все ли нераспознанные каналы попали
    в отчёт и в программу (ни один канал не должен пропасть молча).
"""
from __future__ import annotations

import json

from lxml import etree

from common import REFERENCE, RESULTS, scheme_files, write_csv, write_json
from plcsynth.st.interp import compile_check
from plcsynth.synth import synthesize


def run() -> dict:
    expected = json.loads(REFERENCE.read_text(encoding="utf-8"))
    rows_i1, rows_i2 = [], []
    for no, path in enumerate(scheme_files(), 1):
        r = synthesize(path)
        rep = r.report
        name = rep["scheme"]
        exp = expected[name]

        gen_io = {(io["address"], inst["name"], io["port"], io["invert"])
                  for inst in rep["instances"] for io in inst["io"]}
        exp_io = {tuple(x) for x in exp["io"]}
        tp = len(gen_io & exp_io)
        precision = tp / len(gen_io) if gen_io else 1.0
        recall = tp / len(exp_io) if exp_io else 1.0

        gen_inst = {i["name"]: i["fb"] for i in rep["instances"]}
        inst_ok = sum(1 for k, v in exp["instances"].items() if gen_inst.get(k) == v)
        inst_extra = len(set(gen_inst) - set(exp["instances"]))

        gen_params = {f"{i['name']}.{p}": v["literal"] for i in rep["instances"] for p, v in i["params"].items()}
        params_ok = sum(1 for k, v in exp["params"].items() if gen_params.get(k) == v)
        params_wrong = [k for k, v in exp["params"].items() if gen_params.get(k) != v]

        diags = compile_check(r.st_code)
        st_errors = sum(d.level == "error" for d in diags)
        try:
            etree.fromstring(r.plcopen_xml.encode("utf-8"))
            xml_ok = True
        except etree.XMLSyntaxError:
            xml_ok = False

        if True:
            rows_i1.append({
                "scheme_no": no, "scheme": name, "title": rep["title"],
                "io_expected": len(exp_io), "io_generated": len(gen_io), "io_matched": tp,
                "precision": round(precision, 4), "recall": round(recall, 4),
                "instances_expected": len(exp["instances"]), "instances_ok": inst_ok, "instances_extra": inst_extra,
                "params_expected": len(exp["params"]), "params_ok": params_ok,
                "params_wrong": ";".join(params_wrong),
                "st_check_errors": st_errors, "plcopen_xml_ok": xml_ok,
                "code_lines": r.st_code.count("\n") + 1,
                "time_ms": rep["timings_ms"]["total"],
            })

        s = rep["stats"]
        unrec_addr = sorted(
            {v.address for u in r.ir.unrecognized for v in r.ir.io_vars if v.name in u.variables})
        rows_i2.append({
            "scheme_no": no, "scheme": name, "title": rep["title"],
            "channels_occupied": s["channels_occupied"], "channels_recognized": s["channels_recognized"],
            "channel_coverage": s["channel_coverage"],
            "devices": s["devices"], "devices_recognized": s["devices_recognized"],
            "device_coverage": s["device_coverage"],
            "groups": s["groups"], "groups_unrecognized": s["groups_unrecognized"],
            "unrecognized_reported": len(unrec_addr),
            "unrecognized_as_expected": sorted(unrec_addr) == sorted(exp["unrecognized_channels"]),
            "channels_lost": len(s["channels_lost"]),
            "patterns_used": ",".join(sorted({str(i["pattern_no"]) for i in rep["instances"]})),
        })
        (RESULTS / "generated").mkdir(exist_ok=True)
        (RESULTS / "generated" / f"{no:02d}_{name}.st").write_text(r.st_code, encoding="utf-8")
        (RESULTS / "generated" / f"{no:02d}_{name}.xml").write_text(r.plcopen_xml, encoding="utf-8")
        write_json(RESULTS / "generated" / f"{no:02d}_{name}.report.json", rep)

    write_csv(RESULTS / "i1_correctness.csv", rows_i1)
    write_csv(RESULTS / "i2_coverage.csv", rows_i2)
    def i1_sum(rows):
        return {
            "schemes": len(rows),
            "io_expected": sum(r["io_expected"] for r in rows),
            "io_matched": sum(r["io_matched"] for r in rows),
            "io_generated": sum(r["io_generated"] for r in rows),
            "instances_expected": sum(r["instances_expected"] for r in rows),
            "instances_ok": sum(r["instances_ok"] for r in rows),
            "instances_extra": sum(r["instances_extra"] for r in rows),
            "params_expected": sum(r["params_expected"] for r in rows),
            "params_ok": sum(r["params_ok"] for r in rows),
            "st_check_errors": sum(r["st_check_errors"] for r in rows),
            "plcopen_ok": all(r["plcopen_xml_ok"] for r in rows),
            "compiled_share": sum(r["st_check_errors"] == 0 for r in rows) / len(rows),
        }

    def i2_sum(rows):
        occ = sum(r["channels_occupied"] for r in rows)
        rec = sum(r["channels_recognized"] for r in rows)
        dev = sum(r["devices"] for r in rows)
        drec = sum(r["devices_recognized"] for r in rows)
        return {
            "schemes": len(rows),
            "channels_occupied": occ,
            "channels_recognized": rec,
            "channel_coverage_total": round(rec / occ, 4),
            "devices": dev,
            "devices_recognized": drec,
            "device_coverage_total": round(drec / dev, 4) if dev else 1.0,
            "channels_lost": sum(r["channels_lost"] for r in rows),
            "unrecognized_as_expected": all(r["unrecognized_as_expected"] for r in rows),
        }

    first = [r for r in rows_i1 if r["scheme_no"] <= 6]
    second = [r for r in rows_i1 if r["scheme_no"] >= 9]
    summary = {
        "i1": i1_sum(first),
        "i2": i2_sum([r for r in rows_i2 if r["scheme_no"] <= 8]),
        "i1_7_8": i1_sum([r for r in rows_i1 if r["scheme_no"] in (7, 8)]),
        "i1_9_12": i1_sum(second) if second else None,
        "i2_9_12": i2_sum([r for r in rows_i2 if r["scheme_no"] >= 9]) if second else None,
        "i1_all": i1_sum(rows_i1),
        "i2_all": i2_sum(rows_i2),
    }
    write_json(RESULTS / "i1_i2_summary.json", summary)
    return summary


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
