"""Сверка сфотографированных ведомостей и электрических схем."""
import json
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QIODevice, QRect, QRectF, QSaveFile, Qt, QTimer
from PySide6.QtGui import QColor, QImageReader, QPen, QPixmap, QTransform
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QGraphicsScene,
                               QGraphicsView, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QSizePolicy, QSplitter, QTabWidget,
                               QTableWidget, QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget)

from .photo_import import drawing_tags, make_scheme, propose_channels, recognize, suggested_class, table_rows
from .photo_grid import block_atlas, column_rows, deslant, find_blocks, read_block
from .photo_tesseract import russian_words
from .model import CLASS_PARENT

IMAGES = "Фотографии (*.jpg *.jpeg *.png *.bmp *.tif *.tiff)"


def save_text(path, value):
    dest = QSaveFile(str(path))
    data = value.encode("utf-8")
    if not dest.open(QIODevice.OpenModeFlag.WriteOnly) or dest.write(data) != len(data) or not dest.commit():
        raise OSError(dest.errorString())


class SheetView(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setMinimumSize(190, 160)
        self.origin = self.mark = None
        self.auto_fit = True

    def show_image(self, image):
        self.scene().clear()
        self.mark = self.origin = None
        self.scene().addPixmap(QPixmap.fromImage(image))
        self.scene().setSceneRect(QRectF(image.rect()))
        self.fit()

    def fit(self):
        self.auto_fit = True
        self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.auto_fit and self.scene() and not self.sceneRect().isEmpty():
            self.fit()

    def wheelEvent(self, event):
        self.auto_fit = False
        if event.angleDelta().y() > 0 and self.transform().m11() < 5:
            self.scale(1.3, 1.3)
        elif event.angleDelta().y() < 0:
            self.scale(1/1.3, 1/1.3)
            sheet = self.mapFromScene(self.sceneRect()).boundingRect()
            if sheet.width() <= self.viewport().width() and sheet.height() <= self.viewport().height():
                self.fit()
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.origin = self.mapToScene(event.position().toPoint())
            self.highlight(QRectF())
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.origin is not None:
            pos = self.mapToScene(event.position().toPoint())
            self.mark.setRect(QRectF(self.origin, pos).normalized().intersected(self.sceneRect()))
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self.mouseMoveEvent(event)
        self.origin = None
        super().mouseReleaseEvent(event)

    def region(self):
        return self.mark.rect().toAlignedRect() if self.mark else self.sceneRect().toAlignedRect()

    def highlight(self, rect):
        if self.mark:
            self.scene().removeItem(self.mark)
        pen = QPen(QColor("#007c75"), 2)
        pen.setCosmetic(True)
        self.mark = self.scene().addRect(QRectF(rect), pen, QColor(22, 130, 120, 22))


def ocr_fragment(image, schematic=False):
    if max(image.width(), image.height()) > 3600:
        image = image.scaled(3600, 3600, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    with tempfile.TemporaryDirectory(prefix="plcsynth-") as folder:
        path = Path(folder) / "crop.png"
        if not image.save(str(path)):
            raise OSError("Не удалось подготовить фрагмент для OCR.")
        lines = recognize(path)
        if schematic:
            found = set(drawing_tags(" ".join(w["text"] for line in lines for w in line)))
            for line in recognize(path, "en-US"):
                tags = set(drawing_tags(" ".join(w["text"] for w in line)))
                if tags - found:
                    lines.append(line)
                    found.update(tags)
        return lines


def scan_region(image, sheet, block, straighten=False):
    if not sheet and straighten:
        image = deslant(image)
    primary = read_block(image, block, ocr_fragment) if block else ocr_fragment(image, not sheet)
    if sheet and block is None:
        return primary, [], ""
    try:
        if block:
            split = round(image.width() * block.channel_fraction)
            labels = image.copy(split, 0, image.width()-split, image.height())
            alternative = column_rows(russian_words(labels), block.rows)
        else:
            alternative = [" ".join(w["text"] for w in line) for line in russian_words(image)]
        return primary, alternative, ""
    except Exception as exc:
        return primary, [], f" Второе чтение недоступно: {exc}"


class PhotoDialog(QDialog):
    signal_fields = ("module", "channel", "label")
    link_fields = ("start", "start_class", "end", "end_class", "relation", "contact")

    def __init__(self, path, parent=None, review=None):
        super().__init__(parent)
        self.setWindowTitle("Импорт по фотографии")
        self.output = self.pending = None
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.path = self.image = None
        self.angle = 0
        self.blocks = []
        self.sources = {}
        self.tag_text = ""
        self.bases = dict((review or {}).get("base_overrides", {}))
        self.dirty = False
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        root.addLayout(top)
        self.file_label = QLabel()
        self.file_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.file_label, 1)
        self.sheet_button = self.button(top, "Другой лист…", self.other_sheet)
        self.left = self.button(top, "↶ 90°", lambda: self.rotate(-90))
        self.right = self.button(top, "↷ 90°", lambda: self.rotate(90))
        self.view = SheetView()
        self.button(top, "Лист целиком", self.view.fit)

        splitter = QSplitter()
        root.addWidget(splitter, 1)
        splitter.addWidget(self.view)
        edit = QWidget()
        panel = QVBoxLayout(edit)
        panel.setContentsMargins(3, 0, 0, 0)
        splitter.addWidget(edit)
        splitter.setStretchFactor(0, 6)
        splitter.setStretchFactor(1, 5)
        self.tabs = QTabWidget()
        panel.addWidget(self.tabs)
        self.signals, self.links = QTableWidget(), QTableWidget()
        for title, grid, headers in [
                ("Ведомость сигналов", self.signals, ["Модуль", "Канал", "Назначение"]),
                ("Связи на схеме", self.links, ["Откуда", "Класс", "Куда", "Класс", "Связь", "Контакт"])]:
            page = QWidget()
            layout = QVBoxLayout(page)
            hint = QLabel("Выделите мышью строки одного модуля с каналами и назначениями. Колесо меняет масштаб."
                          if grid is self.signals else
                          "Выделите участок цепи. Сверьте оба конца по линиям и внесите связь. Канал записывается как A1:DI1.")
            hint.setWordWrap(True)
            layout.addWidget(hint)
            bar = QHBoxLayout()
            layout.addLayout(bar)
            if grid is self.signals:
                self.block_picker = QComboBox()
                self.block_picker.currentIndexChanged.connect(self.pick_block)
                layout.insertWidget(1, self.block_picker)
                self.module = QLineEdit()
                self.module.setPlaceholderText("Модуль, например MOD-DI1")
                bar.addWidget(self.module)
                self.ocr_signals = self.button(bar, "Прочитать строки", self.scan)
            else:
                self.ocr_links = self.button(bar, "Прочитать надписи", self.scan)
                self.straighten = QCheckBox("Выпрямить курсив (12°)")
                self.straighten.setToolTip("Выделите горизонтальную строку. Вертикальную подпись сначала поверните кнопкой 90°.")
                bar.addWidget(self.straighten)
                self.words = QTextEdit()
                self.words.setReadOnly(True)
                self.words.setPlaceholderText("Здесь появятся надписи выделенного участка.")
                self.words.setMaximumHeight(80)
                layout.addWidget(self.words)
            grid.setColumnCount(len(headers))
            grid.setHorizontalHeaderLabels(headers)
            grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            grid.setAlternatingRowColors(True)
            grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
            grid.horizontalHeader().setStretchLastSection(True)
            for i in range(len(headers)-1):
                grid.setColumnWidth(i, 86)
            grid.itemChanged.connect(self.changed)
            grid.verticalHeader().sectionDoubleClicked.connect(lambda index, g=grid: self.reveal(g, index))
            grid.verticalHeader().setToolTip("Двойной щелчок по номеру строки показывает исходный фрагмент.")
            layout.addWidget(grid, 1)
            actions = QHBoxLayout()
            layout.addLayout(actions)
            self.button(actions, "+ Строка" if grid is self.signals else "+ Связь",
                        lambda checked=False, g=grid: self.add_manual(g))
            self.button(actions, "Удалить", lambda checked=False, g=grid: self.remove_rows(g))
            if grid is self.signals:
                self.button(actions, "Нумерация…", self.number_rows)
                self.button(actions, "Исправить слово…", self.replace_word)
                self.button(actions, "Вариант OCR…", self.compare_label)
            self.tabs.addTab(page, title)
        self.status = QLabel("Сверьте записи с оригиналом. Укажите известные базы в «Адреса ПЛК…». Для пустых баз программа назначит учебные адреса.")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        foot = QHBoxLayout()
        root.addLayout(foot)
        self.button(foot, "Адреса ПЛК…", self.edit_bases)
        foot.addStretch()
        self.button(foot, "Отмена", self.reject)
        self.finish = self.button(foot, "Сохранить схему и открыть…", self.save)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(100)
        area = self.screen().availableGeometry()
        if area.width() < 920:
            splitter.setOrientation(Qt.Orientation.Vertical)
        self.resize(min(1450, int(area.width()*.94)), min(900, int(area.height()*.9)))
        if path:
            self.load(path)
            self.tabs.setCurrentIndex(0 if self.blocks else 1)
        else:
            self.file_label.setText("Для сверки выберите исходный лист.")
        if review:
            for grid, field in [(self.signals, "signals"), (self.links, "links")]:
                for row in review.get(field, []):
                    self.append(grid, row, row.get("source", {}))
        self.dirty = False

    @staticmethod
    def button(layout, text, slot):
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(slot)
        layout.addWidget(button)
        return button

    def changed(self, *_):
        self.dirty = True

    def load(self, path, *, orient=True):
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        image = reader.read()
        if image.isNull():
            raise ValueError(f"{path.name}: {reader.errorString()}")
        self.path, self.angle = path, 0
        self.module.clear()
        self.sources[path.name] = path
        if orient and image.height() > image.width():
            rotated = image.transformed(QTransform().rotate(-90))
            rotated_blocks = find_blocks(rotated)
            if rotated_blocks:
                image, self.angle = rotated, 270
        self.blocks = rotated_blocks if self.angle == 270 else find_blocks(image)
        self.image = image
        self.file_label.setText(path.name)
        self.file_label.setToolTip(str(path))
        self.words.clear()
        self.tag_text = ""
        self.view.show_image(self.image)
        self.update_blocks()

    def update_blocks(self):
        self.block_picker.blockSignals(True)
        self.block_picker.clear()
        self.block_picker.addItem("Выделить строки мышью")
        for i, block in enumerate(self.blocks, 1):
            self.block_picker.addItem(f"Блок {i} на листе · строк: {block.rows}")
        self.block_picker.blockSignals(False)
        self.block_picker.setVisible(bool(self.blocks))
        if self.blocks:
            self.block_picker.setCurrentIndex(1)

    def pick_block(self, index):
        if index > 0:
            self.module.clear()
            self.view.highlight(self.blocks[index-1].rect())
        else:
            self.view.show_image(self.image)

    def other_sheet(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Выбрать фотографию", str(self.path.parent) if self.path else "", IMAGES)
        if filename:
            try:
                self.load(Path(filename))
            except ValueError as exc:
                QMessageBox.warning(self, "Фотография", str(exc))

    def rotate(self, degrees):
        if self.image is not None:
            self.angle = (self.angle + degrees) % 360
            self.image = self.image.transformed(QTransform().rotate(degrees))
            self.view.show_image(self.image)
            self.words.clear()
            self.tag_text = ""
            self.blocks = find_blocks(self.image)
            self.update_blocks()

    def reveal(self, grid, index):
        source = grid.item(index, 0).data(Qt.ItemDataRole.UserRole) or {}
        name = source.get("file")
        if not name or not source.get("rect"):
            return
        path = self.sources.get(name)
        if path is None:
            filename, _ = QFileDialog.getOpenFileName(self, "Выберите исходный лист " + name, "", IMAGES)
            if not filename:
                return
            path = Path(filename)
            if path.name != name:
                self.status.setText("Строка привязана к файлу " + name)
                return
        try:
            self.load(path, orient=False)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.rotate(source.get("rotation", 0))
        rect = QRect(*source["rect"])
        self.view.highlight(rect)
        self.view.auto_fit = False
        self.view.fitInView(QRectF(rect.adjusted(-20, -40, 20, 40)), Qt.AspectRatioMode.KeepAspectRatio)

    def source(self):
        if self.path is None:
            return {}
        rect = self.view.region()
        return {"file": self.path.name, "rotation": self.angle,
                "rect": [rect.x(), rect.y(), rect.width(), rect.height()]}

    def scan(self):
        if self.pending is not None or self.image is None:
            return
        sheet = self.tabs.currentIndex() == 0
        module = self.module.text().strip()
        if sheet and (not module or not self.view.mark):
            self.status.setText("Введите обозначение модуля и выделите строки этого модуля на фотографии.")
            return
        rect = self.view.region()
        if rect.width() < 12 or rect.height() < 12:
            self.status.setText("Выделите участок большего размера.")
            return
        block = next((b for b in self.blocks if sheet and rect == b.rect()), None)
        self.scan_context = sheet, module, self.source(), block
        image = block_atlas(self.image, block) if block else self.image.copy(rect)
        self.pending = self.executor.submit(scan_region, image, sheet, block, self.straighten.isChecked())
        self.busy(True)
        self.status.setText("Распознаётся выделенный фрагмент…")

    def busy(self, state):
        for widget in (self.tabs, self.view, self.sheet_button, self.left, self.right, self.finish):
            widget.setEnabled(not state)

    def poll(self):
        if self.pending is None or not self.pending.done():
            return
        done, self.pending = self.pending, None
        self.busy(False)
        try:
            lines, alternative, warning = done.result()
        except Exception as exc:
            self.status.setText(f"{exc} Можно внести данные вручную.")
            return
        sheet, module, source, block = self.scan_context
        if sheet:
            rows = lines if block else table_rows(lines)
            suggested = propose_channels(rows) if block else {}
            for i, (channel, label) in enumerate(rows):
                origin = dict(source, ocr_channel=channel, ocr_label=label)
                if block:
                    if alternative:
                        origin["alternative_label"] = alternative[i]
                    tl, tr, br, bl = block.quad
                    p = tl + (bl-tl)*i/block.rows
                    q = tr + (br-tr)*i/block.rows
                    r = tl + (bl-tl)*(i+1)/block.rows
                    s = tr + (br-tr)*(i+1)/block.rows
                    x, y = min(p[0], r[0]), min(p[1], q[1])
                    origin["rect"] = [int(x), int(y), int(max(q[0], s[0])-x+1), int(max(r[1], s[1])-y+1)]
                if i in suggested:
                    origin["suggested_channel"] = suggested[i]
                self.append(self.signals, dict(module=module, channel=suggested.get(i, channel), label=label), origin)
            self.status.setText(f"Строк: {len(rows)}. Жёлтые каналы предложены по соседним номерам. Сверьте значения и удалите резерв. Двойной щелчок по номеру строки покажет оригинал.")
        else:
            self.tag_text = "\n".join(" ".join(w["text"] for w in line) for line in lines)
            self.words.setPlainText(f"Windows OCR\n{self.tag_text}\n\nTesseract (русский)\n"
                                    + ("\n".join(alternative) or "—"))
            self.status.setText(f"Строк текста: {len(lines)}. Внесите соединения кнопкой «+ Связь».")
        if warning:
            self.status.setText(self.status.text() + warning)

    def append(self, grid, row, source):
        fields = self.signal_fields if grid is self.signals else self.link_fields
        idx = grid.rowCount()
        grid.insertRow(idx)
        for col, field in enumerate(fields):
            item = QTableWidgetItem(row.get(field, ""))
            grid.setItem(idx, col, item)
        grid.item(idx, 0).setData(Qt.ItemDataRole.UserRole, source)
        grid.item(idx, 0).setToolTip(source.get("file", ""))
        if grid is self.signals and source.get("alternative_label"):
            alternative = source["alternative_label"]
            primary = source.get("ocr_label", "")
            if alternative != primary:
                hint = "Вариант Tesseract: " + alternative
                groups = r"\d+(?:[.,/-]\d+)*"
                if re.findall(groups, primary) != re.findall(groups, alternative):
                    grid.item(idx, 2).setBackground(QColor("#ffe3c2"))
                    hint += "\nЧисла в двух чтениях различаются. Сверьте обозначение с фотографией."
                grid.item(idx, 2).setToolTip(hint)
        if grid is self.signals and source.get("suggested_channel"):
            grid.item(idx, 1).setBackground(QColor("#fff0b3"))
            grid.item(idx, 1).setToolTip("Номер предложен по соседним каналам. Сверьте по листу.")
        self.changed()

    def add_manual(self, grid):
        if grid is self.signals:
            row = {"module": self.module.text().strip()}
        else:
            row = {}
            options = drawing_tags(self.tag_text)
            for record in self.records(self.links, self.link_fields):
                options.extend([record["start"], record["end"]])
            endpoints = ["", *dict.fromkeys(filter(None, options))]
            for label, field, kind in [("Откуда", "start", "start_class"), ("Куда", "end", "end_class")]:
                text, ok = QInputDialog.getItem(self, "Соединение", label + " (выберите или введите обозначение)", endpoints, 0, True)
                if not ok or not text.strip():
                    return
                options = ["Канал", *sorted(CLASS_PARENT), "CircuitBreaker"]
                suggested = suggested_class(text.strip())
                cls, ok = QInputDialog.getItem(self, text, "Класс элемента", options,
                                               options.index(suggested) if suggested in options else options.index("Component"), True)
                if not ok:
                    return
                row[field], row[kind] = text.strip(), cls
            relations = ["wire — провод", "drives — управляет", "feedback — обратная связь"]
            rel, ok = QInputDialog.getItem(self, "Соединение", "Тип связи", relations, 0, False)
            if not ok:
                return
            row["relation"] = rel.split()[0]
            if row["relation"] == "feedback":
                contact, ok = QInputDialog.getItem(self, "Обратная связь", "Контакт обратной связи", ["NO", "NC"], 0, False)
                if not ok:
                    return
                row["contact"] = contact
        self.append(grid, row, self.source())
        grid.scrollToBottom()

    def remove_rows(self, grid):
        for idx in sorted((i.row() for i in grid.selectionModel().selectedRows()), reverse=True):
            grid.removeRow(idx)
            self.changed()

    def compare_label(self):
        i = self.signals.currentRow()
        if i < 0:
            self.status.setText("Выберите строку ведомости.")
            return
        source = self.signals.item(i, 0).data(Qt.ItemDataRole.UserRole) or {}
        alternative = source.get("alternative_label")
        if not alternative:
            self.status.setText("Для этой строки нет второго варианта чтения.")
            return
        item = self.signals.item(i, 2)
        if item.text() == alternative:
            self.status.setText("Второе чтение совпадает с текущим назначением.")
            return
        self.reveal(self.signals, i)
        answer = QMessageBox.question(self, "Заменить назначение?",
                                      f"Текущее значение: {item.text()}\nTesseract: {alternative}\n\nПринять вариант Tesseract?",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            item.setText(alternative)

    def replace_word(self):
        grid = self.signals
        if not grid.rowCount():
            self.status.setText("Сначала прочитайте строки ведомости.")
            return
        original, ok = QInputDialog.getText(self, "Исправление OCR", "Какое слово заменить в назначениях?")
        if not ok:
            return
        replacement, ok = QInputDialog.getText(self, "Исправление OCR", "Правильное написание")
        if not ok:
            return
        original, replacement = original.strip(), replacement.strip()
        if not (original.isalpha() and replacement.isalpha()):
            self.status.setText("Введите по одному слову из букв. Номера и обозначения редактируются в строке.")
            return
        pattern = re.compile(r"(?<!\w)(?<!\w[./-])" + re.escape(original) + r"(?!\w|[./-]\w)")
        selected = grid.currentRow()
        if selected >= 0:
            sheet = (grid.item(selected, 0).data(Qt.ItemDataRole.UserRole) or {}).get("file")
        else:
            sheet = self.path.name if self.path else None
        if not sheet:
            self.status.setText("Для замены выберите строку с исходным листом.")
            return
        changes = []
        for i in range(grid.rowCount()):
            if (grid.item(i, 0).data(Qt.ItemDataRole.UserRole) or {}).get("file") != sheet:
                continue
            before = grid.item(i, 2).text()
            after = pattern.sub(replacement, before)
            if before != after:
                changes.append((i, before, after))
        if not changes:
            self.status.setText("Такого отдельного слова с этим регистром в назначениях нет.")
            return
        preview = QMessageBox(self)
        preview.setWindowTitle("Замена в назначениях")
        preview.setText(f"Лист {sheet}. Заменить «{original}» на «{replacement}» в {len(changes)} строках?")
        preview.setInformativeText("Первое изменение: " + changes[0][2])
        preview.setDetailedText("\n\n".join(f"{i+1}. {a}\n→ {b}" for i, a, b in changes))
        preview.setStandardButtons(QMessageBox.StandardButton.Apply | QMessageBox.StandardButton.Cancel)
        preview.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if preview.exec() == QMessageBox.StandardButton.Apply:
            for i, _, after in changes:
                grid.item(i, 2).setText(after)
            self.status.setText(f"Обновлено строк: {len(changes)}.")

    def number_rows(self):
        selected = sorted(i.row() for i in self.signals.selectionModel().selectedRows())
        if not selected:
            self.status.setText("Выделите строки одного модуля для последовательной нумерации.")
            return
        if len({self.signals.item(i, 0).text() for i in selected}) != 1 or selected[-1]-selected[0]+1 != len(selected):
            self.status.setText("Для нумерации выберите подряд идущие строки одного модуля.")
            return
        kind, ok = QInputDialog.getItem(self, "Каналы", "Тип по ведомости", ["DI", "DO", "AI", "AO"], 0, False)
        if not ok:
            return
        if len(selected) > 64:
            self.status.setText("Один модуль поддерживает до 64 каналов.")
            return
        start, ok = QInputDialog.getInt(self, "Каналы", f"Первый номер для {len(selected)} выбранных строк", 1, 1, 65-len(selected))
        if ok:
            for offset, idx in enumerate(selected):
                self.signals.item(idx, 1).setText(f"{kind}{start + offset}")

    def records(self, grid, fields):
        return [dict(zip(fields, (grid.item(idx, c).text().strip() for c in range(len(fields)))),
                     source=grid.item(idx, 0).data(Qt.ItemDataRole.UserRole)) for idx in range(grid.rowCount())]

    def model(self, title, bases):
        return make_scheme(title, self.records(self.signals, self.signal_fields),
                           self.records(self.links, self.link_fields), bases)

    def edit_bases(self):
        try:
            modules = self.model("Адреса", {})["modules"]
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        if not modules:
            self.status.setText("Сначала укажите хотя бы один канал ПЛК.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Базовые адреса модулей")
        layout = QVBoxLayout(dialog)
        hint = QLabel("Введите базу из конфигурации ПЛК. Для DI/DO это номер байта, для AI/AO — индекс слова. Пустая база назначается автоматически.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        grid = QTableWidget(len(modules), 3)
        grid.setHorizontalHeaderLabels(["Модуль", "Тип", "База"])
        layout.addWidget(grid)
        keys = []
        for i, mod in enumerate(modules):
            key = mod["kind"] + ":" + mod["source_module"].casefold()
            keys.append(key)
            for col, value in enumerate((mod["source_module"], mod["kind"], str(self.bases.get(key, "")))):
                item = QTableWidgetItem(value)
                if col < 2:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                grid.setItem(i, col, item)
        def apply_bases():
            try:
                bases = {k: int(grid.item(i, 2).text().strip()) for i, k in enumerate(keys) if grid.item(i, 2).text().strip()}
                self.model("Адреса", bases)
            except ValueError as exc:
                QMessageBox.warning(dialog, "Проверьте базы", str(exc))
                return
            self.bases = bases
            self.changed()
            dialog.accept()
        self.button(layout, "Применить", apply_bases)
        dialog.exec()

    def save(self):
        try:
            self.model("Проверка", self.bases)
            filename, _ = QFileDialog.getSaveFileName(self, "Сохранить сверенную схему", "photo_scheme.json", "Схема (*.json)")
            if not filename:
                return
            output = Path(filename)
            data = self.model(output.stem, self.bases)
            save_text(output, json.dumps(data, ensure_ascii=False, indent=2))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Сверка схемы", str(exc))
            return
        self.output = output
        self.accept()

    def reject(self):
        if self.dirty and QMessageBox.question(self, "Закрыть импорт?", "Закрыть без сохранения введённых данных?") != QMessageBox.StandardButton.Yes:
            return
        super().reject()

    def done(self, result):
        self.timer.stop()
        self.executor.shutdown(wait=False, cancel_futures=True)
        super().done(result)
