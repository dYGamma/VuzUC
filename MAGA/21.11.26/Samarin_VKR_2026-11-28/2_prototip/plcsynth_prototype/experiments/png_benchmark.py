"""Контрольный прогон PNG через окно импорта и локальное Windows OCR."""
import argparse
import csv
import hashlib
import json
import os
import platform
import tempfile
import unicodedata
from pathlib import Path

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QImageReader, QPainter, QTransform
from PySide6.QtWidgets import QApplication
import cv2
import numpy as np

from plcsynth.photo_dialog import PhotoDialog, ocr_fragment, scan_region
from plcsynth.photo_grid import block_atlas, deslant
from plcsynth.photo_tesseract import russian_words
from plcsynth.photo_import import drawing_tags, propose_channels, read_channel

REFERENCE = Path(__file__).with_name("png_reference.json")
CONTROL_LABELS = ["Затвор открыт", "Затвор закрыт", "Дистанционный режим", "Авария привода",
                  "Температура подачи", "Давление на входе", "Работа насоса №2", "Уровень 12.1.3"]


def normalized(text):
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def edits(a, b):
    prev = list(range(len(b)+1))
    for i, ca in enumerate(a, 1):
        row = [i]
        for j, cb in enumerate(b, 1):
            row.append(min(row[-1]+1, prev[j]+1, prev[j-1]+(ca != cb)))
        prev = row
    return prev[-1]


def overlap(a, b):
    def area(rect):
        return rect.width()*rect.height() if not rect.isEmpty() else 0
    common = area(a.intersected(b))
    return common / (area(a)+area(b)-common) if common else 0


def match_boxes(truth, found):
    candidates = sorted(((overlap(a, b), i, j) for i, a in enumerate(truth)
                         for j, b in enumerate(found)), reverse=True)
    matches, used = {}, set()
    for score, i, j in candidates:
        if score < .65:
            break
        if i not in matches and j not in used:
            matches[i] = j
            used.add(j)
    return matches


def reference_rect(box, scale):
    x, y, x2, y2 = (round(n*scale) for n in box)
    return QRect(x, y, x2-x, y2-y)


def prepare_png(source, png):
    reader = QImageReader(str(source))
    reader.setAutoTransform(True)
    image = reader.read()
    if image.isNull() or not image.save(str(png), "PNG"):
        raise RuntimeError(f"Не удалось подготовить {source}: {reader.errorString()}")


def control_png(path, italic, width):
    fontfile = Path(os.environ["SystemRoot"])/"Fonts"/("ariali.ttf" if italic else "arial.ttf")
    font_id = QFontDatabase.addApplicationFont(str(fontfile))
    if "Arial" not in QFontDatabase.applicationFontFamilies(font_id):
        raise RuntimeError(f"Недоступен контрольный шрифт {fontfile}")
    image = QImage(1700, 900, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    paint = QPainter(image)
    paint.setPen(QColor("black"))
    font = QFont("Arial")
    font.setPixelSize(21)
    font.setItalic(italic)
    paint.setFont(font)
    for x in (145, 250, 350, 675):
        paint.drawLine(x, 175, x, 431)
    paint.drawLine(145, 175, 675, 175)
    paint.drawLine(145, 431, 675, 431)
    for i, label in enumerate(CONTROL_LABELS):
        y = 175+32*i
        paint.drawLine(250, y, 675, y)
        paint.drawText(276, y+23, f"DI{i+1}")
        paint.drawText(359, y+23, label)
    paint.drawText(151, 305, "MOD-DI1")
    paint.end()
    QFontDatabase.removeApplicationFont(font_id)
    image = image.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)
    if not image.save(str(path), "PNG"):
        raise OSError(path)
    return {"box": [250, 175, 675, 431], "rows": 8,
            "sample": [[i, f"DI{i}", s] for i, s in enumerate(CONTROL_LABELS, 1)]}


