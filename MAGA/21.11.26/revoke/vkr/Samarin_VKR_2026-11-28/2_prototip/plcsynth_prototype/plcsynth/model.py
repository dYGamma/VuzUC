"""Модель входных данных: загрузка и структурная проверка описания схемы (JSON)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import jsonschema

from .diagnostics import Diagnostic, has_fatal

CHANNEL_KINDS = ("DI", "DO", "AI", "AO")
FIELD_EDGE_TYPES = ("wire", "drives", "feedback")
SCHEMA_PATH = Path(__file__).with_name("scheme.schema.json")

# Иерархия классов полевых устройств: класс -> родительский класс
CLASS_PARENT: dict[str, str | None] = {
    "Component": None,
    "Sensor": "Component",
    "DiscreteSensor": "Sensor",
    "LimitSwitch": "DiscreteSensor",
    "LevelSwitch": "DiscreteSensor",
    "PressureSwitch": "DiscreteSensor",
    "ProximitySensor": "DiscreteSensor",
    "PushButton": "DiscreteSensor",
    "AnalogSensor": "Sensor",
    "Actuator": "Component",
    "Relay": "Actuator",
    "Contactor": "Actuator",
    "ThermalRelay": "Actuator",
    "Motor": "Actuator",
    "Solenoid": "Actuator",
    "Valve": "Actuator",
    "VFD": "Actuator",
    "AnalogActuator": "Actuator",
    "Lamp": "Actuator",
    "Terminal": "Component",
}


def is_subclass(cls: str, base: str) -> bool:
    """Принадлежит ли класс cls классу base (с учётом наследования)."""
    seen = 0
    while cls is not None and seen < 32:
        if cls == base:
            return True
        cls = CLASS_PARENT.get(cls)
        seen += 1
    return False


@dataclass
class Module:
    id: str
    kind: str
    channels: int
    base: int = 0
    attrs: dict = field(default_factory=dict)

    def address(self, index: int) -> str:
        """Прямой адрес канала: дискретные — %IXбайт.бит/%QXбайт.бит, аналоговые — %IWслово/%QWслово."""
        if self.kind in ("DI", "DO"):
            prefix = "%IX" if self.kind == "DI" else "%QX"
            return f"{prefix}{self.base + index // 8}.{index % 8}"
        prefix = "%IW" if self.kind == "AI" else "%QW"
        return f"{prefix}{self.base + index}"


@dataclass
class Device:
    id: str
    cls: str
    tag: str
    attrs: dict = field(default_factory=dict)
    declared_class: str | None = None


@dataclass
class Connection:
    src: str
    dst: str
    type: str
    attrs: dict = field(default_factory=dict)


@dataclass
class Scheme:
    name: str
    title: str
    plc: dict
    modules: list[Module]
    devices: list[Device]
    connections: list[Connection]

    @property
    def cycle_ms(self) -> int:
        return int(self.plc.get("cycle_ms", 20))


def channel_ref(module_id: str, index: int) -> str:
    return f"{module_id}.{index}"


_SCHEMA_CACHE: dict | None = None


def _schema() -> dict:
    global _SCHEMA_CACHE
    if _SCHEMA_CACHE is None:
        _SCHEMA_CACHE = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return _SCHEMA_CACHE


def load_scheme_file(path: str | Path, *, allow_unknown=False) -> tuple[Scheme | None, list[Diagnostic]]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as ex:
        return None, [Diagnostic("fatal", "S1", f"файл не прочитан как JSON: {ex}")]
    return load_scheme_dict(data, allow_unknown=allow_unknown)


def load_scheme_dict(data: dict, *, allow_unknown=False) -> tuple[Scheme | None, list[Diagnostic]]:
    """Проверяет описание по JSON Schema и на ссылочную целостность, строит модель."""
    diags: list[Diagnostic] = []
    validator = jsonschema.Draft202012Validator(_schema())
    for err in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path)):
        path = "/".join(str(p) for p in err.absolute_path) or "(корень)"
        diags.append(Diagnostic("fatal", "S1", f"нарушение схемы данных в {path}: {err.message}"))
    if diags:
        return None, diags

    plc = dict(data.get("plc") or {})
    plc.setdefault("id", "PLC")
    modules = []
    for m in data["modules"]:
        attrs = {k: v for k, v in m.items() if k not in ("id", "kind", "channels", "base")}
        modules.append(Module(m["id"], m["kind"], m["channels"], m.get("base", 0), attrs))
    devices = []
    for d in data["devices"]:
        attrs = {k: v for k, v in d.items() if k not in ("id", "class", "tag")}
        devices.append(Device(d["id"], d["class"], d.get("tag", d["id"]), attrs))
    conns = []
    for c in data["connections"]:
        attrs = {k: v for k, v in c.items() if k not in ("from", "to", "type")}
        conns.append(Connection(c["from"], c["to"], c["type"], attrs))

    # уникальность идентификаторов
    ids: dict[str, str] = {plc["id"]: "plc"}
    for m in modules:
        if m.id in ids:
            diags.append(Diagnostic("fatal", "S2", f"идентификатор {m.id} используется повторно", [m.id]))
        ids[m.id] = "module"
    for d in devices:
        if d.id in ids:
            diags.append(Diagnostic("fatal", "S2", f"идентификатор {d.id} используется повторно", [d.id]))
        ids[d.id] = "device"
        if d.cls not in CLASS_PARENT:
            d.declared_class = d.cls
            base = d.attrs.get("base_class")
            if not allow_unknown or not d.cls.strip():
                diags.append(Diagnostic("fatal", "S4", f"неизвестный класс устройства {d.cls}", [d.id]))
            elif base is not None and (not isinstance(base, str) or base not in CLASS_PARENT):
                diags.append(Diagnostic("fatal", "S4", f"неизвестный базовый класс {base}", [d.id]))
            elif base:
                diags.append(Diagnostic("info", "S4", f"класс {d.cls} сопоставлен с {base} по описанию", [d.id]))
                d.cls = base
            else:
                diags.append(Diagnostic("warning", "S4", f"новый класс {d.cls}: проверьте название или задайте базовый класс; "
                                        "для подключённых каналов формируется интерфейс ввода-вывода", [d.id]))

    # ссылки в соединениях: устройство или канал "МОДУЛЬ.номер"
    mod_by_id = {m.id: m for m in modules}

    def ref_ok(ref: str) -> bool:
        if ids.get(ref) == "device":
            return True
        if "." in ref:
            mid, _, idx = ref.rpartition(".")
            if mid in mod_by_id and idx.isdigit():
                return int(idx) < mod_by_id[mid].channels
        return False

    for i, c in enumerate(conns):
        for end in (c.src, c.dst):
            if not ref_ok(end):
                diags.append(Diagnostic("fatal", "S3", f"соединение №{i + 1}: неизвестный элемент или канал {end}",
                                        [end]))
        if c.src == c.dst:
            diags.append(Diagnostic("fatal", "S3", f"соединение №{i + 1} замкнуто само на себя", [c.src]))

    if has_fatal(diags):
        return None, diags
    scheme = Scheme(name=data["scheme"], title=data.get("title", data["scheme"]), plc=plc,
                    modules=modules, devices=devices, connections=conns)
    return scheme, diags
