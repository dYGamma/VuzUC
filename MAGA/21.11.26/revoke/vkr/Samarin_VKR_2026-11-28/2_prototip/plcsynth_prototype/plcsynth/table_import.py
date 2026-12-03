"""Импорт ведомостей модулей, аппаратов и соединений из XLSX и текстового PDF."""
import json
import re
from pathlib import Path


ALIASES = {
    "проект": "scheme", "название": "title", "цикл, мс": "cycle_ms",
    "обозначение": "id", "тип модуля": "kind", "каналы": "channels",
    "база": "base", "сигнал": "signal", "класс": "class", "контакт": "contact",
    "откуда": "from", "источник": "from", "source": "from",
    "куда": "to", "приёмник": "to", "назначение": "to", "target": "to",
    "тип связи": "type", "мин": "range_lo", "макс": "range_hi",
    "тайм-аут, мс": "feedback_timeout_ms", "базовый класс": "base_class",
}
SECTIONS = {
    "scheme": {"scheme"}, "modules": {"id", "kind", "channels", "base"},
    "devices": {"id", "class"}, "connections": {"from", "to", "type"},
}
SECTION_NAMES = {"modules": "Модули", "devices": "Аппараты", "connections": "Соединения", "scheme": "Проект"}
INTEGERS = {"cycle_ms", "channels", "base", "raw_lo", "raw_hi", "feedback_timeout_ms",
            "travel_time_ms", "filter_ms", "star_time_ms", "switch_pause_ms", "reverse_pause_ms", "flash_half_ms"}
DECIMALS = {"range_lo", "range_hi", "power_kw", "level_m", "freq_min", "freq_max"}
LINKS = {"провод": "wire", "управление": "drives", "обратная связь": "feedback"}
CLASSES = {"контактор": "Contactor", "реле": "Relay", "тепловое реле": "ThermalRelay",
           "двигатель": "Motor", "клемма": "Terminal", "лампа": "Lamp", "кнопка": "PushButton",
           "аналоговый датчик": "AnalogSensor", "концевик": "LimitSwitch"}


def _value(field, text):
    if field in INTEGERS:
        return int(text)
    if field in DECIMALS:
        return float(text.replace(",", "."))
    if field == "shared_channels":
        return json.loads(text)
    if field == "type":
        return LINKS.get(text.casefold(), text)
    if field in ("class", "base_class"):
        return CLASSES.get(text.casefold(), text)
    if field == "contact":
        return {"НО": "NO", "НЗ": "NC"}.get(text.upper(), text.upper())
    return text


def _tables(path):
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook
        book = load_workbook(path, read_only=True, data_only=False)
        try:
            for sheet in book:
                yield sheet.title, sheet.values
        finally:
            book.close()
    else:
        import pymupdf
        with pymupdf.open(path) as doc:
            for page in doc:
                tables = page.find_tables().tables
                if not tables:
                    raise ValueError(f"Страница {page.number + 1}: нужна текстовая таблица с границами ячеек. "
                                     "Для чертежа или скана используйте выгрузку таблиц из САПР.")
                for index, table in enumerate(tables, 1):
                    rows = [[page.get_textbox(cell).strip() if cell else "" for cell in row.cells]
                            for row in table.rows]
                    yield f"Страница {page.number + 1}, таблица {index}", rows


def read_tables(path: Path):
    data = {"modules": [], "devices": [], "connections": []}
    project = []
    seen = set()
    for location, rows in _tables(path):
        iterator = iter(rows)
        raw = next(iterator, ())
        names = [" ".join(str(cell or "").lower().split()) for cell in raw]
        while names and not names[-1]:
            names.pop()
        if not names:
            raise ValueError(f"{location}: в первой строке нужны заголовки таблицы.")
        fields = [ALIASES.get(n, n) for n in names]
        sections = [key for key, required in SECTIONS.items() if required <= set(fields)]
        if len(sections) != 1 or "" in fields or len(fields) != len(set(fields)):
            raise ValueError(f"{location}: проверьте заголовки по примеру «Импорт из Excel» в списке схем.")
        section = sections[0]
        seen.add(section)
        for number, cells in enumerate(iterator, 2):
            values = [str(x).strip() if x is not None else "" for x in cells]
            if not any(values):
                continue
            where = f"{location}, строка {number}"
            if any(values[len(fields):]):
                raise ValueError(f"{where}: есть значение без заголовка.")
            record = {}
            for field, value in zip(fields, values):
                if not value:
                    continue
                if path.suffix.lower() == ".xlsx" and value.startswith("="):
                    raise ValueError(f"{where}: скопируйте значение поля {field} вместо формулы.")
                try:
                    record[field] = _value(field, value)
                except ValueError as exc:
                    raise ValueError(f"{where}: проверьте значение «{value}» в поле {field}.") from exc
            missing = SECTIONS[section] - record.keys()
            if missing:
                raise ValueError(f"{where}: заполните {', '.join(sorted(missing))}.")
            (project if section == "scheme" else data[section]).append(record)
    missing = data.keys() - seen
    if missing:
        raise ValueError("Отсутствуют таблицы: " + ", ".join(SECTION_NAMES[n] for n in sorted(missing)))
    if len(project) > 1:
        raise ValueError("В одном файле допускается один проект.")
    meta = project[0] if project else {}
    data["scheme"] = meta.get("scheme", re.sub(r"[^a-zA-Z0-9_-]+", "_", path.stem).strip("_") or "imported")
    data["title"] = meta.get("title", path.stem)
    if "cycle_ms" in meta:
        data["plc"] = {"cycle_ms": meta["cycle_ms"]}
    return data
