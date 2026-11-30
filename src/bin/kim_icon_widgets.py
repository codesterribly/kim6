"""Native controls and display-only canvases for the icon-set dialogs."""
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QTableWidget, QToolButton,
    QVBoxLayout, QWidget,
)

import kim_icon_core as core
from kim_dialog_buttons import style_button, style_button_box
from kim_icon_formats import ICNS_TYPES
from kim_review_ui import set_exact

TARGETS = (
    ('website', 'Website favicons (browser tabs)'),
    ('pwa', 'Progressive web app (PWA)'),
    ('apple-touch', 'Apple touch icon'),
    ('linux', 'Linux / KDE'),
    ('windows', 'Windows'),
    ('macos', 'macOS'),
    ('custom', 'Custom sizes'),
)

TARGET_DESCRIPTIONS = {
    'website': 'Browser tabs and bookmarks',
    'pwa': 'Installable web applications',
    'apple-touch': 'iPhone and iPad Home Screen',
    'linux': 'Linux desktop icons',
    'windows': 'Windows application icons',
    'macos': 'macOS application icons',
    'custom': 'User-defined PNG and ICO dimensions',
}
RETINA_TYPES = {b'ic11', b'ic12', b'ic13', b'ic14'}


def dimensions(width, height):
    return f'{width:g} × {height:g}'


def field(text=''):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setMinimumWidth(0)
    return label


def heading(text):
    label = field(text)
    font = label.font()
    font.setBold(True)
    label.setFont(font)
    return label


def rule():
    line = QFrame()
    line.setFrameShape(QFrame.Shape.HLine)
    return line


def combo(options):
    result = QComboBox()
    for text, value in options:
        result.addItem(text, value)
    return result


def representation(tag, pixels):
    if tag in RETINA_TYPES:
        return f'{pixels // 2} × {pixels // 2} @2x ({pixels} px)'
    return f'{pixels} × {pixels}'


class ActualSizeStrip(QScrollArea):
    """Allow smaller windows to scroll through full-size pixels."""

    def __init__(self, content, *, max_edge):
        super().__init__()
        self.setWidget(content)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setAccessibleName('Actual-size previews')
        chrome = self.fontMetrics().height() + 24
        self.setFixedHeight(max_edge + chrome)
        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def sizeHint(self):
        return QSize(360, self.maximumHeight())

    def minimumSizeHint(self):
        return QSize(100, self.minimumHeight())



