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

    def __init__(
        self, directory, initial_folder, chooser_title, *,
        editable=True, parent=None, preserve_alias=False,
        validator=None
    ):
        super().__init__(parent)
        self.initial_folder = initial_folder
        self.chooser_title = chooser_title
        self.preserve_alias = preserve_alias
        self.validator = validator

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
        if self.entry.text() != directory:
            blocked = self.entry.blockSignals(True)
            try:
                set_exact(self.entry, directory)
            finally:
                self.entry.blockSignals(blocked)
        self.beside.setVisible(bool(directory))
        self.feedback.setText(
            'Destination:' if directory
            else 'Destination: Beside each source'
        )

    def choose_directory(self):
        value = self.entry.text().strip()
        initial = value if value and Path(value).is_dir() else self.initial_folder
        if self.preserve_alias:
            selected = QFileDialog.getExistingDirectory(
                self, self.chooser_title, initial,
                QFileDialog.ShowDirsOnly | QFileDialog.DontResolveSymlinks,
            )
        else:
            selected = QFileDialog.getExistingDirectory(
                self, self.chooser_title, initial
            )
        if selected:
            self.entry.setText(selected)
            self.submit()

    def reset_directory(self):
        self.entry.clear()
        self.submit()

    def submit(self):
        try:
            if self.validator is not None:
                directory = self.validator(self.entry.text())
            else:
                directory = validate_shared_directory(
                    self.entry.text(),
                    preserve_alias=self.preserve_alias,
                )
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



from PySide6.QtCore import QObject, QEvent, QTimer
from PySide6.QtWidgets import QHeaderView, QStyle


class AdaptiveReviewColumns(QObject):
    """Fit review columns to the current viewport and native style."""

    def __init__(self, table, widths, compact_columns=()):
        super().__init__(table)
        self.table = table
        self.header = table.horizontalHeader()
        self.weights = list(widths)
        self.compact_columns = frozenset(compact_columns)
        self.adjusting = False

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.fit)

        table.viewport().installEventFilter(self)
        table.installEventFilter(self)

        table.verticalScrollBar().rangeChanged.connect(
            self.schedule
        )
        table.horizontalScrollBar().rangeChanged.connect(
            self.schedule
        )

        self.header.sectionResized.connect(self.section_resized)
        self.schedule()

    def detach(self):
        self.timer.stop()
        self.table.viewport().removeEventFilter(self)
        self.table.removeEventFilter(self)

        self.table.verticalScrollBar().rangeChanged.disconnect(
            self.schedule
        )
        self.table.horizontalScrollBar().rangeChanged.disconnect(
            self.schedule
        )

        self.header.sectionResized.disconnect(
            self.section_resized
        )

    def schedule(self, *_):
        if not self.timer.isActive():
            self.timer.start(0)

    def eventFilter(self, watched, event):
        if event.type() in (
            QEvent.Resize,
            QEvent.Show,
            QEvent.FontChange,
            QEvent.StyleChange,
        ):
            self.schedule()

        return False

    def section_resized(self, *_):
        if self.adjusting:
            return

        widths = [
            self.table.columnWidth(i)
            for i in range(self.table.columnCount())
        ]

        if all(width > 0 for width in widths):
            if self.compact_columns:
                minimums = self.minimum_widths()
                self.weights = [
                    max(1, width - minimum)
                    for width, minimum in zip(widths, minimums)
                ]
            else:
                self.weights = widths

        self.schedule()

    def minimum_widths(self):
        metrics = self.header.fontMetrics()
        margin = self.table.style().pixelMetric(
            QStyle.PM_HeaderMargin, None, self.header
        )

        padding = max(16, margin * 2 + 8)

        widths = []

        for column in range(self.table.columnCount()):
            item = self.table.horizontalHeaderItem(column)
            text = item.text() if item else ''

            width = max(
                self.header.minimumSectionSize(),
                metrics.horizontalAdvance(text) + padding,
            )

            if column in self.compact_columns:
                cell_metrics = self.table.fontMetrics()

                for row in range(self.table.rowCount()):
                    cell = self.table.item(row, column)
                    if cell is not None:
                        width = max(
                            width,
                            cell_metrics.horizontalAdvance(
                                cell.text()
                            ) + padding,
                        )

            elif text == 'Original':
                width = max(
                    width,
                    self.table.iconSize().width()
                    + metrics.horizontalAdvance('MMMM')
                    + padding,
                )

            elif text == 'Status':
                width = max(
                    width,
                    metrics.horizontalAdvance('Blocked')
                    + padding,
                    metrics.horizontalAdvance('Skipped')
                    + padding,
                )

            widths.append(width)

        return widths

    def fit(self):
        if self.adjusting:
            return

        count = self.table.columnCount()
        available = self.table.viewport().width()

        if (
            count != len(self.weights)
            or available <= 0
        ):
            return

        minimums = self.minimum_widths()

        if available < sum(minimums):
            # At an exceptionally narrow size, preserve readable
            # headings rather than conceal or crush columns.
            widths = minimums
        else:
            extra = available - sum(minimums)
            weights = [
                0 if index in self.compact_columns else weight
                for index, weight in enumerate(self.weights)
            ]

            if not any(weights):
                weights = list(self.weights)

            weight_total = sum(weights)

            widths = [
                minimum + int(extra * weight / weight_total)
                for minimum, weight in zip(minimums, weights)
            ]

            first_flexible = next(
                index for index, weight in enumerate(weights)
                if weight > 0
            )
            widths[first_flexible] += available - sum(widths)

        self.adjusting = True

        try:
            for column, width in enumerate(widths):
                if self.table.columnWidth(column) != width:
                    self.table.setColumnWidth(column, width)
        finally:
            self.adjusting = False