def measure_row(page, block, row, expected_channel, expected_text, read, proposal, status):
    channel, label = read or ("", "")
    direct = read_channel(channel)
    final = proposal or direct
    a, b = normalized(expected_text), normalized(label)
    return dict(page=page, block=block, row=row, status=status,
                expected_channel=expected_channel, read_channel=channel, proposal=proposal, final_channel=final,
                direct_ok=int(direct == expected_channel), final_ok=int(final == expected_channel),
                expected_text=expected_text, ocr_text=label, text_ok=int(read is not None and a == b),
                exact=int(read is not None and a == b and final == expected_channel),
                errors=edits(a, b), chars=len(a))


def evaluate_table(path, page, blocks, ref_width):
    dialog = PhotoDialog(path)
    try:
        truth = [reference_rect(b["box"], dialog.image.width()/ref_width) for b in blocks]
        matches = match_boxes(truth, [b.rect() for b in dialog.blocks])
        rows, same_size = [], 0
        for i, ref in enumerate(blocks):
            block = dialog.blocks[matches[i]] if i in matches else None
            status = "нет блока" if block is None else "другая сетка" if block.rows != ref["rows"] else "OCR"
            same_size += int(status == "OCR")
            sample = ref.get("sample", [])
            read, alternatives = [], []
            if status == "OCR" and sample:
                read, alternatives, warning = scan_region(block_atlas(dialog.image, block), True, block)
                if warning:
                    raise RuntimeError(warning)
            proposals = propose_channels(read)
            for idx, channel, label in sample:
                observed = read[idx-1] if read else None
                row = measure_row(page, i+1, idx, channel, label, observed, proposals.get(idx-1, ""), status)
                alternative = alternatives[idx-1] if alternatives else ""
                row.update(tesseract=alternative, tess_exact=int(bool(read) and normalized(label) == normalized(alternative)),
                           tess_errors=edits(normalized(label), normalized(alternative)))
                rows.append(row)
        return dict(page=page, blocks=len(blocks), found=len(dialog.blocks), matched=len(matches),
                    same_size=same_size), rows
    finally:
        dialog.reject()
        dialog.deleteLater()


def evaluate_drawing(path, case, ref_width):
    dialog = PhotoDialog(path)
    try:
        result = []
        for i, area in enumerate(case["areas"], 1):
            region = dialog.image.copy(reference_rect(area["box"], dialog.image.width()/ref_width))
            expected = set(area["tags"])
            for mode in ("штатный", "сдвиг 12°"):
                image = region if mode == "штатный" else deslant(region)
                lines = ocr_fragment(image, schematic=True)
                raw = "\n".join(" ".join(w["text"] for w in line) for line in lines)
                tags = set(drawing_tags(raw))
                result.append(dict(file=path.name, area=i, mode=mode, expected=" ".join(sorted(expected)),
                                   read=" ".join(sorted(tags)), hits=len(tags & expected), total=len(expected),
                                   false=len(tags-expected), raw=raw))
        captions = []
        for box, rotation, expected in case.get("captions", []):
            region = dialog.image.copy(reference_rect(box, dialog.image.width()/ref_width))
            region = region.transformed(QTransform().rotate(rotation))
            for mode in ("штатный", "сдвиг 12°", "Tesseract"):
                image = deslant(region) if mode == "сдвиг 12°" else region
                lines = russian_words(image) if mode == "Tesseract" else ocr_fragment(image, schematic=True)
                observed = " ".join(w["text"] for line in lines for w in line)
                a, b = normalized(expected), normalized(observed)
                captions.append(dict(file=path.name, expected=expected, rotation=rotation, mode=mode,
                                     read=observed, exact=int(a == b), errors=edits(a,b), chars=len(a)))
        return result, captions
    finally:
        dialog.reject()
        dialog.deleteLater()


def counts(rows):
    nonempty = [r for r in rows if r["expected_text"]]
    observed = [r for r in nonempty if r["status"] == "OCR"]
    def total(key, items):
        return sum(r[key] for r in items)
    def cer(items):
        size = total("chars", items)
        return f"{100 * total('errors', items)/size:.1f}%" if size else "—"
    return [len(nonempty), len(observed), total("direct_ok", nonempty), total("final_ok", nonempty),
            total("text_ok", nonempty), total("exact", nonempty), cer(observed), cer(nonempty)]


