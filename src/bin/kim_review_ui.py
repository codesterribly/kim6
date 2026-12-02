"""Small native review display helpers. These never change processing plans."""
from PySide6.QtCore import QByteArray, QDataStream, QRect, QSettings, QSize, Signal, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QVBoxLayout, QWidget,
)
from pathlib import Path

from kim_destination import validate_shared_directory
from kim_dialog_buttons import style_button, style_button_box


def exact_field(layout, caption):
    label = QLabel(caption)
    field = QLineEdit()
    field.setReadOnly(True)
    field.setAccessibleName(caption)
    label.setBuddy(field)
    layout.addWidget(label)
    layout.addWidget(field)
    return field


def set_exact(field, value):
    field.setText(value)
    field.setToolTip(value)
    field.setCursorPosition(0)


def _legacy_size(value):
    if not isinstance(value, QByteArray):
        return QSize()
    # The QWidget saveGeometry header is followed by frame and normal
    # rectangles. Read the normal size without restoring window state.
    stream = QDataStream(value)
    if stream.readUInt32() != 0x01D9D0CB or stream.readUInt16() not in (1, 2, 3):
        return QSize()
    stream.readUInt16()
    frame, normal = QRect(), QRect()
    stream >> frame >> normal
    return normal.size() if stream.status() == QDataStream.Ok else QSize()


def _resize_to_screen(dialog, size):
    screen = dialog.screen() or QApplication.primaryScreen()
    available = screen.availableGeometry().adjusted(12, 28, -12, -12).size()
    dialog.resize(size.expandedTo(dialog.minimumSizeHint()).boundedTo(available))


def remember_dialog_size(dialog, name, default_size):
    """Remember a validated size while leaving dialog placement to KDE."""
    settings = QSettings('KIMng', name)
    size = settings.value('size', default_size)
    if not isinstance(size, QSize) or size.isEmpty():
        size = default_size
    _resize_to_screen(dialog, size)
    dialog.finished.connect(lambda _: settings.setValue('size', dialog.size()))


def restore_review_geometry(dialog, settings, default_size):
    size = settings.value('geometry')
    if not isinstance(size, QSize):
        size = _legacy_size(size)
    _resize_to_screen(dialog, QSize(*default_size) if size.isEmpty() else size)


def save_review_size(dialog, settings):
    settings.setValue('geometry', dialog.size())


def clamp_review_geometry(dialog):
    _resize_to_screen(dialog, dialog.size())


def restore_splitter(splitter, settings, key, defaults):
    try:
        sizes = [int(n) for n in settings.value(key, defaults)]
        if len(sizes) != splitter.count() or not all(0 < n <= 10000 for n in sizes):
            sizes = defaults
    except (TypeError, ValueError):
        sizes = defaults
    # Qt scales these proportions to the actual available pane space.
    splitter.setSizes(sizes)

def review_title(action):
    return f'KIMng – {action} – Review Changes'


def review_buttons(row, approve, cancel, *, back=None):
    """Add semantic Qt controls with Back isolated at the leading edge."""
    previous = None
    if back is not None:
        previous = QPushButton('Back')
        previous.setAutoDefault(False)
        style_button(previous, 'back', workflow_colors=True)
        previous.clicked.connect(back)
        row.addWidget(previous)
    row.addStretch()
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    apply = box.button(QDialogButtonBox.Ok)
    apply.setText('Apply Changes')
    style_button_box(box, workflow_colors=True)
    box.accepted.connect(approve)
    box.rejected.connect(cancel)
    row.addWidget(box)
    return apply, box, previous


# Dedicated roles avoid colliding with existing action-specific roles.
REVIEW_ENTRY_ROLE = Qt.UserRole + 20
REVIEW_STATUS_ROLE = Qt.UserRole + 21


