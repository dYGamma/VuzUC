"""Локальное OCR фрагмента листа и перевод сверенных записей в модель PLC Synth."""
from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
from pathlib import Path

from .naming import NameRegistry, sanitize


def recognize(image_path: Path, language="ru-RU") -> list:
    if os.name != "nt":
        raise ValueError("Для автоматического чтения нужен компонент OCR Windows. Доступен ручной ввод.")
    helper = Path(__file__).with_name("windows_ocr.ps1").read_text(encoding="utf-8")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    run = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", helper],
                         env={**os.environ, "PLCSYNTH_OCR_IMAGE": str(image_path.resolve()), "PLCSYNTH_OCR_LANG": language},
                         capture_output=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
    if run.returncode:
        detail = run.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError("Windows OCR: " + (detail.splitlines()[0] if detail else "ошибка распознавания"))
    return json.loads(run.stdout.decode("utf-8-sig"))


CHANNEL = re.compile(r"(DI|DO|AI|AO)([1-9][0-9]?)", re.I)


def read_channel(text):
    # Исправляем только однозначные сходства в префиксе; сомнительный номер оставляем для сверки.
    text = re.sub(r"\s+", "", text).upper().replace("І", "I").replace("О", "O").replace("А", "A")
    text = re.sub(r"^([DA])[1L|](?=[1-9][0-9]?$)", r"\1I", text)
    match = CHANNEL.fullmatch(text)
    return match.group(0) if match else ""


def table_rows(lines):
    """Сводит слова обеих колонок по строкам даже при раздельном OCR колонок."""
    words = [word for line in lines for word in line]
    if not words:
        return []
    height = statistics.median(w["h"] for w in words)
    slopes = []
    for line in lines:
        first, last = line[0], line[-1]
        dx = last["x"] - first["x"]
        if dx > 5 * height:
            slope = (last["y"] + last["h"]/2 - first["y"] - first["h"]/2) / dx
            if abs(slope) < .20:
                slopes.append(slope)
    slope = statistics.median(slopes) if slopes else 0

    def baseline(w):
        return w["y"] + w["h"]/2 - slope*w["x"]

    groups = []
    for word in sorted(words, key=baseline):
        if not groups or baseline(word) - statistics.median(map(baseline, groups[-1])) > .65 * height:
            groups.append([])
        groups[-1].append(word)
    rows = []
    for group in groups:
        tokens = [w["text"] for w in sorted(group, key=lambda w: w["x"])]
        channel = read_channel(tokens[0])
        used = 1 if channel else 0
        if not channel and len(tokens) > 1:
            channel = read_channel("".join(tokens[:2]))
            used = 2 if channel else 0
        rows.append((channel, " ".join(tokens[used:])))
    return rows


def propose_channels(rows):
    """Заполняет пропуски только при согласованной последовательности видимых адресов."""
    anchors = []
    for i, (text, _) in enumerate(rows):
        match = CHANNEL.fullmatch(read_channel(text))
        if match:
            anchors.append((match[1], int(match[2]) - i))
    if len(anchors) < 2 or len(set(anchors)) != 1:
        return {}
    kind, start = anchors[0]
    if start < 1 or start + len(rows) - 1 > 64:
        return {}
    return {i: f"{kind}{start+i}" for i, (text, _) in enumerate(rows) if not read_channel(text)}


