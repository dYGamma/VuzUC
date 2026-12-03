"""Экспорт программы в PLCopen XML (TC6, версия 2.01) для импорта в CODESYS, Beremiz/OpenPLC Editor и др.

Источник — уже сгенерированный текст ST: он разбирается собственным анализатором,
объявления переносятся в <interface>, тела POU — в <body><ST>.
"""
from __future__ import annotations

import textwrap
from datetime import datetime, timezone

from lxml import etree

from . import __version__
from .st import ast as A
from .st.parser import parse
from .st.typecheck import ELEMENTARY

NS = "http://www.plcopen.org/xml/tc6_0201"
XHTML = "http://www.w3.org/1999/xhtml"

_SECTION_TAG = {
    "VAR_INPUT": "inputVars", "VAR_OUTPUT": "outputVars", "VAR_IN_OUT": "inOutVars", "VAR": "localVars",
    "VAR_TEMP": "tempVars", "VAR_GLOBAL": "globalVars", "VAR_EXTERNAL": "externalVars",
}


def _q(tag: str) -> str:
    return f"{{{NS}}}{tag}"


def _lit_text(e: A.Expr, ty: str) -> str:
    v = e.value
    if ty == "TIME":
        return f"T#{v}ms"
    if ty == "BOOL":
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return repr(v)
    return str(v)


def generate_plcopen(st_code: str, project_name: str, timestamp: datetime | None = None) -> str:
    unit = parse(st_code)
    ts = (timestamp or datetime.now(timezone.utc)).replace(microsecond=0).isoformat()
    root = etree.Element(_q("project"), nsmap={None: NS, "xhtml": XHTML})
    etree.SubElement(root, _q("fileHeader"), companyName="plcsynth", productName="plcsynth",
                     productVersion=__version__, creationDateTime=ts)
    ch = etree.SubElement(root, _q("contentHeader"), name=project_name, modificationDateTime=ts)
    ci = etree.SubElement(ch, _q("coordinateInfo"))
    for lang in ("fbd", "ld", "sfc"):
        etree.SubElement(etree.SubElement(ci, _q(lang)), _q("scaling"), x="1", y="1")
    types = etree.SubElement(root, _q("types"))
    etree.SubElement(types, _q("dataTypes"))
    pous = etree.SubElement(types, _q("pous"))
    for pou in unit.pous:
        p = etree.SubElement(pous, _q("pou"), name=pou.name,
                             pouType="functionBlock" if pou.kind == "FUNCTION_BLOCK" else "program")
        iface = etree.SubElement(p, _q("interface"))
        current_sec, sec_el = None, None
        for d in pou.decls:
            if d.section != current_sec:
                attrs = {"constant": "true"} if d.constant else {}
                sec_el = etree.SubElement(iface, _q(_SECTION_TAG[d.section]), **attrs)
                current_sec = d.section
            v = etree.SubElement(sec_el, _q("variable"), name=d.name)
            if d.location:
                v.set("address", d.location)
            t = etree.SubElement(v, _q("type"))
            ty = d.type.upper()
            if ty in ELEMENTARY:
                etree.SubElement(t, _q(ty))
            else:
                etree.SubElement(t, _q("derived"), name=d.type)
            if d.init is not None:
                iv = etree.SubElement(v, _q("initialValue"))
                etree.SubElement(iv, _q("simpleValue"), value=_lit_text(d.init, ty))
        body = etree.SubElement(p, _q("body"))
        st = etree.SubElement(body, _q("ST"))
        xp = etree.SubElement(st, f"{{{XHTML}}}p")
        start, end = pou.body_span
        xp.text = etree.CDATA(textwrap.dedent(st_code[start:end]).strip("\n"))
    inst = etree.SubElement(root, _q("instances"))
    cfgs = etree.SubElement(inst, _q("configurations"))
    for cfg in unit.configs:
        c = etree.SubElement(cfgs, _q("configuration"), name=cfg.name)
        r = etree.SubElement(c, _q("resource"), name="Res0")
        for task in cfg.tasks:
            attrs = {"name": task.name, "priority": str(task.priority)}
            if task.interval_ms is not None:
                attrs["interval"] = f"T#{task.interval_ms}ms"
            t = etree.SubElement(r, _q("task"), **attrs)
            for pi in cfg.programs:
                if pi.task and pi.task.upper() == task.name.upper():
                    etree.SubElement(t, _q("pouInstance"), name=pi.name, typeName=pi.pou)
    return etree.tostring(root, xml_declaration=True, encoding="utf-8", pretty_print=True).decode("utf-8")