class IconCanvas(QWidget):
    """Paint trusted PNG previews in logical pixels using the native Qt palette."""

    def __init__(self, name, *, actual=False, limit_enlargement=False):
        super().__init__()
        self.setAccessibleName(name)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(92 if not actual else 1)
        self.image = QImage()
        self.background = 'transparent'
        self.mask = 'square'
        self.guide = False
        self.actual = actual
        self.limit_enlargement = limit_enlargement
        self._data = None
        self.message = 'No preview'

    def set_image(self, data=None, message='No preview'):
        if data != self._data or (data is None and not self.image.isNull()):
            self._data = data
            self.image = QImage.fromData(data, 'PNG') if data else QImage()
        self.message = message
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        base = self.palette().color(QPalette.ColorRole.Base)
        mid = self.palette().color(QPalette.ColorRole.Mid)
        if not self.actual:
            painter.fillRect(self.rect(), base)
            painter.setPen(mid)
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))

        inset = 2 if self.actual else 5
        inner = QRectF(self.rect()).adjusted(
            inset, inset, -inset, -inset)
        if self.image.isNull():
            painter.setPen(self.palette().color(QPalette.ColorRole.PlaceholderText))
            painter.drawText(inner, int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap), self.message)
            return
        width, height = self.image.width(), self.image.height()
        factor = 1 if self.actual else min(inner.width() / width, inner.height() / height)
        if self.limit_enlargement:
            factor = min(1, factor)
        target = QRectF(0, 0, width * factor, height * factor)
        target.moveCenter(inner.center())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, not self.actual)
        clip = QPainterPath()
        if self.mask == 'circle':
            clip.addEllipse(target)
        elif self.mask == 'rounded':
            radius = min(target.width(), target.height()) * .22
            clip.addRoundedRect(target, radius, radius)
        else:
            clip.addRect(target)
        painter.save()
        painter.setClipPath(clip)
        if self.background == 'transparent':
            # Neutral checkerboard refers to transparency independent of the app theme.
            light, dark = QColor('#ededed'), QColor('#c7c7c7')
            painter.fillRect(target, light)
            tile = 8
            for row in range(int(target.height() / tile) + 1):
                for col in range(row % 2, int(target.width() / tile) + 1, 2):
                    painter.fillRect(QRectF(target.x() + col * tile, target.y() + row * tile, tile, tile), dark)
        else:
            painter.fillRect(target, QColor('#f3f3f3' if self.background == 'light' else '#25282c'))
        painter.drawImage(target, self.image)
        if self.guide:
            area = QRectF(0, 0, target.width() * .8, target.height() * .8)
            area.moveCenter(target.center())
            painter.setPen(QPen(QColor('black'), 3, Qt.PenStyle.SolidLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(area)
            painter.setPen(QPen(QColor('white'), 1, Qt.PenStyle.DashLine))
            painter.drawEllipse(area)
        painter.restore()


class SolidColor(QPushButton):
    changed = Signal()

    def __init__(self, color='#ffffff'):
        super().__init__()
        self.value = color
        self.clicked.connect(self.choose)
        self.refresh()

    def refresh(self):
        self.setText(self.value.upper() + '…')
        sample = QImage(16, 16, QImage.Format.Format_RGB32)
        sample.fill(QColor(self.value))
        from PySide6.QtGui import QPixmap
        self.setIcon(QIcon(QPixmap.fromImage(sample)))

    def choose(self):
        selected = QColorDialog.getColor(QColor(self.value), self, 'KIMng - Choose a background color')
        if selected.isValid() and selected.name() != self.value:
            self.value = selected.name()
            self.refresh()
            self.changed.emit()


class CustomSizes(QWidget):
    changed = Signal()

    def __init__(self, maximum, format_name, initial=()):
        super().__init__()
        self.maximum = maximum
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 2)
        self.table.setAccessibleName(f'Custom {format_name} dimensions')
        self.table.setHorizontalHeaderLabels(('Width', 'Height'))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        layout.addWidget(self.table)
        buttons = QHBoxLayout()
        self.add = QPushButton('Add size')
        self.remove = QPushButton('Remove size')
        self.add.clicked.connect(self.add_size)
        self.remove.clicked.connect(self.remove_size)
        self.table.itemSelectionChanged.connect(self.update_buttons)
        buttons.addWidget(self.add)
        buttons.addWidget(self.remove)
        buttons.addStretch()
        layout.addLayout(buttons)
        for pair in initial:
            self.add_pair(*pair)
        self.update_buttons()

    def pairs(self):
        return tuple(tuple(self.table.cellWidget(row, col).value() for col in range(2))
                     for row in range(self.table.rowCount()))

    def add_pair(self, width, height):
        row = self.table.rowCount()
        self.table.insertRow(row)
        for col, value in enumerate((width, height)):
            spin = QSpinBox()
            spin.setRange(1, self.maximum)
            spin.setValue(value)
            spin.setAccessibleName(('Width' if col == 0 else 'Height') + ' in pixels')
            spin.valueChanged.connect(self.changed)
            self.table.setCellWidget(row, col, spin)
        self.table.setRowHeight(row, max(self.table.verticalHeader().defaultSectionSize(), spin.sizeHint().height()))
        self.table.selectRow(row)
        self.update_buttons()
        self.changed.emit()

    def add_size(self):
        used = set(self.pairs())
        size = next(n for n in range(16, self.maximum + 1) if (n, n) not in used)
        self.add_pair(size, size)
        self.table.cellWidget(self.table.rowCount() - 1, 0).setFocus()

    def remove_size(self):
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)
            self.update_buttons()
            self.changed.emit()

    def update_buttons(self):
        self.add.setEnabled(self.table.rowCount() < 24)
        self.remove.setEnabled(self.table.currentRow() >= 0 and self.table.rowCount() > 0)
        displayed = min(self.table.rowCount(), 3)
        rows = sum(self.table.rowHeight(i) for i in range(displayed))
        self.table.setFixedHeight(self.table.horizontalHeader().sizeHint().height() + rows + 6)