class ReviewTableControls(QWidget):
    """Sorting and status filtering without changing the approved plan."""

    def __init__(self, table, parent=None):
        super().__init__(parent)
        self.table = table
        self.populating = False
        self.sort_column = -1
        self.sort_order = Qt.AscendingOrder

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        label = QLabel('Show:')
        self.status = QComboBox()
        self.status.setAccessibleName('Filter review status')

        for text, value in (
            ('All images', ''),
            ('Ready', 'change'),
            ('Skipped', 'skip'),
            ('Blocked', 'error'),
        ):
            self.status.addItem(text, value)

        label.setBuddy(self.status)
        layout.addWidget(label)
        layout.addWidget(self.status)
        layout.addStretch()

        header = self.table.horizontalHeader()
        header.setSectionsClickable(True)
        header.sortIndicatorChanged.connect(self.sort_changed)
        self.status.currentIndexChanged.connect(self.apply_filter)

    def begin_population(self):
        self.populating = True
        self.table.setSortingEnabled(False)
        self.setEnabled(False)

    def finish_population(self):
        self.populating = False
        header = self.table.horizontalHeader()

        column = self.sort_column
        if column >= self.table.columnCount():
            column = -1

        # Initially preserve the plan's original display order.
        header.setSortIndicator(column, self.sort_order)
        self.table.setSortingEnabled(True)
        header.setSortIndicatorShown(column >= 0)

        self.setEnabled(True)
        self.apply_filter()

    def sort_changed(self, column, order):
        if self.populating:
            return

        self.sort_column = column
        self.sort_order = order
        self.table.horizontalHeader().setSortIndicatorShown(column >= 0)
        self.apply_filter()

    def apply_filter(self, *_):
        if self.populating:
            return

        wanted = self.status.currentData()
        table = self.table

        current = table.currentRow()
        first_visible = -1

        table.setUpdatesEnabled(False)
        try:
            for row in range(table.rowCount()):
                item = table.item(row, 0)
                visible = item is not None and (
                    not wanted or
                    item.data(REVIEW_STATUS_ROLE) == wanted
                )
                table.setRowHidden(row, not visible)

                if visible and first_visible < 0:
                    first_visible = row
        finally:
            table.setUpdatesEnabled(True)

        if current < 0 or table.isRowHidden(current):
            table.clearSelection()
            if first_visible >= 0:
                table.setCurrentCell(first_visible, 0)
                table.selectRow(first_visible)
            else:
                table.setCurrentCell(-1, -1)



class DestinationControls(QWidget):
    """Edit or choose a shared path. The workflow owns review and approval."""

    edited = Signal()
    submitted = Signal(str)

    def __init__(self, directory, initial_folder, chooser_title, *, editable=True, parent=None):
        super().__init__(parent)
        self.initial_folder = initial_folder
        self.chooser_title = chooser_title

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        # Keep the destination summary and reset action above
        # the path field and directory chooser.
        summary_row = QHBoxLayout()
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        summary_row.addWidget(self.feedback, 1)

        self.beside = QPushButton('Beside each source')
        self.beside.setAutoDefault(False)
        self.beside.clicked.connect(self.reset_directory)
        summary_row.addWidget(self.beside)

        # Reserve the reset button's space so switching modes
        # does not change the destination layout.
        reset_size_policy = self.beside.sizePolicy()
        reset_size_policy.setRetainSizeWhenHidden(True)
        self.beside.setSizePolicy(reset_size_policy)
        layout.addLayout(summary_row)

        path_row = QHBoxLayout()
        self.entry = QLineEdit()
        self.entry.setReadOnly(not editable)
        self.entry.setAccessibleName('Shared destination directory')
        self.feedback.setBuddy(self.entry)
        path_row.addWidget(self.entry, 1)

        self.choose = QPushButton('Change Destination…')
        self.choose.setAutoDefault(False)
        self.choose.setIcon(QIcon.fromTheme('document-open-folder'))
        self.choose.clicked.connect(self.choose_directory)
        path_row.addWidget(self.choose)
        layout.addLayout(path_row)

        self.set_current(directory)

        self.entry.textChanged.connect(self._edited)
        self.entry.returnPressed.connect(self.submit)

    def _edited(self, value):
        self.beside.setVisible(bool(value))
        self.edited.emit()

    def set_current(self, directory):
        blocked = self.entry.blockSignals(True)
        set_exact(self.entry, directory)
        self.entry.blockSignals(blocked)
        self.beside.setVisible(bool(directory))
        self.feedback.setText(
            'Destination: Shared folder' if directory
            else 'Destination: Beside each source'
        )

    def choose_directory(self):
        value = self.entry.text().strip()
        initial = value if value and Path(value).is_dir() else self.initial_folder
        selected = QFileDialog.getExistingDirectory(self, self.chooser_title, initial)
        if selected:
            self.entry.setText(selected)
            self.submit()

    def reset_directory(self):
        self.entry.clear()
        self.submit()

    def submit(self):
        try:
            directory = validate_shared_directory(self.entry.text().strip())
        except ValueError as error:
            self.feedback.setText(str(error))
        else:
            self.submitted.emit(directory)