def save_reports(out, pages, rows, tags, captions, inputs):
    out.mkdir(parents=True, exist_ok=True)
    for name, records in (("rows", rows), ("drawings", tags), ("pages", pages), ("captions", captions), ("inputs", inputs)):
        with (out / (name+".csv")).open("w", newline="", encoding="utf-8-sig") as file:
            if records:
                writer = csv.DictWriter(file, records[0], delimiter=";")
                writer.writeheader()
                writer.writerows(records)
    real = [r for r in rows if r["page"].startswith("Лист")]
    lines = ["# Проверка импорта PNG в PLC Synth", ""]
    if real:
        real_pages = [p for p in pages if p["page"].startswith("Лист")]
        n, passed, direct, final, _, exact, _, _ = counts(real)
        lines += [f"По месту и числу строк совпало **{sum(p['same_size'] for p in real_pages)} из {sum(p['blocks'] for p in real_pages)}** печатных блоков. "
                  f"До распознавания дошло **{passed} из {n}** заранее размеченных сигналов. Канал верен у {direct} строк при прямом чтении и у {final} с подсказками. "
                  f"Полностью совпали канал и назначение у **{exact} из {n}** строк.", ""]
    lines += ["Исходные PNG открываются напрямую. JPG декодируются с учётом EXIF и временно сохраняются в PNG без изменения разрешения. "
             "Таблицы открываются через PhotoDialog. Блоки выбираются по разметке для измерения качества. Название модуля в пользовательском сценарии вводится вручную и в балл не входит.", "",
             "| Лист | Эталонных блоков | Предложено | Совпало по месту | Совпало и число строк |",
             "|---|---:|---:|---:|---:|"]
    for p in pages:
        lines.append("| {} | {} | {} | {} | {} |".format(*[p[k] for k in ("page","blocks","found","matched","same_size")]))
    lines += ["", "Критерий совпадения областей — IoU ≥ 0,65, каждый блок учитывается один раз. "
              "Размечены печатные группы на основном листе, включая неполные группы. Рукописные дополнения исключены.", "",
              "| Выборка | Сигналов | Дошло до OCR | Канал напрямую | Канал с подсказкой | Назначение точно | Вся строка точно | CER в найденных | CER со всеми пропусками |",
              "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    def add(key, sample):
        lines.append("| " + " | ".join(map(str, [key, *counts(sample)])) + " |")
    for p in pages:
        add(p["page"], [r for r in rows if r["page"] == p["page"]])
    if real:
        add("Все реальные ведомости", real)
        detected = [r for r in real if r["expected_text"] and r["status"] == "OCR"]
        if detected:
            rate = sum(r["tess_errors"] for r in detected) / sum(r["chars"] for r in detected)
            lines += ["", f"Второе чтение тех же {len(detected)} назначений (Tesseract, русская модель): "
                      f"полных совпадений {sum(r['tess_exact'] for r in detected)}, CER {rate:.1%}. "
                      "В интерфейсе этот вариант можно принять после сверки строки."]
    lines += ["", "Числа относятся к заранее расшифрованным непустым строкам. «Напрямую» включает штатную нормализацию "
              "букв в префиксе канала. «Вся строка» требует точного канала после подсказок и точного назначения. "
              "При сравнении текста уравнены регистр и пробелы, сохранены буквы, цифры и пунктуация. "
              "CER — сумма вставок, замен и удалений, делённая на число символов в эталоне. "
              "Пропуск блока или несовпадение числа строк учитывается как потеря всего эталонного текста блока в сквозной метрике.", ""]
    reserves = [r for r in real if not r["expected_text"]]
    if reserves:
        lines.append(f"Пустые назначения сохранены пустыми в {sum(r['text_ok'] for r in reserves)} из {len(reserves)} размеченных резервных строк.")
    if tags:
        lines += ["", "## Позиционные обозначения на принципиальных схемах", "",
                  "| Файл, фрагмент | Эталон | Штатно | После сдвига 12° | Лишние штатно / со сдвигом |",
                  "|---|---:|---:|---:|---:|"]
        for before, after in zip(tags[::2], tags[1::2]):
            lines.append(f"| {before['file']} · {before['area']} | {before['total']} | {before['hits']} | {after['hits']} | {before['false']} / {after['false']} |")
        lines += ["", "Оцениваются уникальные позиционные обозначения аппаратов внутри каждого фрагмента. "
                  "Области выбраны вручную, как в окне импорта. Сдвиг соответствует флажку «Выпрямить курсив (12°)». Линии соединений и рукописный текст в этой оценке не участвуют."]
    if captions:
        lines += ["", "## Курсивные подписи на реальных схемах", "",
                  "| Эталон | Windows OCR | Windows OCR со сдвигом 12° | Tesseract |", "|---|---|---|---|"]
        def display(text):
            return text.replace("|", "\\|") or "∅"
        for before, after, tess in zip(captions[::3], captions[1::3], captions[2::3]):
            lines.append(f"| {before['expected']} | {display(before['read'])} | {display(after['read'])} | {display(tess['read'])} |")
        for mode in ("штатный", "сдвиг 12°", "Tesseract"):
            part = [r for r in captions if r["mode"] == mode]
            rate = sum(r["errors"] for r in part) / sum(r["chars"] for r in part)
            lines += ["", f"Режим «{mode}». Совпало полностью {sum(r['exact'] for r in part)} из {len(part)}, CER {rate:.1%}."]
        lines += ["", "Вертикальные надписи перед чтением повёрнуты в положение чтения. Для визуально одинаковых букв T/Т и P/Р в русских подписях принята кириллица. "
                  "Сравнение парное, на тех же пикселях. Восемь подписей позволяют увидеть конкретные ошибки, оценка ограничена этой подборкой."]
    lines += ["", "Четыре синтетических PNG используют одни и те же восемь строк, сетку и Arial 21 px при ширине 1700 px. "
              "Версии шириной 850 px уменьшены вдвое. Эти пары позволяют проверить влияние начертания и разрешения при одинаковом содержимом.",
              "", f"Среда прогона: {platform.platform()}, Python {platform.python_version()}, OpenCV {cv2.__version__}, локальное Windows OCR.", ""]
    (out/"Отчёт.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--images", type=Path, help="Каталог с исходными фото из png_reference.json")
    group.add_argument("--controls-only", action="store_true", help="Только четыре синтетических PNG")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reference", type=Path, default=REFERENCE, help="Свой файл эталонной разметки")
    args = parser.parse_args()
    reference = json.loads(args.reference.read_text("utf-8"))
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    pages, rows, tags, captions, inputs = [], [], [], [], []
    with tempfile.TemporaryDirectory(prefix="png-benchmark-") as folder:
        tmp = Path(folder)
        if args.images:
            for case in reference["tables"] + reference["drawings"]:
                source = args.images/case["file"]
                if not source.exists() and source.with_suffix(".png").is_file():
                    source = source.with_suffix(".png")
                if source.suffix.lower() == ".png":
                    png = source
                else:
                    png = tmp/(source.stem+".png")
                    prepare_png(source, png)
                inputs.append(dict(file=source.name, sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                                   png_sha256=hashlib.sha256(png.read_bytes()).hexdigest()))
                if "blocks" in case:
                    summary, sample = evaluate_table(png, f"Лист {case['page']}", case["blocks"], reference["reference_width"])
                    pages.append(summary)
                    rows.extend(sample)
                else:
                    tag_scores, caption_scores = evaluate_drawing(png, case, reference["reference_width"])
                    tags.extend(tag_scores)
                    captions.extend(caption_scores)
                app.processEvents()
        for width in (1700, 850):
            for italic in (False, True):
                png = tmp/f"control-{width}-{italic}.png"
                block = control_png(png, italic, width)
                summary, sample = evaluate_table(png, f"{'Курсив' if italic else 'Прямой'} {width} px", [block], 1700)
                pages.append(summary)
                rows.extend(sample)
        save_reports(args.out, pages, rows, tags, captions, inputs)
    print(args.out/"Отчёт.md")


if __name__ == "__main__":
    main()