def configure_review_columns(
    table, settings_name, defaults, *, adaptive=False,
    compact_columns=()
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

    if adaptive:
        previous = getattr(table, '_adaptive_columns', None)
        if previous is not None:
            previous.detach()
            previous.deleteLater()

        weights = widths

        if compact_columns:
            try:
                saved_weights = [
                    int(value)
                    for value in settings.value(
                        'columnWeightsV1', defaults
                    )
                ]

                if (
                    len(saved_weights) == table.columnCount()
                    and all(
                        0 < weight <= 100000
                        for weight in saved_weights
                    )
                ):
                    weights = saved_weights
                else:
                    weights = defaults

            except (ValueError, TypeError):
                weights = defaults

        table._adaptive_columns = AdaptiveReviewColumns(
            table, weights, compact_columns
        )


def save_review_columns(table, settings_name):
    from PySide6.QtCore import QSettings

    settings = QSettings('KIMng', settings_name)

    controller = getattr(table, '_adaptive_columns', None)

    if controller is not None and controller.compact_columns:
        settings.setValue(
            'columnWeightsV1',
            list(controller.weights),
        )

    settings.setValue(
        'columnWidthsV2',
        [
            table.columnWidth(index)
            for index in range(table.columnCount())
        ],
    )


def fit_review_rows(table, maximum_rows=6):
    """Size a bounded review table using native row metrics."""
    table.resizeRowsToContents()

    height = (
        table.horizontalHeader().height()
        + 2 * table.frameWidth()
        + sum(
            table.rowHeight(index)
            for index in range(
                min(table.rowCount(), maximum_rows)
            )
        )
        + 4
    )

    if table.horizontalScrollBar().isVisible():
        height += table.horizontalScrollBar().sizeHint().height()

    table.setFixedHeight(height)


def compact_review_dialog(dialog):
    """Fit the layout vertically without discarding its width."""
    dialog.layout().activate()
    dialog.resize(dialog.width(), dialog.sizeHint().height())
    clamp_review_geometry(dialog)


def configure_image_review_table(table, settings_name, widths,
                                 compact_columns):
    """Common presentation for image transformation reviews."""
    from PySide6.QtWidgets import QAbstractItemView

    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setAlternatingRowColors(True)
    table.setWordWrap(False)
    table.verticalHeader().hide()
    table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)

    configure_review_columns(
        table, settings_name, widths,
        adaptive=True,
        compact_columns=compact_columns,
    )