def make_scheme(title, signals, links, base_overrides=None):
    if not signals and not links:
        raise ValueError("Добавьте хотя бы один сигнал или одну связь.")
    names = NameRegistry({"PLC"})
    modules, devices, connections = {}, {}, []
    listed, wired_channels = {}, set()

    def channel(module, label):
        normalized = read_channel(label)
        if not module.strip() or not normalized:
            raise ValueError("Укажите модуль и канал вида DI1, DO1, AI1 или AO1.")
        kind, number = CHANNEL.fullmatch(normalized).groups()
        index = int(number) - 1
        if index >= 64:
            raise ValueError("Поддерживаются номера каналов от 1 до 64.")
        key = (module.strip().casefold(), kind)
        if key not in modules:
            modules[key] = dict(id=names.unique(module + "_" + kind), kind=kind, channels=0, source_module=module.strip())
        mod = modules[key]
        mod["channels"] = max(mod["channels"], index + 1)
        return f"{mod['id']}.{index}"

    for row in signals:
        address = channel(row["module"], row["channel"])
        if address in listed:
            raise ValueError(f"Канал {row['module']}:{row['channel']} указан дважды.")
        label = row["label"].strip()
        if not label:
            raise ValueError(f"Введите назначение канала {row['channel']} или удалите резервную строку.")
        kind = read_channel(row["channel"])[:2]
        listed[address] = kind, label

    def endpoint(label, cls):
        label, cls = label.strip(), cls.strip()
        if not label:
            raise ValueError("У связи должны быть указаны оба конца.")
        if cls == "Канал":
            module, sep, pin = label.rpartition(":")
            if not sep:
                raise ValueError("Канал на схеме записывается как A1:DI1.")
            address = channel(module, pin)
            wired_channels.add(address)
            return address
        if not cls:
            raise ValueError(f"Укажите класс для {label}.")
        key = ("device", label.casefold())
        if key in devices and devices[key]["class"] != cls:
            raise ValueError(f"У аппарата {label} указаны разные классы.")
        if key not in devices:
            devices[key] = dict(id=names.unique(label), tag=label, **{"class": cls})
        return devices[key]["id"]

    pairs = set()
    for row in links:
        a = endpoint(row["start"], row["start_class"])
        b = endpoint(row["end"], row["end_class"])
        rel = row["relation"]
        if rel not in {"wire", "drives", "feedback"} or a == b or (a, b) in pairs:
            raise ValueError("Проверьте тип, концы и повторы связей.")
        pairs.add((a, b))
        edge = {"from": a, "to": b, "type": rel}
        contact = row.get("contact", "").strip().upper()
        if contact:
            if contact not in {"NO", "NC"}:
                raise ValueError("Тип контакта должен быть NO или NC.")
            edge["contact"] = contact
        connections.append(edge)

    for address, (kind, label) in listed.items():
        if address in wired_channels:
            continue
        device = dict(id=names.unique("Signal_" + address), tag=label,
                      **{"class": "DiscreteSensor" if kind == "DI" else "PhotoSignal"})
        devices["signal", address] = device
        a, b = device["id"], address
        if kind in {"DO", "AO"}:
            a, b = b, a
        connections.append({"from": a, "to": b, "type": "wire"})

    bases = base_overrides or {}
    ends = {}
    for kind in ("DI", "DO", "AI", "AO"):
        bank = [m for m in modules.values() if m["kind"] == kind]
        occupied = []
        def reserve(mod, base):
            size = mod["channels"]
            stop = base + ((size + 7)//8 if kind in {"DI", "DO"} else size)
            if any(base < end and start < stop for start, end in occupied):
                raise ValueError(f"Базы модулей {kind} пересекаются у {mod['source_module']}.")
            mod["base"] = base
            occupied.append((base, stop))
        for mod in bank:
            key = kind + ":" + mod["source_module"].casefold()
            if key in bases:
                base = bases[key]
                if type(base) is not int or base < 0:
                    raise ValueError("Введите целое неотрицательное значение базы.")
                reserve(mod, base)
        for mod in bank:
            if "base" not in mod:
                floor = ends.get({"AI": "DI", "AO": "DO"}.get(kind), 0)
                reserve(mod, max([floor, *(end for _, end in occupied)]))
        ends[kind] = max((end for _, end in occupied), default=0)
    if any(m["kind"] + ":" + m["source_module"].casefold() not in bases for m in modules.values()):
        display_title = title + " (учебная адресация)"
    else:
        display_title = title
    return {"scheme": sanitize(title), "title": display_title, "modules": list(modules.values()),
            "devices": list(devices.values()), "connections": connections,
            "photo_review": {"addressing": "Базы из base_overrides заданы при сверке, остальные назначены для примера. Каналы на листе отсчитываются от 1.",
                             "base_overrides": bases,
                             "signals": signals, "links": links}}


def suggested_class(label):
    if re.fullmatch(r".+:(?:DI|DO|AI|AO)\d+", label, re.I):
        return "Канал"
    match = re.match(r"[A-Z]+", label.upper())
    prefix = match.group() if match else ""
    return {"KM": "Contactor", "KL": "Relay", "XT": "Terminal", "X": "Terminal",
            "M": "Motor", "QF": "CircuitBreaker", "HL": "Lamp"}.get(prefix, "")


def drawing_tags(text):
    pattern = r"(?<![A-Z0-9])(?:KM|KL|QF|XT|HL[A-Z]?|SA|FS|K|M|X|A|T)\d+(?:[.:]\d+|:(?:DI|DO|AI|AO)\d+)*(?![A-Z0-9])"
    return list(dict.fromkeys(re.findall(pattern, text.upper())))
