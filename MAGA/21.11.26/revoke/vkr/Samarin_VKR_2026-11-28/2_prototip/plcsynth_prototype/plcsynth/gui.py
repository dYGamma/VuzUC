"""Настольное окно для просмотра схем и результатов синтеза."""
from __future__ import annotations

import json
import os
import tempfile
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QFontDatabase, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QInputDialog, QLabel, QListWidget, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QSizePolicy, QTabWidget, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from .table_import import read_tables
from .photo_dialog import PhotoDialog, save_text
from .model import CLASS_PARENT
from zipfile import ZIP_DEFLATED, ZipFile

from .patterns_ext import EXTENDED_LIBRARY
from .synth import SynthesisResult, synthesize

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = [
    ("Двигатель прямого пуска", "schemes/01_motor_direct.json"),
    ("Дренажная насосная станция", "schemes/02_pump_station.json"),
    ("Отсечной клапан", "schemes/03_valve.json"),
    ("Вентилятор с ПЧ", "schemes/04_fan_vfd.json"),
    ("Контроль уровня в резервуаре", "schemes/05_tank_level.json"),
    ("Ленточный конвейер", "schemes/06_conveyor.json"),
    ("Реверсивный двигатель", "schemes/07_reversing_motor.json"),
    ("Пуск «звезда — треугольник»", "schemes/08_star_delta.json"),
    ("Канализационная насосная станция", "schemes/09_sewage_pump_station.json"),
    ("Линия конвейеров", "schemes/10_conveyor_line.json"),
    ("Индивидуальный тепловой пункт", "schemes/11_heat_substation.json"),
    ("Установка приготовления раствора", "schemes/12_mixing_unit.json"),
    ("Импорт из Excel", "demo/motor_import.xlsx"),
    ("Импорт из PDF", "demo/motor_import.pdf"),
    ("Новый механизм", "demo/new_device.json"),
    ("Ошибка подключения поплавка", "demo/broken_signal.json"),
    ("Пересечение адресов модулей", "demo/broken_address.json"),
]


def run_scheme(path: Path, extended: bool, mappings=None):
    if path.suffix.lower() in {".xlsx", ".pdf"}:
        data = read_tables(path)
        source = json.dumps(data, ensure_ascii=False, indent=2)
    else:
        source = path.read_text(encoding="utf-8-sig")
        data = json.loads(source)
    if mappings and isinstance(data, dict) and isinstance(data.get("devices"), list):
        for device in data["devices"]:
            if isinstance(device, dict) and isinstance(device.get("class"), str):
                base = mappings.get(device["class"])
                if base and "base_class" not in device:
                    device["base_class"] = base
        source = json.dumps(data, ensure_ascii=False, indent=2)
    result = synthesize(data, library=EXTENDED_LIBRARY if extended else None, allow_unknown=True)
    return source, result


def save_bundle(path: Path, result: SynthesisResult):
    name = result.report["scheme"]
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        staging = Path(tmp.name)
    try:
        with ZipFile(staging, "w", ZIP_DEFLATED) as archive:
            archive.writestr(f"{name}.st", result.st_code)
            archive.writestr(f"{name}.xml", result.plcopen_xml)
            archive.writestr(f"{name}.report.json", json.dumps(result.report, ensure_ascii=False, indent=2))
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)


HELP = {
    "Привязки": "Раскройте устройство, чтобы увидеть адреса входов и выходов ПЛК и назначение каждого сигнала.",
    "Код ST": "Текст программы на языке Structured Text. Здесь видны объявления сигналов и вызовы блоков оборудования.",
    "PLCopen XML": "Та же программа в формате обмена между инженерными средами. Этот файл предназначен для импорта в среду разработки ПЛК.",
    "Исходная схема": "Данные, по которым собрана программа: модули, аппараты и соединения. Для Excel и PDF здесь показан результат импорта.",
    "Диагностика": "Что удалось проверить и какие места требуют внимания. Код сообщения помогает найти правило, а обозначения — аппарат на схеме.",
}