def style_skipped_values(table, row, first_column=2):
    """Mute unchanged results without using disabled-control contrast."""
    from PySide6.QtGui import QBrush, QPalette, QColor

    palette = table.palette()

    normal = palette.color(QPalette.Active, QPalette.Text)
    base = palette.color(QPalette.Active, QPalette.Base)
    alternate = palette.color(
        QPalette.Active, QPalette.AlternateBase
    )

    background = (
        alternate
        if table.alternatingRowColors() and row % 2
        else base
    )

    # Keep the foreground substantially closer to the
    # normal text color than to the background.
    muted = QColor(
        round(normal.red() * 0.78 + background.red() * 0.22),
        round(normal.green() * 0.78 + background.green() * 0.22),
        round(normal.blue() * 0.78 + background.blue() * 0.22),
    )

    for column in range(table.columnCount()):
        item = table.item(row, column)

        if item is None:
            continue

        font = item.font()
        font.setItalic(column >= first_column)
        item.setFont(font)

        item.setForeground(
            QBrush(muted) if column >= first_column else QBrush()
        )


def update_review_table_values(table, rows, skipped_rows=(),
                               first_muted_column=2):
    """Update an existing table while preserving user interaction."""
    from PySide6.QtGui import QBrush
    from PySide6.QtWidgets import QTableWidgetItem

    vertical = table.verticalScrollBar().value()
    horizontal = table.horizontalScrollBar().value()

    selected = {
        (item.row(), item.column())
        for item in table.selectedItems()
    }

    current = (table.currentRow(), table.currentColumn())
    skipped = set(skipped_rows)

    table.setUpdatesEnabled(False)

    try:
        if table.rowCount() != len(rows):
            table.setRowCount(len(rows))

        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                item = table.item(row, column)

                if item is None:
                    item = QTableWidgetItem()
                    table.setItem(row, column, item)

                item.setText(str(value))
                item.setForeground(QBrush())

                font = item.font()
                font.setItalic(False)
                item.setFont(font)

            if row in skipped:
                style_skipped_values(
                    table, row, first_muted_column
                )

        if current[0] >= 0 and current[1] >= 0:
            table.setCurrentCell(*current)

        for row, column in selected:
            item = table.item(row, column)
            if item is not None:
                item.setSelected(True)

        adaptive = getattr(table, "_adaptive_columns", None)

        if adaptive is not None:
            adaptive.fit()

    finally:
        table.setUpdatesEnabled(True)

    table.verticalScrollBar().setValue(vertical)
    table.horizontalScrollBar().setValue(horizontal)
    table.viewport().update()





def prepare_review_in_background(parent, operation, prepare):
    """Run read-only review preparation in a cancellable worker."""
    from PySide6.QtCore import QThread, QTimer
    from PySide6.QtWidgets import QProgressDialog
    from kim_process import inspection_context, cancelled

    class PreparationWorker(QThread):
        result = None
        error = None

        def run(self):
            try:
                with inspection_context(
                    cancelled=self.isInterruptionRequested
                ):
                    self.result = prepare()
            except Exception as exc:
                self.error = exc

    worker = PreparationWorker(parent)

    progress = QProgressDialog(
        "Preparing review…",
        "Cancel",
        0,
        0,
        parent,
    )

    progress.setWindowTitle(
        "KIMng - " + operation
    )

    progress.setWindowModality(Qt.WindowModal)
    progress.setMinimumDuration(250)
    progress.setAutoClose(False)
    progress.setAutoReset(False)

    progress.canceled.connect(
        worker.requestInterruption
    )

    worker.finished.connect(progress.accept)

    worker.start()

    # Let the worker finish quickly without showing a transient
    # progress window on ordinary cache-hit paths.
    while worker.isRunning():
        QApplication.processEvents()
        worker.wait(15)

        if progress.wasCanceled():
            worker.requestInterruption()

    progress.close()

    if worker.isInterruptionRequested():
        worker.deleteLater()
        progress.deleteLater()
        raise InterruptedError("Review preparation cancelled.")

    result, error = worker.result, worker.error

    worker.deleteLater()
    progress.deleteLater()

    if error is not None:
        raise error

    return result