class PlatformControls(QWidget):
    changed = Signal()
    opened = Signal(QWidget)

    def __init__(self):
        super().__init__()
        self.checks = {}
        self.toggles = {}
        self.panels = {}
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(2)
        self.website_svg = QCheckBox('Include SVG favicon')
        self.linux_svg = QCheckBox('Include scalable SVG')
        self.html = QCheckBox('Generate HTML declarations')
        self.hicolor = combo((('Hicolor (Linux icon theme)', True), ('Flat folder', False)))
        self.maskable = QCheckBox('Include maskable icons')
        self.manifest = QCheckBox('Generate icon manifest')
        self.mask_color = SolidColor()
        self.touch_color = SolidColor()
        self.custom_png = CustomSizes(2048, 'PNG', ((128, 128),))
        self.custom_ico = CustomSizes(256, 'ICO', ((32, 32), (256, 256)))
        self.include_custom_ico = QCheckBox('Include custom ICO')
        self.include_custom_ico.toggled.connect(self.custom_ico.setVisible)
        self.custom_ico.hide()

        for key, label in TARGETS:
            if key == 'website':
                self.layout.addWidget(heading('Web and mobile'))
            elif key == 'linux':
                self.layout.addWidget(rule())
                self.layout.addWidget(heading('Desktop applications'))
            elif key == 'custom':
                self.layout.addWidget(rule())
            row = QHBoxLayout()
            check = QCheckBox(label)
            check.setChecked(key == 'website')
            toggle = QToolButton()
            toggle.setCheckable(True)
            toggle.setAutoRaise(True)
            toggle.setFixedSize(check.sizeHint().height(), check.sizeHint().height())
            toggle.setArrowType(Qt.ArrowType.RightArrow)
            toggle.setAccessibleName(f'{label} options')
            toggle.setToolTip(f'Show {label} options')
            toggle.setEnabled(check.isChecked())
            self.checks[key] = check
            self.toggles[key] = toggle
            row.addWidget(check)
            row.addStretch()
            row.addWidget(toggle)
            self.layout.addLayout(row)
            check.setToolTip(TARGET_DESCRIPTIONS[key])
            panel = QWidget()
            panel.setObjectName(key + 'Options')
            options = QVBoxLayout(panel)
            options.setContentsMargins(22, 3, 0, 8)
            options.setSpacing(5)
            self.panels[key] = panel
            self.layout.addWidget(panel)
            self.fill(key, options)
            panel.hide()
            toggle.toggled.connect(lambda on, name=key: self.disclose(name, on))
            check.toggled.connect(lambda on, name=key: self.select(name, on))

        for input_widget in (self.website_svg, self.linux_svg, self.html, self.maskable,
                             self.manifest, self.include_custom_ico):
            input_widget.toggled.connect(self.changed)
        self.hicolor.currentIndexChanged.connect(self.changed)
        for editor in (self.custom_png, self.custom_ico, self.mask_color, self.touch_color):
            editor.changed.connect(self.changed)
        self.mask_color_row.setVisible(False)
        self.maskable.toggled.connect(self.mask_color_row.setVisible)
        self.set_svg_options(None)

    def note(self, layout, text):
        label = field(text)
        label.setWordWrap(True)
        layout.addWidget(label)

    def color_row(self, layout, title, button):
        widget = QWidget()
        row = QFormLayout(widget)
        row.setContentsMargins(0, 0, 0, 0)
        row.addRow(title, button)
        layout.addWidget(widget)
        return widget

    def fill(self, key, layout):
        if key == 'website':
            sizes = ', '.join(map(str, core.WEBSITE_SIZES))
            self.note(layout, f'Favicon ICO and PNG icons at {sizes} px.')
            layout.addWidget(self.website_svg)
            layout.addWidget(self.html)
        elif key == 'linux':
            self.note(layout, 'PNG sizes: ' + ', '.join(map(str, core.LINUX_SIZES)) + ' px')
            layout.addWidget(self.hicolor)
            layout.addWidget(self.linux_svg)
        elif key == 'windows':
            self.note(layout, 'ICO sizes: ' + ', '.join(map(str, core.WINDOWS_SIZES)) + ' px')
        elif key == 'macos':
            self.note(layout, 'ICNS representations')
            self.note(layout, ', '.join(representation(tag, px) for tag, px in ICNS_TYPES))
        elif key == 'pwa':
            self.note(layout, 'PNG icons at 192 and 512 px.')
            layout.addWidget(self.maskable)
            self.mask_color_row = self.color_row(layout, 'Maskable background', self.mask_color)
            layout.addWidget(self.manifest)
        elif key == 'apple-touch':
            self.note(layout, '180 × 180 PNG with a solid background.')
            self.color_row(layout, 'Background', self.touch_color)
        else:
            self.note(layout, 'Custom PNG dimensions')
            layout.addWidget(self.custom_png)
            layout.addWidget(self.include_custom_ico)
            layout.addWidget(self.custom_ico)

    def disclose(self, key, shown):
        if shown:
            for name, toggle in self.toggles.items():
                if name != key:
                    toggle.setChecked(False)
        button = self.toggles[key]
        button.setArrowType(Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow)
        button.setToolTip(f'{"Hide" if shown else "Show"} {dict(TARGETS)[key]} options')
        panel = self.panels[key]
        panel.setVisible(shown and self.checks[key].isChecked())
        if panel.isVisible():
            self.opened.emit(panel)

    def select(self, key, enabled):
        toggle = self.toggles[key]
        toggle.setEnabled(enabled)
        if not enabled:
            toggle.setChecked(False)
        elif key == 'custom':
            toggle.setChecked(True)
        self.changed.emit()

    def set_svg_options(self, eligible, reason=''):
        for control in (self.website_svg, self.linux_svg):
            control.setEnabled(bool(eligible) or control.isChecked())
            control.setToolTip(reason or 'Export the qualified SVG without rasterizing it.')

    def values(self):
        selected = tuple(key for key, check in self.checks.items() if check.isChecked())
        return dict(platforms=selected,
                    website_svg='website' in selected and self.website_svg.isChecked(),
                    html='website' in selected and self.html.isChecked(),
                    linux_hicolor='linux' in selected and self.hicolor.currentData(),
                    linux_svg='linux' in selected and self.linux_svg.isChecked(),
                    maskable='pwa' in selected and self.maskable.isChecked(),
                    maskable_background=self.mask_color.value,
                    manifest='pwa' in selected and self.manifest.isChecked(),
                    touch_background=self.touch_color.value,
                    custom_png=self.custom_png.pairs() if 'custom' in selected else (),
                    custom_ico=self.custom_ico.pairs() if 'custom' in selected and self.include_custom_ico.isChecked() else ())


