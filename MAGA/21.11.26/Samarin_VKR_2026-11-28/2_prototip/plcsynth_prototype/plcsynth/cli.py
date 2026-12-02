"""Командная строка:

  python -m plcsynth synth схема.json -o out/ [--user-logic логика.st] [--keep]
  python -m plcsynth check программа.st
  python -m plcsynth patterns
  python -m plcsynth serve --port 8080
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _cmd_synth(a) -> int:
    from .synth import synthesize
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    user = Path(a.user_logic).read_text(encoding="utf-8") if a.user_logic else None
    previous = None
    res_name = None
    if a.keep:
        # пользовательские секции берутся из прошлой версии программы, если она есть
        try:
            res_name = json.loads(Path(a.scheme).read_text(encoding="utf-8"))["scheme"]
        except (OSError, KeyError, json.JSONDecodeError):
            res_name = None
        if res_name and (out / f"{res_name}.st").exists():
            previous = (out / f"{res_name}.st").read_text(encoding="utf-8")
    library = None
    if getattr(a, "ext", False):
        from .patterns_ext import EXTENDED_LIBRARY
        library = EXTENDED_LIBRARY
    r = synthesize(a.scheme, user_logic=user, previous_code=previous, plcopen=not a.no_xml, library=library,
                   allow_unknown=a.allow_unknown)
    for d in r.diagnostics:
        print(d, file=sys.stderr)
    if r.st_code is None:
        print("синтез не выполнен: исправьте ошибки во входном описании", file=sys.stderr)
        return 2
    name = r.report["scheme"]
    (out / f"{name}.st").write_text(r.st_code, encoding="utf-8")
    if r.plcopen_xml:
        (out / f"{name}.xml").write_text(r.plcopen_xml, encoding="utf-8")
    (out / f"{name}.report.json").write_text(json.dumps(r.report, ensure_ascii=False, indent=2), encoding="utf-8")
    s = r.report["stats"]
    print(f"{name}: устройств распознано {s['groups_recognized']}, не распознано групп {s['groups_unrecognized']}, "
          f"покрытие каналов {s['channel_coverage']:.0%}, время {r.timings_ms['total']:.1f} мс -> {out}")
    return 0 if r.ok else 1


def _cmd_check(a) -> int:
    from .st.interp import compile_check
    diags = compile_check(Path(a.file).read_text(encoding="utf-8"))
    for d in diags:
        print(d)
    errors = sum(d.level == "error" for d in diags)
    print(f"ошибок: {errors}, предупреждений: {len(diags) - errors}")
    return 1 if errors else 0


def _cmd_patterns(_a) -> int:
    from .patterns import DEFAULT_LIBRARY
    for p in DEFAULT_LIBRARY:
        print(f"{p.number}. {p.title} -> {p.fb}")
        for v in p.variants:
            print(f"     вариант «{v.name}»: {len(v.nodes)} вершин, {len(v.edges)} рёбер")
        for prm in p.params:
            print(f"     параметр {prm.port}: {prm.source}")
    return 0


def _cmd_serve(a) -> int:
    from .api import serve
    serve(a.host, a.port)
    return 0


def _cmd_gui(_a) -> int:
    from .gui import launch
    return launch()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="plcsynth", description="Синтез кода ПЛК (IEC 61131-3 ST) из схемы автоматизации")
    sub = ap.add_subparsers(dest="cmd", required=True)
    gui = sub.add_parser("gui", help="открыть графический интерфейс синтеза")
    gui.set_defaults(fn=_cmd_gui)
    s = sub.add_parser("synth", help="синтезировать программу из описания схемы")
    s.add_argument("scheme")
    s.add_argument("--allow-unknown", action="store_true", help="принять новые классы и сохранить их каналы")
    s.add_argument("-o", "--out", default="out")
    s.add_argument("--user-logic", help="файл с логикой верхнего уровня ([VAR ... END_VAR] + операторы)")
    s.add_argument("--keep", action="store_true", help="сохранить пользовательские секции из прошлой версии")
    s.add_argument("--no-xml", action="store_true", help="не формировать PLCopen XML")
    s.add_argument("--ext", action="store_true", help="расширенная библиотека: шаблоны 7–9 (реверс, «звезда — треугольник», лампа)")
    s.set_defaults(fn=_cmd_synth)
    c = sub.add_parser("check", help="проверить текст ST анализатором подмножества")
    c.add_argument("file")
    c.set_defaults(fn=_cmd_check)
    p = sub.add_parser("patterns", help="показать библиотеку шаблонов")
    p.set_defaults(fn=_cmd_patterns)
    v = sub.add_parser("serve", help="запустить REST-сервис")
    v.add_argument("--host", default="127.0.0.1")
    v.add_argument("--port", type=int, default=8080)
    v.set_defaults(fn=_cmd_serve)
    a = ap.parse_args(argv)
    return a.fn(a)