class RecipeReviewSummary(QWidget):
    """Optional presentation of a resolved Recipe and its steps."""

    def __init__(self, parent=None):
        super().__init__(parent)

        from PySide6.QtWidgets import (
            QToolButton, QPlainTextEdit,
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 4)
        layout.setSpacing(4)

        self.heading = QLabel()
        self.heading.setTextFormat(Qt.PlainText)
        self.heading.setWordWrap(True)

        font = self.heading.font()
        font.setBold(True)
        self.heading.setFont(font)

        layout.addWidget(self.heading)

        self.steps = QLabel()
        self.steps.setTextFormat(Qt.PlainText)
        self.steps.setWordWrap(True)
        layout.addWidget(self.steps)

        self.settings = QLabel()
        self.settings.setTextFormat(Qt.PlainText)
        self.settings.setWordWrap(True)
        layout.addWidget(self.settings)

        self.toggle = QToolButton()
        self.toggle.setText('Recipe details')
        self.toggle.setCheckable(True)
        self.toggle.setArrowType(Qt.RightArrow)
        self.toggle.setToolButtonStyle(
            Qt.ToolButtonTextBesideIcon
        )
        layout.addWidget(self.toggle, 0, Qt.AlignLeft)

        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(160)
        self.details.setTabChangesFocus(True)
        self.details.hide()
        layout.addWidget(self.details)

        self.toggle.toggled.connect(
            self.details.setVisible
        )

        self.toggle.toggled.connect(
            lambda expanded: self.toggle.setArrowType(
                Qt.DownArrow if expanded else Qt.RightArrow
            )
        )

        self.hide()

    def set_recipe(self, recipe=None):
        if not recipe:
            self.hide()
            self.toggle.setChecked(False)
            self.details.clear()
            return

        from kim_recipe_core import handler

        media_handler = handler(recipe['media'])

        steps = [
            step for step in recipe['steps']
            if step.get('enabled', True)
        ]

        captions = []
        details = []
        settings = []

        for index, step in enumerate(steps, 1):
            op = step['op']

            label, parameters = (
                media_handler.operation_details(step)
            )

            if op == 'image.auto_orient':
                caption = 'Auto-orient'

            elif op == 'image.color':
                caption = (
                    'Convert to sRGB'
                    if step['mode'] == 'srgb'
                    else 'Preserve color'
                )

            elif op == 'image.resize':
                width = step['max_width']
                height = step['max_height']

                if width == height:
                    caption = f'Resize to {width:,} px'
                else:
                    caption = (
                        f'Resize to {width:,} × '
                        f'{height:,} px'
                    )

                if not step['upscale']:
                    settings.append('No enlargement')

            elif op == 'image.convert':
                fmt = {
                    'jpeg': 'JPEG',
                    'png': 'PNG',
                    'webp': 'WebP',
                    'avif': 'AVIF',
                }.get(
                    step['format'],
                    step['format'].upper()
                )

                caption = 'Encode ' + fmt

                if (
                    step.get('quality') is not None
                    and step['format'] != 'png'
                ):
                    settings.append(
                        f"Quality: {step['quality']}"
                    )

            elif op == 'metadata.strip_all':
                caption = 'Remove metadata'

                if step.get('retain_icc'):
                    settings.append(
                        'Retain appropriate ICC profile'
                    )

            elif op == 'file.rename_output':
                caption = 'Name output'

            else:
                caption = label

            captions.append(caption)
            details.append(f'{index}. {label}')

            for field, value in parameters:
                details.append(f'  {field}: {value}')

            if op == 'metadata.strip_all':
                details.append(
                    '  Retain ICC profile: '
                    + (
                        'Yes' if step.get('retain_icc')
                        else 'No'
                    )
                )


        settings.append('Originals untouched')

        self.heading.setText(
            'Recipe: ' + recipe['name']
        )

        self.steps.setText(
            ' → '.join(captions)
        )

        self.settings.setText(
            ' · '.join(dict.fromkeys(settings))
        )

        self.details.setPlainText(
            '\n'.join(details).rstrip()
        )

        metrics = self.details.fontMetrics()
        content_height = (
            metrics.lineSpacing() * len(details)
            + 2 * self.details.frameWidth()
            + 2 * self.details.document().documentMargin()
            + 8
        )

        self.details.setFixedHeight(
            max(48, min(160, int(content_height)))
        )

        self.show()


def configure_review_columns(
    table, settings_name, defaults
):
    """Restore independent, user-resizable column widths."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QHeaderView

    settings = QSettings('KIMng', settings_name)

    header = table.horizontalHeader()
    header.setStretchLastSection(False)
    header.setMinimumSectionSize(60)

    for index in range(table.columnCount()):
        header.setSectionResizeMode(
            index, QHeaderView.Interactive
        )

    try:
        widths = [
            int(value)
            for value in settings.value(
                'columnWidthsV2', defaults
            )
        ]

        if (
            len(widths) != table.columnCount()
            or any(
                width < 60 or width > 3000
                for width in widths
            )
        ):
            widths = defaults

    except (ValueError, TypeError):
        widths = defaults

    for column, width in enumerate(widths):
        table.setColumnWidth(column, width)


def save_review_columns(table, settings_name):
    from PySide6.QtCore import QSettings

    settings = QSettings('KIMng', settings_name)

    settings.setValue(
        'columnWidthsV2',
        [
            table.columnWidth(index)
            for index in range(table.columnCount())
        ],
    )