class Destination(QWidget):
    """The editable override is a parent folder. The planned target is exact."""
    changed = Signal()

    def __init__(self):
        super().__init__()
        layout = QFormLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.override = field()
        self.override.setWordWrap(True)
        self.override.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.override.setAccessibleName('Destination override folder')
        self.default_folder = field('Same folder as source')
        self.planned = field()
        self.planned.setWordWrap(True)
        self.planned.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.planned.setAccessibleName('Output location')
        self.change = QPushButton('Change Destination…')
        self.change.setIcon(QIcon.fromTheme('folder-open'))
        self.change.clicked.connect(self.choose)
        row = QHBoxLayout()
        row.addWidget(self.default_folder, 1)
        row.addWidget(self.override, 1)
        self.override.hide()
        row.addWidget(self.change)
        layout.addRow('Destination', row)
        self.output_label = QLabel('Output folder')
        self.output_label.setBuddy(self.planned)
        layout.addRow(self.output_label, self.planned)
        self.starting_folder = ''

    def update_folder(self, value):
        value = str(value or '')
        self.override.setText(value)
        self.override.setToolTip(value)
        self.override.setVisible(bool(value))
        self.default_folder.setVisible(not value)

    def update_plan(self, plan, publication=None):
        if plan is not None:
            publication = plan.publication
        if publication is not None:
            label = 'Output archive' if publication == 'zip' else 'Output folder'
            self.output_label.setText(label)
            self.planned.setAccessibleName(label)
        value = str(plan.destination) if plan else ''
        self.planned.setText(value)
        self.planned.setToolTip(value)

    def choose(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('KIMng - Change Destination')
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        layout.addLayout(form)
        folder = QLineEdit(self.override.text())
        folder.setMinimumWidth(300)
        folder.setPlaceholderText('Same folder as source')
        folder.setAccessibleName('Output parent folder')
        browse = QPushButton('Browse…')
        default = QPushButton('Same folder as source')
        default.clicked.connect(folder.clear)
        browse.clicked.connect(lambda: self.browse(dialog, folder))
        entry = QHBoxLayout()
        entry.addWidget(folder, 1)
        entry.addWidget(browse)
        form.addRow('Output parent folder', entry)
        layout.addWidget(default, 0, Qt.AlignmentFlag.AlignLeft)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        style_button_box(buttons)
        style_button(
            buttons.button(QDialogButtonBox.StandardButton.Cancel),
            'cancel', workflow_colors=True)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            value = folder.text()
            if value != self.override.text():
                self.update_folder(value)
                self.changed.emit()

    def browse(self, owner, folder):
        chosen = QFileDialog.getExistingDirectory(owner, 'KIMng - Choose a destination folder',
                                                   folder.text() or self.starting_folder or str(Path.home()))
        if chosen:
            folder.setText(chosen)