STYLE = """
QMainWindow, QWidget#main { background: #f2f5f3; color: #192f2c; }
QFrame#rail { background: #183c36; }
QLabel#brand { color: #effbf6; font-size: 19pt; font-weight: 700; }
QLabel#library { color: #add5c5; font-weight: 600; }
QListWidget { background: transparent; color: #e4f2eb; border: 0; outline: 0; }
QListWidget::item { padding: 6px 5px; }
QListWidget::item:selected { background: #bae2ce; color: #15362d; border-radius: 4px; }
QLabel#title { font-size: 17pt; font-weight: 600; color: #173c32; }
QLabel#summary { font-weight: 600; color: #19523f; }
QLabel#hint, QLabel#file { color: #445e55; }
QPushButton { background: #fff; color: #183b31; border: 1px solid #b2c4b8; padding: 6px 13px; border-radius: 5px; }
QPushButton:hover { background: #e5f1e9; }
QPushButton#primary { background: #225d47; color: white; border-color: #225d47; }
QPushButton#primary:hover { background: #307557; }
QPushButton:disabled { color: #718179; background: #e9edea; }
QPushButton:focus, QListWidget:focus, QComboBox:focus { border: 1px solid #588c72; }
QTabWidget::pane { border: 1px solid #bdcec3; background: white; }
QTabBar::tab { background: #e2eae4; padding: 6px 9px; color: #324e40; }
QTabBar::tab:selected { background: white; border-top: 2px solid #397956; }
QTreeWidget, QPlainTextEdit { background: white; color: #173128; border: 0; }
QTreeWidget::item { padding: 4px; }
QHeaderView::section { padding: 5px; background: #ecf1ed; color: #214335; border: 0; }
"""


