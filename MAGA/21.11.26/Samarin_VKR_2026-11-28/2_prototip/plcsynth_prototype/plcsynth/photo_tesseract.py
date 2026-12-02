"""Локальное второе чтение русских подписей на чертежах."""
import os
import shutil
import tempfile
from contextlib import contextmanager
from itertools import groupby
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage


@contextmanager
def model_directory():
    folder = Path(__file__).with_name("tessdata").resolve()
    if os.name != "nt" or str(folder).isascii():
        yield str(folder)
        return
    # Windows builds of Tesseract can open relative paths from a Unicode working directory.
    try:
        relative = os.path.relpath(folder)
    except ValueError:  # Working directory on another drive
        relative = None
    if relative is not None and relative.isascii():
        yield relative
        return
    with tempfile.TemporaryDirectory(prefix="plcsynth-ocr-") as tmp:
        shutil.copyfile(folder / "rus.traineddata", Path(tmp) / "rus.traineddata")
        yield tmp


def russian_words(image):
    import pymupdf

    original_width, original_height = image.width(), image.height()
    if max(original_width, original_height) > 3600:
        image = image.scaled(3600, 3600, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.convertToFormat(QImage.Format.Format_RGB888).save(buffer, "PNG"):
        raise ValueError("Не удалось подготовить изображение для Tesseract.")
    pix = pymupdf.Pixmap(bytes(buffer.data()))
    pix.set_dpi(300, 300)
    with model_directory() as folder:
        pdf = pix.pdfocr_tobytes(language="rus", tessdata=folder)
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        page = doc[0]
        sx, sy = original_width / page.rect.width, original_height / page.rect.height
        words = page.get_text("words")
    return [[dict(text=text, x=x*sx, y=y*sy, w=(x2-x)*sx, h=(y2-y)*sy)
             for x, y, x2, y2, text, *_ in line]
            for _, line in groupby(words, key=lambda w: (w[5], w[6]))]
