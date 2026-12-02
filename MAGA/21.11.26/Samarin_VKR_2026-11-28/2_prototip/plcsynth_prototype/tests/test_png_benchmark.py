"""Проверки методики измерения и сквозной импорт печатных PNG без личных файлов."""
import json
import os
import time

import pytest

pytest.importorskip("PySide6.QtWidgets")
pytest.importorskip("cv2")
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage, QImageReader, QTransform
from PySide6.QtWidgets import QApplication

from experiments.png_benchmark import (
    CONTROL_LABELS, REFERENCE, control_png, counts, deslant, edits, evaluate_table, match_boxes,
    measure_row, normalized, reference_rect,
)
from plcsynth.photo_dialog import PhotoDialog
from plcsynth.synth import synthesize


@pytest.fixture(scope="module")
def qt():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize(("observed", "expected"), [
    ("Насос 12.1.1", 0), ("насос 12.1.2", 1), ("Насос 121.1", 1), ("Насоос 12.1.1", 1),
    ("  НАСОС   12.1.1 ", 0), ("", 12),
])
def test_text_distance_respects_digits_and_punctuation(observed, expected):
    a = normalized("Насос 12.1.1")
    assert edits(a, normalized(observed)) == expected


def test_block_matching_rejects_duplicate_partial_and_shifted_boxes():
    a, b = QRect(0, 0, 120, 80), QRect(0, 120, 120, 80)
    found = [QRect(2, 1, 120, 80), QRect(2, 1, 120, 80), QRect(0, 120, 45, 80)]
    matches = match_boxes([a, b], found)
    assert list(matches) == [0] and len(set(matches.values())) == 1
    assert match_boxes([a], [b]) == {}
    assert reference_rect([5, 6, 10, 12], 2) == QRect(10, 12, 10, 12)


def test_missing_row_and_suggestion_have_separate_denominators():
    def row(label, read, proposal="", status="OCR"):
        return measure_row("test", 1, 1, "DI1", label, read, proposal, status)
    rows = [row("Тест", ("", "Тест"), "DI1"), row("Тест", ("DI2", "Тест")),
            row("Тест", None, status="нет блока"), row("", ("DI1", "лишняя запись"))]
    assert counts(rows) == [3, 2, 0, 1, 2, 1, "0.0%", "33.3%"]
    assert rows[-1]["text_ok"] == 0
    assert row("", None, status="нет блока")["text_ok"] == 0
    assert row("Тест", ("DI0", "Тест"))["final_ok"] == 0


def test_reference_samples_cannot_double_count_rows():
    data = json.loads(REFERENCE.read_text("utf-8"))
    files = [p["file"] for p in data["tables"] + data["drawings"]]
    assert len(files) == len(set(files))
    for page in data["tables"]:
        for block in page["blocks"]:
            x1, y1, x2, y2 = block["box"]
            assert 0 <= x1 < x2 <= data["reference_width"] and 0 <= y1 < y2
            indices = [r[0] for r in block.get("sample", [])]
            assert len(indices) == len(set(indices))
            assert all(1 <= i <= block["rows"] for i in indices)


def test_affine_experiment_preserves_ink_at_both_image_edges(qt):
    image = QImage(100, 50, QImage.Format.Format_RGB32)
    image.fill(0xffffffff)
    for y in range(50):
        image.setPixel(0, y, 0xff000000)
        image.setPixel(99, y, 0xff000000)
    result = deslant(image)
    assert result.width() > image.width() and result.height() == 50
    assert result.pixelColor(0, 0).red() < 30
    assert min(result.pixelColor(x, 49).red() for x in range(108, result.width())) < 160


@pytest.mark.skipif(os.name != "nt", reason="Сквозной прогон использует Windows OCR и шрифты Windows")
@pytest.mark.parametrize("italic", [False, True], ids=["regular", "italic"])
def test_real_ocr_from_png_to_review_and_plc_inputs(qt, tmp_path, italic):
    path = tmp_path/"ведомость.png"
    control_png(path, italic, 1700)
    assert bytes(QImageReader.imageFormat(str(path))) == b"png"
    dialog = PhotoDialog(path)
    try:
        assert len(dialog.blocks) == 1
        dialog.module.setText("Модуль 1")
        dialog.scan()
        deadline = time.monotonic() + 70
        while dialog.pending and time.monotonic() < deadline:
            dialog.poll()
            qt.processEvents()
            time.sleep(.02)
        assert dialog.pending is None
        rows = dialog.records(dialog.signals, dialog.signal_fields)
        assert len(rows) == 8, dialog.status.text()
        assert sum(normalized(r["label"]) == normalized(s) for r, s in zip(rows, CONTROL_LABELS)) >= 4
        assert all(r["source"]["file"] == path.name and r["source"]["rect"][2] > 0 for r in rows)
        # Имитация сверки после измерения OCR. Не подмешиваем исправления в оценки чтения.
        for i, label in enumerate(CONTROL_LABELS):
            dialog.signals.item(i, 1).setText(f"DI{i+1}")
            dialog.signals.item(i, 2).setText(label)
        scheme = dialog.model("Тест PNG", {})
        result = synthesize(scheme, allow_unknown=True)
        assert result.ok and {v.address for v in result.ir.io_vars} == {f"%IX0.{i}" for i in range(8)}
    finally:
        dialog.dirty = False
        dialog.reject()


@pytest.mark.skipif(os.name != "nt", reason="Контрольный PNG использует Arial для Windows")
def test_rotated_png_and_wrong_grid_are_scored_before_ocr(qt, tmp_path):
    path = tmp_path/"поворот.png"
    block = control_png(path, False, 1700)
    assert QImage(str(path)).transformed(QTransform().rotate(90)).save(str(path))
    block["rows"] += 1
    summary, rows = evaluate_table(path, "Поворот", [block], 1700)
    assert summary["matched"] == 1 and summary["same_size"] == 0
    assert all(r["status"] == "другая сетка" and r["errors"] == r["chars"] for r in rows)


@pytest.mark.skipif(os.name != "nt", reason="Контрольный PNG использует Arial для Windows")
@pytest.mark.parametrize("fmt", [QImage.Format.Format_Grayscale8, QImage.Format.Format_RGBA8888],
                         ids=["grayscale", "opaque-rgba"])
def test_lossless_pixel_formats_preserve_table_geometry(qt, tmp_path, fmt):
    path = tmp_path/"таблица.png"
    control_png(path, False, 1700)
    original = PhotoDialog(path)
    try:
        assert QImage(str(path)).convertToFormat(fmt).save(str(path))
        converted = PhotoDialog(path)
        try:
            assert [(b.rect(), b.rows) for b in converted.blocks] == [(b.rect(), 8) for b in original.blocks]
            assert len(converted.blocks) == 1
        finally:
            converted.reject()
    finally:
        original.reject()


def test_blank_png_is_readable_but_has_no_table(qt, tmp_path):
    image = QImage(800, 600, QImage.Format.Format_RGB32)
    image.fill(0xffffffff)
    path = tmp_path/"пустой.png"
    assert image.save(str(path))
    dialog = PhotoDialog(path)
    try:
        assert not dialog.image.isNull() and not dialog.blocks
        assert dialog.signals.rowCount() == 0
    finally:
        dialog.reject()


def test_corrupt_png_is_reported_at_import(qt, tmp_path):
    path = tmp_path/"повреждён.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n")
    with pytest.raises(ValueError, match="повреждён"):
        PhotoDialog(path)