class Workbench(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("PLC Synth · Программы ПЛК")
        self.paths = [ROOT / file for _, file in EXAMPLES]
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.pending = self.result = None
        self.mappings = {}
        self.setStyleSheet(STYLE)
        main = QWidget(objectName="main")
        self.setCentralWidget(main)
        body = QHBoxLayout(main)
        body.setContentsMargins(0, 0, 0, 0)
        self.rail = QFrame(objectName="rail")
        side = QVBoxLayout(self.rail)
        side.setContentsMargins(16, 20, 12, 14)
        side.addWidget(QLabel("PLC Synth", objectName="brand"))
        side.addWidget(QLabel("Схемы автоматизации", objectName="library"))
        self.catalog = QListWidget()
        self.catalog.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.catalog.setTextElideMode(Qt.TextElideMode.ElideRight)
        side.addWidget(self.catalog, 1)
        body.addWidget(self.rail)
        self.rail.setFixedWidth(self.fontMetrics().horizontalAdvance("Дренажная насосная станция") + 65)

        panel = self.panel = QVBoxLayout()
        panel.setContentsMargins(18, 14, 18, 12)
        panel.setSpacing(8)
        body.addLayout(panel, 1)
        nav = QHBoxLayout()
        self.picker = QComboBox()
        self.picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.picker.setAccessibleName("Выбор схемы")
        for label, file in EXAMPLES:
            self.catalog.addItem(label)
            self.catalog.item(self.catalog.count()-1).setToolTip(label)
            self.picker.addItem(label)
        nav.addWidget(self.picker, 1)
        self.file = QLabel(objectName="file")
        self.file.setMinimumWidth(0)
        self.file.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        nav.addWidget(self.file, 1)
        open_button = QPushButton("Открыть файл…")
        open_button.clicked.connect(self.open_file)
        nav.addWidget(open_button)
        panel.addLayout(nav)

        self.title = QLabel(objectName="title")
        self.title.setWordWrap(True)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        panel.addWidget(self.title)
        self.actions = QGridLayout()
        self.extended = QCheckBox("Расширенная библиотека")
        self.extended.setToolTip("Добавляет шаблоны для реверсивного двигателя, пуска «звезда — треугольник» и лампы.")
        self.run = QPushButton("Собрать программу", objectName="primary")
        self.run.setToolTip("Проверить схему и создать по ней код ПЛК. Горячая клавиша F5.")
        self.save = QPushButton("Экспорт…")
        menu = QMenu(self.save)
        for label, ext in [("Программа Structured Text (.st)…", "st"), ("Проект PLCopen (.xml)…", "xml"),
                           ("Архив с программой и отчётом (.zip)…", "zip")]:
            menu.addAction(label).triggered.connect(lambda checked=False, fmt=ext: self.export(fmt))
        self.save.setMenu(menu)
        self.actions.setColumnStretch(2, 1)
        panel.addLayout(self.actions)
        self.summary = QLabel(objectName="summary")
        self.summary.setWordWrap(True)
        details = QHBoxLayout()
        details.addWidget(self.summary, 1)
        self.map_button = QPushButton("Сопоставить тип…")
        self.map_button.setToolTip("Выбрать известный базовый класс для нового оборудования в этой схеме.")
        self.map_button.clicked.connect(self.map_type)
        details.addWidget(self.map_button)
        self.review_button = QPushButton("Сверить по фото…")
        self.review_button.clicked.connect(self.edit_review)
        details.addWidget(self.review_button)
        panel.addLayout(details)
        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setDocumentMode(True)
        panel.addWidget(self.tabs, 1)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["Аппарат / адрес", "Блок / переменная", "Назначение"])
        self.tree.setAlternatingRowColors(True)
        self.pages = {}
        for name, hint in HELP.items():
            page = QWidget()
            layout = QVBoxLayout(page)
            layout.setContentsMargins(10, 8, 10, 8)
            caption = QLabel(hint, objectName="hint")
            caption.setWordWrap(True)
            layout.addWidget(caption)
            if name == "Привязки":
                layout.addWidget(self.tree, 1)
            else:
                editor = QPlainTextEdit()
                editor.setReadOnly(True)
                editor.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
                if name != "Диагностика":
                    editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
                self.pages[name] = editor
                layout.addWidget(editor, 1)
            self.tabs.addTab(page, name)
        self.status = QLabel()
        self.status.setWordWrap(True)
        panel.addWidget(self.status)
        self.catalog.setCurrentRow(0)
        self.catalog.currentRowChanged.connect(self.choose)
        self.picker.currentIndexChanged.connect(self.choose)
        self.run.clicked.connect(self.start)
        self.extended.toggled.connect(self.start)
        QShortcut(QKeySequence.StandardKey.Open, self, activated=self.open_file)
        QShortcut(QKeySequence("F5"), self, activated=self.start)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(60)
        area = self.screen().availableGeometry()
        self.resize(min(1560, int(area.width() * .92)), min(1000, int(area.height() * .89)))
        self.adapt()
        self.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "save"):
            self.adapt()

    def adapt(self):
        compact = self.width() < 1130
        short = self.height() < 490
        self.title.setVisible(not (short and compact))
        self.panel.setContentsMargins(12 if compact else 18, 5 if short else 14,
                                      12 if compact else 18, 5 if short else 12)
        self.panel.setSpacing(3 if short else 8)
        self.rail.setVisible(not compact)
        self.picker.setVisible(compact)
        self.file.setVisible(not compact)
        narrow = self.width() < 540
        self.actions.addWidget(self.extended, 0, 0, 1, 2 if narrow else 1)
        self.actions.addWidget(self.run, int(narrow), 0 if narrow else 1)
        self.actions.addWidget(self.save, int(narrow), 3)
        table_width = self.width() - (0 if compact else self.rail.width()) - 80
        self.tree.setColumnWidth(0, max(120, int(table_width * .30)))
        self.tree.setColumnWidth(1, max(130, int(table_width * .32)))

    def choose(self, index):
        if index < 0:
            return
        for widget, setter in [(self.catalog, self.catalog.setCurrentRow), (self.picker, self.picker.setCurrentIndex)]:
            widget.blockSignals(True)
            setter(index)
            widget.blockSignals(False)
        self.start()

    def open_file(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Открыть схему или ведомости", "",
                                                   "Схемы, таблицы и фото (*.json *.xlsx *.pdf *.jpg *.jpeg *.png *.bmp *.tif *.tiff)")
        if not filename:
            return
        path = Path(filename)
        if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}:
            self.open_photo(path)
            return
        self.select_path(path)

    def select_path(self, path):
        if path not in self.paths:
            self.paths.append(path)
            self.catalog.addItem(path.name)
            self.picker.addItem(path.name)
        self.choose(self.paths.index(path))

    def edit_review(self):
        data = json.loads(self.pages["Исходная схема"].toPlainText())
        self.open_photo(None, data["photo_review"])

    def open_photo(self, path, review=None):
        try:
            dialog = PhotoDialog(path, self, review)
        except ValueError as exc:
            QMessageBox.warning(self, "Фотография", str(exc))
            return
        if dialog.exec() and dialog.output:
            self.select_path(dialog.output)
        dialog.deleteLater()

    def start(self):
        if self.pending is not None:
            self.pending.cancel()
        self.result = None
        self.map_button.hide()
        self.review_button.hide()
        self.save.setEnabled(False)
        path = self.paths[self.catalog.currentRow()]
        self.file.setText(path.name)
        self.file.setToolTip(str(path))
        self.title.setText(self.picker.currentText())
        self.summary.setText("Собираем программу…")
        self.status.clear()
        self.tree.clear()
        for editor in self.pages.values():
            editor.clear()
        self.pending = self.executor.submit(run_scheme, path, self.extended.isChecked(), dict(self.mappings.get(path, {})))

    def map_type(self):
        if self.result is None:
            return
        path = self.paths[self.catalog.currentRow()]
        overrides = self.mappings.setdefault(path, {})
        names = sorted({d["class"] for d in self.result.report.get("custom_devices", [])
                        if not d["base_class"] or d["class"] in overrides})
        if not names:
            return
        cls, ok = QInputDialog.getItem(self, "Классы этой схемы", "Какой тип сопоставить?", names, 0, False)
        if not ok:
            return
        choices = ["Оставить только сигналы", *sorted(CLASS_PARENT)]
        current = choices.index(overrides[cls]) if cls in overrides else 0
        base, ok = QInputDialog.getItem(self, cls, "Базовый класс для этого файла в текущем сеансе:",
                                        choices, current, False)
        if ok:
            if base == choices[0]:
                overrides.pop(cls, None)
            else:
                overrides[cls] = base
            self.start()

    def poll(self):
        if self.pending is None or not self.pending.done():
            return
        done, self.pending = self.pending, None
        try:
            source, result = done.result()
        except Exception as exc:
            self.summary.setText("Проверьте исходный файл")
            self.pages["Диагностика"].setPlainText(str(exc))
            self.tabs.setCurrentIndex(4)
            return
        self.result = result
        self.pages["Исходная схема"].setPlainText(source)
        model = json.loads(source)
        review = model.get("photo_review") if isinstance(model, dict) else None
        self.review_button.setVisible(isinstance(review, dict) and "signals" in review and "links" in review)
        self.pages["Диагностика"].setPlainText("\n\n".join(map(str, result.diagnostics)) or "Замечаний нет.")
        if not result.st_code:
            self.summary.setText("Проверьте описание схемы")
            self.tabs.setCurrentIndex(4)
            return
        rep = result.report
        overrides = self.mappings.get(self.paths[self.catalog.currentRow()], {})
        self.map_button.setVisible(any(not d["base_class"] or d["class"] in overrides
                                       for d in rep.get("custom_devices", [])))
        self.title.setText(rep["title"])
        self.pages["Код ST"].setPlainText(result.st_code)
        self.pages["PLCopen XML"].setPlainText(result.plcopen_xml)
        s = rep["stats"]
        total = s["channels_occupied"]
        coverage = f"{s['channels_recognized']} из {total} ({s['channel_coverage']:.1%})".replace(".", ",") if total else "нет занятых каналов"
        self.summary.setText(f"Каналы с шаблоном: {coverage}     ·     Блоки: {len(rep['instances'])}")
        for inst in rep["instances"]:
            parent = QTreeWidgetItem(self.tree, [inst["name"], inst["fb"], inst["variant"]])
            for io in inst["io"]:
                QTreeWidgetItem(parent, [io["address"], io["port"], "С инверсией" if io["invert"] else "Прямой сигнал"])
        variables = {var.name: var for var in result.ir.io_vars}
        for group in rep["unrecognized"]:
            parent = QTreeWidgetItem(self.tree, [", ".join(group["devices"]), "Только сигналы", group["reason"]])
            for name in group["variables"]:
                var = variables[name]
                QTreeWidgetItem(parent, [var.address, name, f"{var.channel} · {var.iec_type}"])
        if self.tree.topLevelItemCount():
            self.tree.topLevelItem(0).setExpanded(True)
        errors = sum(d.level in ("fatal", "error") for d in result.diagnostics)
        warnings = sum(d.level == "warning" for d in result.diagnostics)
        state = "Программа собрана"
        if not result.ok:
            state = "Ошибка проверки ST"
        elif errors or rep["unrecognized"]:
            state = "Собрано частично"
        self.status.setText(f"{state}    ·    Ошибок: {errors}    ·    Предупреждений: {warnings}")
        if errors:
            self.tabs.setCurrentIndex(4)
        elif self.tabs.currentIndex() == 4 and not result.diagnostics:
            self.tabs.setCurrentIndex(0)
        self.save.setEnabled(True)

    def export(self, fmt="st"):
        if not self.result or not self.result.st_code:
            return
        formats = {"st": "Программа Structured Text (*.st)", "xml": "Проект PLCopen XML (*.xml)", "zip": "ZIP-архив (*.zip)"}
        filename, _ = QFileDialog.getSaveFileName(self, "Экспорт — " + formats[fmt],
                                                  self.result.report["scheme"] + "." + fmt, formats[fmt])
        if filename:
            try:
                if fmt == "zip":
                    save_bundle(Path(filename), self.result)
                else:
                    save_text(filename, self.result.st_code if fmt == "st" else self.result.plcopen_xml)
            except OSError as exc:
                QMessageBox.warning(self, "Ошибка сохранения", str(exc))
            else:
                self.status.setText("Сохранено: " + filename)

    def closeEvent(self, event):
        self.timer.stop()
        self.executor.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)


def launch():
    app = QApplication(sys.argv[:1])
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    app.setStyle("Fusion")
    font = QFont("Segoe UI", 10)
    app.setFont(font)
    window = Workbench()
    window.show()
    return app.exec()
