"""Small native review display helpers. These never change processing plans."""
from PySide6.QtCore import QByteArray, QDataStream, QRect, QSettings, QSize, Signal, Qt, QThread, Slot
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QVBoxLayout, QWidget,
)
from pathlib import Path

from kim_destination import validate_shared_directory
from kim_dialog_buttons import style_button, style_button_box
from kim_process import identity, trace_milestone, trace_span
from kim_settings_file import execution_tracing_enabled

_TRACE_GUI_MILESTONES = execution_tracing_enabled()


def set_review_actionable(button, actionable):
    """Record the same transition that enables a qualified Review Apply."""
    button.setEnabled(actionable)
    if _TRACE_GUI_MILESTONES and actionable:
        if button.isVisible() and button.isEnabled():
            trace_milestone("gui.first_review_actionable")
        else:
            # The observer handles buttons qualified before their dialog shows.
            button.setProperty("_kimng_review_apply", True)


def configure_output_policy_radios(
    create, overwrite, *, preferred=None, preferences=None,
):
    """Bind an already-qualified two-choice workflow to Settings."""
    from kim_settings_file import read_output_policy

    default, locked = (
        read_output_policy() if preferences is None else preferences
    )
    selected = (
        default if locked or preferred not in ("create", "overwrite")
        else preferred
    )

    create.setChecked(selected == "create")
    overwrite.setChecked(selected == "overwrite")

    for button in (create, overwrite):
        button.setEnabled(not locked)
        if locked:
            button.setToolTip("Output policy is locked in Settings.")

    return selected


class OutputPolicyChoice(QWidget):
    """Two native radio buttons for a single output policy."""

    changed = Signal()

    def __init__(
        self, value="create", parent=None, *,
        create_label="Create new files",
        overwrite_label="Overwrite originals",
    ):
        super().__init__(parent)
        from PySide6.QtWidgets import QButtonGroup, QRadioButton

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.group = QButtonGroup(self)
        self.create = QRadioButton(create_label)
        self.overwrite = QRadioButton(overwrite_label)
        self.group.addButton(self.create)
        self.group.addButton(self.overwrite)
        layout.addWidget(self.create)
        layout.addWidget(self.overwrite)
        self.set_value(value)
        self.create.toggled.connect(
            lambda _: self.changed.emit()
        )

    def value(self):
        return "create" if self.create.isChecked() else "overwrite"

    def set_value(self, value):
        if value not in ("create", "overwrite"):
            raise ValueError("Invalid output policy.")
        self.create.setChecked(value == "create")
        self.overwrite.setChecked(value == "overwrite")


def choose_output_policy(
    title, instruction, *,
    create_label="Create new files (originals untouched)",
    overwrite_label="Overwrite originals (confirmation required)",
    parent=None,
):
    """Preset selection only. Never authorizes original publication."""
    from PySide6.QtWidgets import QDialog
    from kim_settings_file import read_output_policy

    default, locked = read_output_policy()
    if locked:
        return default

    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel(instruction))

    choice = OutputPolicyChoice(
        default, dialog,
        create_label=create_label,
        overwrite_label=overwrite_label,
    )
    layout.addWidget(choice)

    buttons = QDialogButtonBox(
        QDialogButtonBox.Ok | QDialogButtonBox.Cancel
    )
    style_button_box(buttons)
    buttons.button(QDialogButtonBox.Ok).setText("Continue")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    if dialog.exec() != QDialog.Accepted:
        return None
    return choice.value()


def style_read_only_field(field):
    """Keep exact values selectable without suggesting editability."""
    field.setReadOnly(True)
    field.setFrame(False)
    field.setStyleSheet(
        "QLineEdit {"
        " background: transparent;"
        " border: none;"
        " padding: 3px 4px;"
        "}"
    )
    field.setCursor(Qt.IBeamCursor)
    return field


def exact_field(layout, caption):
    label = QLabel(caption)
    field = style_read_only_field(QLineEdit())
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
    def save_size(_):
        size = dialog.normalGeometry().size() if (
            dialog.isMaximized() or dialog.isFullScreen()
        ) else dialog.size()
        if size.isValid() and not size.isEmpty():
            settings.setValue('size', size)

    dialog.finished.connect(save_size)



def remember_image_review_size(dialog, name, table):
    """Remember adaptive image-review geometry.

    Default dimensions derive from the native font,
    thumbnail size, inventory columns and layout.

    Previously saved user-adjusted dimensions take
    precedence, subject to screen and minimum-size
    constraints. Window placement belongs to KDE.
    """
    from PySide6.QtWidgets import QHeaderView, QStyle

    dialog.ensurePolished()

    if dialog.layout() is not None:
        dialog.layout().activate()

    settings = QSettings('KIMng', name)

    saved = settings.value('size')

    if isinstance(saved, QSize) and not saved.isEmpty():
        _resize_to_screen(dialog, saved)

    else:
        metrics = table.fontMetrics()
        em = max(1, metrics.horizontalAdvance('M'))

        style = table.style()

        spacing = max(
            0,
            style.pixelMetric(QStyle.PM_LayoutHorizontalSpacing),
        )

        scroll_width = style.pixelMetric(
            QStyle.PM_ScrollBarExtent
        )

        header = table.horizontalHeader()
        width = scroll_width + 2 * table.frameWidth()

        for column in range(table.columnCount()):
            if table.isColumnHidden(column):
                continue

            item = table.horizontalHeaderItem(column)
            heading = item.text() if item is not None else ''

            heading_width = (
                metrics.horizontalAdvance(heading)
                + 3 * spacing
            )

            if heading in ('Original', 'Planned'):
                # Reserve useful filename space without
                # expanding to arbitrary filename lengths.
                filename_width = 16 * em

                if heading == 'Original':
                    filename_width += (
                        table.iconSize().width()
                        + spacing
                    )

                width += max(
                    heading_width,
                    filename_width + 2 * spacing,
                )

            elif (
                header.sectionResizeMode(column)
                == QHeaderView.ResizeToContents
            ):
                width += max(
                    heading_width,
                    min(
                        table.sizeHintForColumn(column),
                        18 * em,
                    ),
                )

            else:
                width += max(
                    heading_width,
                    9 * em,
                )

        # Account for the native layout surrounding the
        # table, including nested review containers.
        widget = table

        while widget is not None and widget is not dialog:
            parent = widget.parentWidget()

            if parent is None:
                break

            layout = parent.layout()

            if layout is not None:
                margins = layout.contentsMargins()
                width += margins.left() + margins.right()

            widget = parent

        minimum = dialog.minimumSizeHint()

        width = max(width, minimum.width())

        row_height = max(
            table.verticalHeader().defaultSectionSize(),
            table.iconSize().height() + 2 * spacing,
            metrics.height() + 2 * spacing,
        )

        visible_rows = min(
            5,
            max(3, table.rowCount()),
        )

        desired_table_height = (
            header.sizeHint().height()
            + visible_rows * row_height
            + 2 * table.frameWidth()
        )

        extra_height = max(
            0,
            desired_table_height
            - table.minimumSizeHint().height(),
            desired_table_height
            - table.minimumHeight(),
        )

        height = minimum.height() + extra_height

        _resize_to_screen(
            dialog,
            QSize(width, height),
        )

    dialog.finished.connect(
        lambda _: settings.setValue('size', dialog.size())
    )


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
        previous.setAccessibleDescription('Return to the previous settings step without applying changes')
        style_button(previous, 'back', workflow_colors=True)
        previous.clicked.connect(lambda _checked=False: back())
        row.addWidget(previous)
    row.addStretch()
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    apply = box.button(QDialogButtonBox.Ok)
    apply.setText('Apply Changes')
    apply.setAccessibleDescription('Apply the reviewed changes')
    cancel_button = box.button(QDialogButtonBox.Cancel)
    cancel_button.setAccessibleDescription('Cancel without applying changes')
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

    filtered = Signal()

    def __init__(
        self, table, parent=None, *,
        categories=None, search=None,
        explicit_selection=False,
        filter_label='Show:',
    ):
        super().__init__(parent)
        self.table = table
        self.search = search
        self.explicit_selection = explicit_selection
        self.populating = False
        self.sort_column = -1
        self.sort_order = Qt.AscendingOrder
        self._has_hidden_rows = False

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        label = QLabel(filter_label)
        self.status = QComboBox()
        self.status.setAccessibleName('Filter review status')

        for text, value in (
            categories if categories is not None else (
                ('All images', ''),
                ('Ready', 'change'),
                ('Skipped', 'skip'),
                ('Blocked', 'error'),
            )
        ):
            self.status.addItem(text, value)

        label.setBuddy(self.status)
        layout.addWidget(label)
        layout.addWidget(self.status, 1)
        layout.addStretch()

        header = self.table.horizontalHeader()
        header.setSectionsClickable(True)
        header.sortIndicatorChanged.connect(self.sort_changed)
        self.status.currentIndexChanged.connect(self.apply_filter)
        if self.search is not None:
            self.search.textChanged.connect(self.apply_filter)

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
        term = (
            self.search.text().strip().casefold()
            if self.search is not None else ''
        )
        table = self.table
        total = table.rowCount()

        # Fast-path O(1): when unfiltered and no rows were hidden, avoid
        # scanning the full table on every progressive update batch.
        if not wanted and not term and not self._has_hidden_rows:
            if (
                not self.explicit_selection
                and table.currentRow() < 0 and total > 0
            ):
                table.setCurrentCell(0, 0)
                table.selectRow(0)
            self.filtered.emit()
            return

        current = table.currentRow()
        first_visible = -1
        any_hidden = False

        table.setUpdatesEnabled(False)
        try:
            for row in range(total):
                item = table.item(row, 0)
                visible = item is not None and (
                    not wanted or
                    item.data(REVIEW_STATUS_ROLE) == wanted
                ) and (
                    not term or term in item.text().casefold()
                )
                hide = not visible
                if hide:
                    any_hidden = True
                    if self.explicit_selection:
                        for column in range(table.columnCount()):
                            cell = table.item(row, column)
                            if cell is not None:
                                cell.setSelected(False)
                if table.isRowHidden(row) != hide:
                    table.setRowHidden(row, hide)

                if visible and first_visible < 0:
                    first_visible = row
        finally:
            self._has_hidden_rows = any_hidden
            table.setUpdatesEnabled(True)

        if current < 0 or table.isRowHidden(current):
            if self.explicit_selection:
                from PySide6.QtCore import QItemSelectionModel

                # Changing a filter may change the preview, but must
                # not silently authorize a new batch selection.
                if first_visible >= 0:
                    table.selectionModel().setCurrentIndex(
                        table.model().index(first_visible, 0),
                        QItemSelectionModel.NoUpdate,
                    )
                else:
                    table.selectionModel().clearCurrentIndex()
            else:
                table.clearSelection()
                if first_visible >= 0:
                    table.setCurrentCell(first_visible, 0)
                    table.selectRow(first_visible)
                else:
                    table.setCurrentCell(-1, -1)

        self.filtered.emit()



class DestinationControls(QWidget):
    """Edit or choose a shared path. The workflow owns review and approval."""

    edited = Signal()
    submitted = Signal(str)
    validation_failed = Signal(str)
    chooser_opened = Signal()
    chooser_closed = Signal()

    def __init__(
        self, directory, initial_folder, chooser_title, *,
        editable=True, parent=None, preserve_alias=False,
        validator=None, allow_beside=True
    ):
        super().__init__(parent)
        self.initial_folder = initial_folder
        self.chooser_title = chooser_title
        self.preserve_alias = preserve_alias
        self.validator = validator
        self.allow_beside = allow_beside

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        # Keep the destination summary above the path and adjacent actions.
        summary_row = QHBoxLayout()
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        self.feedback.setAccessibleName('Destination status')
        summary_row.addWidget(self.feedback, 1)

        self.beside = QPushButton('Beside each source')
        self.beside.setAutoDefault(False)
        self.beside.setAccessibleDescription('Save outputs beside each source file')
        self.beside.clicked.connect(self.reset_directory)
        self.beside.setVisible(allow_beside)
        layout.addLayout(summary_row)

        path_row = QHBoxLayout()
        self.entry = QLineEdit()
        if not editable:
            style_read_only_field(self.entry)
        self.entry.setAccessibleName('Destination directory')
        self.feedback.setBuddy(self.entry)
        if editable:
            path_row.addWidget(self.entry, 1)
        else:
            from PySide6.QtWidgets import QSizePolicy

            self.entry.setMinimumWidth(0)
            self.entry.setSizePolicy(
                QSizePolicy.Expanding,
                QSizePolicy.Fixed,
            )
            path_row.addWidget(self.entry, 1)

            def fit_read_only_path(*_):
                self.entry.setVisible(bool(self.entry.text()))
                metrics = self.entry.fontMetrics()
                margins = self.entry.textMargins()

                width = (
                    metrics.horizontalAdvance(self.entry.text())
                    + margins.left()
                    + margins.right()
                    + 20
                )

                self.entry.setMaximumWidth(max(0, width))
                self.entry.updateGeometry()

            self.entry.textChanged.connect(fit_read_only_path)
            self._fit_read_only_path = fit_read_only_path

        self.choose = QPushButton('Change Destination…')
        self.choose.setAutoDefault(False)
        self.choose.setAccessibleDescription('Choose a destination directory for output files')
        self.choose.setIcon(QIcon.fromTheme('document-open-folder'))
        self.choose.clicked.connect(self.choose_directory)
        path_row.addWidget(self.choose)
        path_row.addWidget(self.beside)

        if not editable:
            path_row.addStretch(0)

        layout.addLayout(path_row)

        self.set_current(directory)

        self.entry.textChanged.connect(self._edited)
        self.entry.returnPressed.connect(self.submit)

    def _edited(self, value):
        self.beside.setEnabled(self.allow_beside and bool(value))
        self.edited.emit()

    def set_current(self, directory):
        if self.entry.text() != directory:
            blocked = self.entry.blockSignals(True)
            try:
                set_exact(self.entry, directory)
            finally:
                self.entry.blockSignals(blocked)
        fit_path = getattr(self, '_fit_read_only_path', None)
        if fit_path is not None:
            fit_path()

        self.beside.setEnabled(self.allow_beside and bool(directory))
        self.feedback.setText(
            'Destination:' if directory
            else 'Destination: Beside each source'
        )

    def choose_directory(self):
        value = self.entry.text().strip()
        initial = value if value and Path(value).is_dir() else self.initial_folder
        self.chooser_opened.emit()
        try:
            if self.preserve_alias:
                selected = QFileDialog.getExistingDirectory(
                    self, self.chooser_title, initial,
                    QFileDialog.ShowDirsOnly
                    | QFileDialog.DontResolveSymlinks
                    | QFileDialog.DontUseNativeDialog
                    | QFileDialog.DontUseCustomDirectoryIcons,
                )
            else:
                selected = QFileDialog.getExistingDirectory(
                    self,
                    self.chooser_title,
                    initial,
                    QFileDialog.ShowDirsOnly
                    | QFileDialog.DontUseNativeDialog
                    | QFileDialog.DontUseCustomDirectoryIcons,
                )
        finally:
            self.chooser_closed.emit()
        if selected:
            if selected != self.entry.text():
                blocked = self.entry.blockSignals(True)
                try:
                    set_exact(self.entry, selected)
                finally:
                    self.entry.blockSignals(blocked)
                fit_path = getattr(self, '_fit_read_only_path', None)
                if fit_path is not None:
                    fit_path()

                self.beside.setEnabled(self.allow_beside and bool(selected))
                # Always invalidate prior approval before validation/submit.
                self.edited.emit()
            self.submit()

    def reset_directory(self):
        if self.allow_beside:
            self.entry.clear()
            self.submit()

    def submit(self):
        try:
            if not self.allow_beside and not self.entry.text():
                raise ValueError('Choose an output directory.')
            if self.validator is not None:
                directory = self.validator(self.entry.text())
            else:
                directory = validate_shared_directory(
                    self.entry.text(),
                    preserve_alias=self.preserve_alias,
                )
        except ValueError as error:
            self.feedback.setText(str(error))
            self.validation_failed.emit(str(error))
        else:
            self.submitted.emit(directory)



class DestinationReviewLifecycle:
    """Shared destination editing and approval invalidation.

    Directory validation remains with DestinationControls.
    Planning and approval remain with the consuming action.
    Callbacks return False on synchronous planning failure.
    None also supports asynchronous planning owned by the action.
    Set debounce_ms=None when the consumer submits on editingFinished.
    """

    def __init__(
        self,
        controls,
        parent,
        *,
        invalidate,
        replan,
        unchanged,
        debounce_ms=300,
    ):
        from PySide6.QtCore import QTimer

        self.controls = controls
        self.invalidate = invalidate
        self.replan = replan
        self.unchanged = unchanged

        self.directory = controls.entry.text()
        self.dirty = False
        self.closed = False
        self._last_failed = False
        self.debounce = debounce_ms is not None

        self.timer = QTimer(parent)
        self.timer.setSingleShot(True)
        if self.debounce:
            self.timer.setInterval(debounce_ms)
        self.timer.timeout.connect(self.submit)

        controls.edited.connect(self.edited)
        controls.submitted.connect(self.submitted)
        controls.validation_failed.connect(self._validation_failed)

        parent.finished.connect(self.close)

    def _validation_failed(self, message):
        # Stop the debounce timer so an invalid directory is not re-submitted
        # in a loop, while keeping dirty=True so Apply Changes stays disabled.
        self.timer.stop()
        if not self.closed:
            self.dirty = True
            self._last_failed = True
            self.invalidate()
            self.controls.feedback.setText(message)

    def edited(self, *_):
        if self.closed:
            return

        self.dirty = True
        self.invalidate()
        if self.debounce:
            self.timer.start()

    def submit(self, *_):
        self.timer.stop()

        if self.closed or not self.dirty:
            return

        self.controls.submit()

    def submitted(self, directory):
        self.timer.stop()

        if self.closed:
            return

        previous = self.directory

        if directory == previous and not self._last_failed:
            self.controls.set_current(directory)
            callback = self.unchanged
        else:
            self.controls.set_current(directory)
            callback = lambda: self.replan(directory)

        # No old approval survives an unsuccessful submission.
        self.dirty = True
        self.invalidate()

        if callback() is False:
            self.directory = previous
            self._last_failed = True
            return

        if not self.closed:
            self.directory = directory
            self.dirty = False
            self._last_failed = False

    def sync_directory(self, directory):
        """Synchronize tracked destination after external/navigation updates."""
        self.timer.stop()
        self.directory = directory
        self.dirty = False
        self._last_failed = False

    def close(self, *_):
        if self.closed:
            return

        self.closed = True
        self.timer.stop()
        for signal, slot in (
            (self.controls.edited, self.edited),
            (self.controls.submitted, self.submitted),
            (self.controls.validation_failed, self._validation_failed),
        ):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass


class RecipeReviewSummary(QWidget):
    """Optional presentation of a resolved Recipe and its steps."""

    def __init__(self, parent=None):
        super().__init__(parent)

        from PySide6.QtWidgets import (
            QToolButton, QPlainTextEdit, QPushButton,
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 4)
        layout.setSpacing(4)

        self.heading = QLabel()
        self.heading.setTextFormat(Qt.PlainText)
        self.heading.setWordWrap(True)

        from kim_ui import information_summary

        information_summary(self.heading)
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

        from PySide6.QtGui import QIcon

        self.edit_button = QPushButton(
            QIcon.fromTheme('document-edit'),
            'Edit Recipe…',
        )
        self.edit_button.setAutoDefault(False)
        self.edit_button.setToolTip(
            'Edit the exact Recipe used for this review'
        )
        self.edit_button.hide()

        layout.addWidget(
            self.edit_button, 0, Qt.AlignLeft
        )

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


    def enable_recipe_editing(self, callback):
        self.toggle.setChecked(False)
        self.toggle.hide()
        self.details.hide()
        self.edit_button.clicked.connect(callback)
        self.edit_button.show()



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
            for i in range(self.table.model().columnCount())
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

        for column in range(self.table.model().columnCount()):
            text = str(self.table.model().headerData(column, Qt.Horizontal) or '')

            width = max(
                self.header.minimumSectionSize(),
                metrics.horizontalAdvance(text) + padding,
            )

            if column in self.compact_columns and hasattr(self.table, 'item'):
                cell_metrics = self.table.fontMetrics()
                seen_texts = set()
                sample_limit = min(self.table.rowCount(), 256)

                for row in range(sample_limit):
                    cell = self.table.item(row, column)
                    if cell is None:
                        continue
                    cell_text = cell.text()
                    if cell_text in seen_texts:
                        continue
                    seen_texts.add(cell_text)
                    width = max(
                        width,
                        cell_metrics.horizontalAdvance(
                            cell_text
                        ) + padding,
                    )
                    if len(seen_texts) >= 64:
                        break

            elif text == 'Original':
                width = max(
                    width,
                    self.table.iconSize().width()
                    + metrics.horizontalAdvance('MMMM')
                    + padding,
                )

            if text == 'Status':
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

        count = self.table.model().columnCount()
        available = self.table.viewport().width()

        if (
            count != len(self.weights)
            or available <= 0
        ):
            return

        hidden = [self.table.isColumnHidden(index) for index in range(count)]
        visible_indices = [index for index, is_hidden in enumerate(hidden) if not is_hidden]
        if not visible_indices:
            return

        minimums = self.minimum_widths()
        visible_minimums = [0 if hidden[index] else minimum for index, minimum in enumerate(minimums)]

        if available < sum(visible_minimums):
            # At an exceptionally narrow size, preserve readable
            # headings rather than conceal or crush columns.
            widths = visible_minimums
        else:
            extra = available - sum(visible_minimums)
            weights = [
                0 if (hidden[index] or index in self.compact_columns) else weight
                for index, weight in enumerate(self.weights)
            ]

            if not any(weights):
                weights = [0 if hidden[index] else weight for index, weight in enumerate(self.weights)]

            weight_total = sum(weights)

            widths = [
                0 if hidden[index] else (minimum + int(extra * weight / weight_total))
                for index, (minimum, weight) in enumerate(zip(visible_minimums, weights))
            ]

            first_flexible = next(
                index for index, weight in enumerate(weights)
                if weight > 0
            )
            widths[first_flexible] += available - sum(widths)

        self.adjusting = True

        try:
            for column, width in enumerate(widths):
                if hidden[column]:
                    continue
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

    for index in range(table.model().columnCount()):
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
            len(widths) != table.model().columnCount()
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
                    len(saved_weights) == table.model().columnCount()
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
            for index in range(table.model().columnCount())
        ],
    )


def fit_review_rows(
    table, maximum_rows=6, *,
    expandable=False, resize_rows=True,
):
    """Size a bounded review table using native row metrics."""
    if resize_rows:
        table.resizeRowsToContents()

    height = (
        table.horizontalHeader().height()
        + 2 * table.frameWidth()
        + sum(
            table.rowHeight(index)
            for index in range(
                min(table.model().rowCount(), maximum_rows)
            )
        )
        + 4
    )

    if table.horizontalScrollBar().isVisible():
        height += table.horizontalScrollBar().sizeHint().height()

    if expandable:
        from PySide6.QtWidgets import QSizePolicy

        table.setMaximumHeight(16777215)
        table.setMinimumHeight(height)
        policy = table.sizePolicy()
        policy.setVerticalPolicy(QSizePolicy.Expanding)
        table.setSizePolicy(policy)
    else:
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
    table.setTabKeyNavigation(False)
    table.setAlternatingRowColors(True)
    table.setWordWrap(False)
    table.verticalHeader().hide()
    table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    if not table.accessibleName():
        table.setAccessibleName('Review changes')

    configure_review_columns(
        table, settings_name, widths,
        adaptive=True,
        compact_columns=compact_columns,
    )


def _row_text_colors(table, row):
    """Mute unchanged results without using disabled-control contrast."""
    from PySide6.QtGui import QPalette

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
    return normal, background


def skipped_value_color(table, row):
    from PySide6.QtGui import QColor
    normal, background = _row_text_colors(table, row)
    return QColor(
        round(normal.red() * 0.78 + background.red() * 0.22),
        round(normal.green() * 0.78 + background.green() * 0.22),
        round(normal.blue() * 0.78 + background.blue() * 0.22),
    )


def style_skipped_values(table, row, first_column=2, *, shade=False):
    from PySide6.QtGui import QBrush, QColor
    muted = skipped_value_color(table, row)
    if shade:
        normal, background = _row_text_colors(table, row)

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

        if shade:
            tint = QColor(
                round(background.red() * .94 + normal.red() * .06),
                round(background.green() * .94 + normal.green() * .06),
                round(background.blue() * .94 + normal.blue() * .06),
            )
            item.setBackground(QBrush(tint))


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





from PySide6.QtCore import QThread, Signal


class AcknowledgedBatchWorker(QThread):
    """Deliver one bounded result batch at a time with cancellation-safe backpressure.

    GUI consumers should verify sender identity and call acknowledge_batch()
    in a finally block so the producer cannot accumulate unbounded queues.
    Call cancel() when stopping the worker to wake any in-flight acknowledgment
    wait immediately without waiting for the poll interval.
    """

    batch_ready = Signal(object)

    def __init__(self, parent=None, *, generation=None):
        super().__init__(parent)

        from threading import Event

        self._batch_consumed = Event()
        self._cancelled = Event()
        self.generation = generation
        self._in_flight = False
        self.max_in_flight = 0
        self.emitted_batches = 0

    def is_cancelled(self):
        return self._cancelled.is_set() or self.isInterruptionRequested()

    def cancel(self):
        self._cancelled.set()
        self.requestInterruption()
        self._batch_consumed.set()

    def acknowledge_batch(self):
        self._in_flight = False
        self._batch_consumed.set()

    def emit_batch(self, batch):
        if self.is_cancelled() or not batch:
            return not self.is_cancelled()

        payload = tuple(batch)
        self._batch_consumed.clear()
        # Close lost-wakeup race if cancel() ran immediately before clear().
        if self.is_cancelled():
            self._batch_consumed.set()
            return False

        self._in_flight = True
        self.max_in_flight = max(self.max_in_flight, 1)
        self.emitted_batches += 1
        self.batch_ready.emit(payload)

        while not self._batch_consumed.wait(0.025):
            if self.is_cancelled():
                self._in_flight = False
                return False

        self._in_flight = False
        return not self.is_cancelled()

    def emit_batches(self, items, *, batch_size=16, flush_interval=0.025):
        """Emit items in acknowledged batches bounded by count or flush interval."""
        from time import monotonic

        limit = max(1, int(batch_size))
        batch = []
        deadline = 0.0
        for item in items:
            if self.is_cancelled():
                return False
            batch.append(item)
            if len(batch) >= limit or monotonic() >= deadline:
                if not self.emit_batch(batch):
                    return False
                batch.clear()
                deadline = monotonic() + flush_interval
        if batch:
            return self.emit_batch(batch)
        return not self.is_cancelled()


class ReviewPreparationWorker(QThread):
    """Cancellable preparation owned by the actual review dialog."""

    entry_ready = Signal(int, object)

    def __init__(self, parent, prepare):
        super().__init__(parent)

        from threading import Event

        self.prepare = prepare
        self.result = None
        self.error = None
        self._cancelled = Event()

    @property
    def was_cancelled(self):
        return self._cancelled.is_set()

    def run(self):
        from kim_process import (
            inspection_context,
            checkpoint,
            ProcessCancelled,
        )

        self.result = None
        self.error = None

        try:
            with inspection_context(
                cancelled=lambda: (
                    self.was_cancelled
                    or self.isInterruptionRequested()
                )
            ):
                checkpoint()

                result = self.prepare(
                    self.entry_ready.emit
                )

                checkpoint()

                self.result = result

        except ProcessCancelled as exc:
            self._cancelled.set()
            self.error = exc

        except Exception as exc:
            self.error = exc

        finally:
            if (
                self.was_cancelled
                or self.isInterruptionRequested()
            ):
                self._cancelled.set()
                self.result = None

    def stop(self):
        self._cancelled.set()
        self.requestInterruption()
        self.wait()
        self.result = None






class ImageReviewComparison(QWidget):
    """Shared selected-image comparison for reviewed transformations."""

    def __init__(self, parent=None):
        super().__init__(parent)

        from kim_photo_selection import ImageCanvas

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.labels = []
        self.canvases = []

        for name in ('Original', 'Planned'):
            pane = QVBoxLayout()

            from kim_ui import information_summary

            label = QLabel(name)
            label.setTextFormat(Qt.PlainText)
            information_summary(label)
            pane.addWidget(label)

            canvas = ImageCanvas(self)
            canvas.setMinimumHeight(145)
            canvas.setAccessibleName(name + ' image preview')

            pane.addWidget(canvas, 1)
            layout.addLayout(pane, 1)

            self.labels.append(label)
            self.canvases.append(canvas)

    def show_images(
        self, original=None, planned=None,
        original_dimensions=None, planned_dimensions=None,
        message=''
    ):
        from PySide6.QtGui import QImage

        for index, (name, image, dimensions) in enumerate((
            ('Original', original, original_dimensions),
            ('Planned', planned, planned_dimensions),
        )):
            label = name

            if dimensions:
                label += (
                    f': {dimensions[0]} × {dimensions[1]}'
                )

            self.labels[index].setText(label)

            canvas = self.canvases[index]
            canvas.image = (
                QImage(image)
                if image is not None
                else QImage()
            )
            canvas.message = message or 'Preview unavailable'
            canvas.update()

    def clear(self, message='Select an image'):
        self.show_images(message=message)


def configure_persistent_review(
    dialog, table, settings_name, widths,
    compact_columns=(), default_size=None,
):
    """Attach shared column presentation and persistent geometry."""
    from PySide6.QtCore import QSize

    configure_image_review_table(
        table,
        settings_name,
        widths,
        compact_columns=compact_columns,
    )

    dialog.finished.connect(
        lambda _: save_review_columns(table, settings_name)
    )

    if default_size is not None:
        remember_dialog_size(
            dialog, settings_name,
            QSize(*default_size),
        )



def fit_transform_review_rows(table, maximum_rows=8, minimum_rows=4):
    """Fit native row metrics without reserving empty table space."""
    from PySide6.QtWidgets import QStyle, QSizePolicy

    table.ensurePolished()

    header = table.horizontalHeader()
    header.ensurePolished()

    visible_rows = min(table.rowCount(), maximum_rows)

    for row in range(visible_rows):
        table.resizeRowToContents(row)

    header_height = max(
        header.height(),
        header.sizeHint().height(),
    )

    minimum_row = (
        table.fontMetrics().height()
        + 2 * table.style().pixelMetric(
            QStyle.PM_FocusFrameVMargin,
            None,
            table,
        )
        + 4
    )

    rows_height = sum(
        max(table.rowHeight(row), minimum_row)
        for row in range(visible_rows)
    )

    rows_height += max(
        0, min(minimum_rows, maximum_rows) - visible_rows
    ) * minimum_row

    horizontal_scroll = 0

    if header.length() > table.viewport().width():
        horizontal_scroll = table.horizontalScrollBar().sizeHint().height()

    height = (
        header_height
        + rows_height
        + 2 * table.frameWidth()
        + horizontal_scroll
        + 4
    )

    table.setSizePolicy(
        QSizePolicy.Expanding,
        QSizePolicy.Fixed,
    )

    table.setFixedHeight(height)



class ReviewPreviewTask(QThread):
    """One interruptible preview task with GUI-thread delivery.

    The operation produces data only. Its completion callback
    runs in the owning GUI thread and never authorizes publication.
    """

    def __init__(self, operation, completed, parent):
        super().__init__(parent)

        self.operation = operation
        self.completed = completed
        self.value = None
        self.error = ""
        self.was_cancelled = False

        self.finished.connect(
            self._deliver,
            Qt.ConnectionType.QueuedConnection,
        )

    @trace_span("preview.prepare", detail=False)
    def run(self):
        from kim_process import (
            checkpoint,
            inspection_context,
            ProcessCancelled,
        )

        try:
            with inspection_context(
                cancelled=self.isInterruptionRequested
            ):
                checkpoint()
                self.value = self.operation()
                checkpoint()

        except ProcessCancelled:
            self.was_cancelled = True
            self.value = None

        except Exception as error:
            self.error = str(error)
            self.value = None

        finally:
            self.operation = None

    @Slot()
    def _deliver(self):
        callback = self.completed
        self.completed = None

        try:
            if callback is not None:
                callback(
                    self,
                    self.value,
                    self.error,
                    self.was_cancelled
                    or self.isInterruptionRequested(),
                )
        finally:
            self.value = None
            self.deleteLater()

    def discard(self, *, wait=False):
        """Invalidate queued delivery before owner destruction."""
        self.completed = None
        self.requestInterruption()

        if wait:
            self.wait()
            self.value = None
            self.deleteLater()


class TransformReviewPreview(QWidget):
    """Selected-image preview loading with bounded retained images.

    Preview work never authorizes publication or changes the plan.
    """

    def __init__(self, parent, comparison, plan):
        super().__init__(parent)

        from collections import OrderedDict
        from PySide6.QtCore import QTimer

        self.hide()
        self.comparison = comparison
        self.cache = OrderedDict()
        self.maximum_cached = 4

        self.entries = {
            entry["source"]: entry
            for entry in (plan or {}).get("entries", [])
        }

        self.generation = 0
        self.requested = None
        self.worker = None
        self.closed = False

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.start)

        parent.finished.connect(self.close_preview)

    def clear(self):
        self.generation += 1
        self.requested = None
        self.timer.stop()

        if self.worker is not None:
            self.worker.requestInterruption()

        self.comparison.clear()

    def close_preview(self, *_):
        self.closed = True
        self.generation += 1
        self.requested = None
        self.timer.stop()
        self.cache.clear()

        if self.worker is not None:
            self.worker.requestInterruption()

    def request(self, item):
        self.generation += 1
        self.timer.stop()

        self.requested = dict(item)

        if self.worker is not None:
            self.worker.requestInterruption()

        self.comparison.show_images(
            item.get("original"),
            item.get("result"),
            item.get("orig_dims"),
            item.get("result_dims"),
            message=item.get("error") or "",
        )

        if item.get("error"):
            self.requested = None
            return

        self.timer.start()

    def start(self):
        if self.closed or self.requested is None:
            return

        if self.worker is not None:
            return

        from PySide6.QtGui import QTransform

        item = self.requested
        generation = self.generation

        source = item["source"]
        entry = self.entries.get(source)

        if entry is None:
            return

        angle = str(item.get("angle", entry.get("angle", "")))

        operation = str(
            entry.get("operation", "")
        ).lower()

        label = str(
            item.get("rotation_label", "")
        ).lower()

        if not operation:
            if label.startswith("flop"):
                operation = "flop"
            elif label.startswith("flip"):
                operation = "flip"

        operation = operation.lstrip("-")

        # Transform review rows store the canonical selection as "action".
        action = str(item.get("action", entry.get("action", "")))
        if action in ("flip", "flop"):
            operation = action
        elif action:
            angle = action

        expected = tuple(entry.get("identity") or ())

        if not expected:
            return

        size = self.comparison.size()
        ratio = self.comparison.devicePixelRatioF()

        edge = min(
            2048,
            max(
                1024,
                int(max(size.width(), size.height()) * ratio),
            ),
        )

        key = (
            source,
            expected,
            angle,
            operation,
            edge,
        )

        if key in self.cache:
            try:
                if tuple(identity(source)) != expected:
                    self.cache.pop(key, None)
                    raise ValueError("Image changed since review")
            except (OSError, ValueError) as exc:
                self.comparison.show_images(
                    None,
                    None,
                    item.get("orig_dims"),
                    item.get("result_dims"),
                    message=str(exc),
                )
                return

            original, planned = self.cache[key]
            self.cache.move_to_end(key)

            self.comparison.show_images(
                original,
                planned,
                item.get("orig_dims"),
                item.get("result_dims"),
            )
            return

        def render():
            from kim_photo_selection import read_thumbnail
            from kim_process import checkpoint

            original, stamp = read_thumbnail(
                source,
                QSize(edge, edge),
                auto_orient=False,
                allow_upscale=False,
            )

            if tuple(stamp) != expected:
                raise ValueError("Image changed since review")

            checkpoint()

            if operation in ("flip", "flop"):
                planned = original.mirrored(
                    operation == "flop",
                    operation == "flip",
                )

            elif angle == "EXIF":
                planned, oriented_stamp = read_thumbnail(
                    source,
                    QSize(edge, edge),
                    auto_orient=True,
                    allow_upscale=False,
                )

                if tuple(oriented_stamp) != expected:
                    raise ValueError("Image changed since review")

            elif angle == "SKIP":
                planned = original

            elif angle:
                planned = original.transformed(
                    QTransform().rotate(float(angle)),
                    Qt.SmoothTransformation,
                )

            else:
                raise ValueError(
                    "Unsupported review preview transformation"
                )

            checkpoint()

            if tuple(identity(source)) != expected:
                raise ValueError("Image changed during preview")

            if original.isNull() or planned.isNull():
                raise ValueError("Preview unavailable")

            return original, planned

        def completed(task, value, error, cancelled):
            if self.worker is not task:
                return

            try:
                if not cancelled and not self.closed:
                    original, planned = (
                        value if value is not None
                        else (None, None)
                    )

                    self.receive(
                        generation, key,
                        original, planned, error,
                    )
            finally:
                self.worker_finished()

        thread = ReviewPreviewTask(
            render,
            completed,
            QApplication.instance(),
        )

        self.worker = thread
        self.running_generation = generation

        thread.start()

    def receive(self, generation, key, original, planned, error):
        if self.closed or generation != self.generation:
            return

        item = self.requested

        if item is None:
            return

        if error:
            self.comparison.show_images(
                None,
                None,
                item.get("orig_dims"),
                item.get("result_dims"),
                message=error,
            )
            return

        try:
            if tuple(identity(key[0])) != key[1]:
                raise ValueError("Image changed during preview")
        except (OSError, ValueError) as exc:
            self.comparison.show_images(
                None,
                None,
                item.get("orig_dims"),
                item.get("result_dims"),
                message=str(exc),
            )
            return

        self.cache[key] = original, planned
        self.cache.move_to_end(key)

        while len(self.cache) > self.maximum_cached:
            self.cache.popitem(last=False)

        self.comparison.show_images(
            original,
            planned,
            item.get("orig_dims"),
            item.get("result_dims"),
        )

    def worker_finished(self):
        self.worker = None

        if self.closed or self.requested is None:
            return

        if self.running_generation != self.generation:
            self.timer.start()


def _preview_srgb_thumbnail(path, edge):
    """Read a bounded display thumbnail converted to sRGB."""
    from PySide6.QtGui import QColorSpace
    from kim_photo_selection import read_thumbnail

    image, _ = read_thumbnail(
        path, QSize(edge, edge), allow_upscale=False
    )
    space = image.colorSpace()
    display = QColorSpace(QColorSpace.NamedColorSpace.SRgb)
    if space.isValid() and space != display:
        image = image.convertedToColorSpace(display)
        if image.isNull():
            raise ValueError('Cannot display the embedded color profile')
    return image


def _format_preview_size(byte_count):
    if byte_count < 1024:
        return f'{byte_count} B'
    if byte_count < 1024 * 1024:
        return f'{byte_count / 1024:.1f} KB'
    return f'{byte_count / (1024 * 1024):.2f} MB'


def _normalize_preview_format(name):
    value = str(name or '').strip().lower().lstrip('.')
    return {
        'jpg': 'jpeg',
        'jpe': 'jpeg',
        'jfif': 'jpeg',
        'tif': 'tiff',
        'hif': 'heif',
    }.get(value, value)


def _preview_recipe_signature(recipe_json, state_json):
    """Build a cache signature excluding non-visual destination/name fields."""
    import json

    try:
        recipe = json.loads(recipe_json)
        for key in ('destination', 'name', 'id', 'description'):
            recipe.pop(key, None)
        state = json.loads(state_json)
        for key in ('_source_stem', 'output_filename', 'destination'):
            state.pop(key, None)
        props = state.get('properties')
        if isinstance(props, dict):
            props = dict(props)
            props.pop('_proposed_output', None)
            state['properties'] = props
        return (
            json.dumps(recipe, sort_keys=True),
            json.dumps(state, sort_keys=True),
        )
    except (TypeError, ValueError):
        return (recipe_json, state_json)


def _preview_edge_tier(comparison):
    """Quantize preview resolution so minor resizes reuse cached encodes."""
    size = comparison.size()
    ratio = comparison.devicePixelRatioF()
    requested = int(max(size.width(), size.height()) * ratio)
    return 1024 if requested > 640 else 640


class RecipeReviewPreview(QWidget):
    """Asynchronous, bounded planned-image preview for recipe reviews.

    Executes the approved recipe pipeline inside a private temporary
    directory without mutating originals, modifying plans, or authorizing
    publication. Keeps at most one active worker owned until termination
    so rapid selection changes, destination changes, cancellation and
    dialog closure never spawn overlapping workers or leak threads.
    """

    original_ready = Signal(int, object, object, object)

    def __init__(self, parent, comparison):
        super().__init__(parent)
        from collections import OrderedDict
        from PySide6.QtCore import QTimer

        self.hide()
        self.comparison = comparison
        self.cache = OrderedDict()
        self.maximum_cached = 4

        self.generation = 0
        self.requested = None
        self.worker = None
        self.closed = False

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.start)

        self.original_ready.connect(
            self._on_original_ready,
            Qt.ConnectionType.QueuedConnection,
        )
        parent.finished.connect(self.close_preview)

    @Slot(int, object, object, object)
    def _on_original_ready(self, generation, original_img, orig_dims, planned_dims):
        if self.closed or generation != self.generation:
            return
        self.comparison.show_images(
            original_img,
            None,
            orig_dims,
            planned_dims,
            message='Generating planned preview…',
        )

    def clear(self, message='Select an image'):
        self.generation += 1
        self.requested = None
        self.timer.stop()

        # Keep ownership of the active worker until it finishes so
        # overlapping workers cannot start and close_preview() can drain it.
        if self.worker is not None:
            self.worker.requestInterruption()

        self.comparison.clear(message)

    def close_preview(self, *_):
        self.closed = True
        self.generation += 1
        self.requested = None
        self.timer.stop()
        self.cache.clear()

        if self.worker is not None:
            self.worker.discard(wait=True)
            self.worker = None

    def _show_cached(self, entry, orig_dims, planned_dims, fmt, *, original_only_reason=''):
        original, planned, encoded_bytes = entry
        if original_only_reason:
            self.comparison.show_images(
                original,
                None,
                orig_dims,
                None,
                message=original_only_reason,
            )
            return
        self.comparison.show_images(
            original,
            planned,
            orig_dims,
            planned_dims,
        )
        label = 'Planned'
        if planned_dims:
            label += f': {planned_dims[0]} × {planned_dims[1]}'
        meta = [part for part in (fmt, _format_preview_size(encoded_bytes)) if part]
        if meta:
            label += f' ({", ".join(meta)})'
        self.comparison.labels[1].setText(label)

    def request(
        self, row, *, original_only_reason='',
        orig_dims=None, planned_dims=None, fmt='',
        source_path='', expected_identity=None,
    ):
        self.generation += 1
        self.timer.stop()

        if self.worker is not None:
            self.worker.requestInterruption()

        approved = getattr(row, 'approved', None) if row is not None else None
        original_only = bool(original_only_reason or approved is None)
        edge = _preview_edge_tier(self.comparison)

        if original_only:
            resolved_source = str(
                source_path
                or (getattr(row, 'source', '') if row is not None else '')
            )
            if not resolved_source:
                self.requested = None
                self.comparison.show_images(
                    None,
                    None,
                    orig_dims,
                    None,
                    message=original_only_reason or 'Preview unavailable',
                )
                return
            expected = tuple(expected_identity) if expected_identity else None
            key = ('original-only', resolved_source, edge)
            if key in self.cache:
                cached_original, cached_identity = self.cache[key]
                try:
                    import os
                    from kim_process import source_token

                    live_identity = source_token(os.lstat(resolved_source))
                    if (
                        cached_identity is None
                        or live_identity != cached_identity
                        or (expected is not None and live_identity != expected)
                    ):
                        self.cache.pop(key, None)
                        raise ValueError('Image changed since review')
                except (OSError, ValueError) as exc:
                    self.cache.pop(key, None)
                    self.requested = None
                    self.comparison.show_images(
                        None,
                        None,
                        orig_dims,
                        None,
                        message=str(exc),
                    )
                    return
                self.cache.move_to_end(key)
                self.requested = None
                self._show_cached(
                    (cached_original, None, 0), orig_dims, None, fmt,
                    original_only_reason=original_only_reason or 'Preview unavailable',
                )
                return
            self.requested = (
                None, resolved_source, expected, orig_dims, None, fmt,
                key, edge, original_only_reason or 'Preview unavailable',
            )
            self.comparison.show_images(
                None,
                None,
                orig_dims,
                None,
                message=original_only_reason or 'Preview unavailable',
            )
            self.timer.start()
            return

        expected = tuple(approved.identity)
        signature = _preview_recipe_signature(
            approved.recipe_json, approved.state_json
        )
        key = (approved.source, expected, signature, edge)

        if key in self.cache:
            try:
                import os
                from kim_process import source_token

                info = os.lstat(approved.source)
                if source_token(info) != expected:
                    self.cache.pop(key, None)
                    raise ValueError('Image changed since review')
            except (OSError, ValueError) as exc:
                self.requested = None
                self.comparison.show_images(
                    None,
                    None,
                    orig_dims,
                    planned_dims,
                    message=str(exc),
                )
                return

            self.cache.move_to_end(key)
            self.requested = None
            original_img, planned_img, encoded_bytes, verified_dims, verified_fmt = (
                self.cache[key]
            )
            self._show_cached(
                (original_img, planned_img, encoded_bytes),
                orig_dims, verified_dims, verified_fmt,
            )
            return

        self.requested = (
            approved, approved.source, expected, orig_dims, planned_dims,
            fmt, key, edge, '',
        )
        self.comparison.show_images(
            None,
            None,
            orig_dims,
            planned_dims,
            message='Generating planned preview…',
        )
        self.timer.start()

    def start(self):
        if self.closed or self.requested is None or self.worker is not None:
            return

        (
            approved, resolved_source, expected, orig_dims, planned_dims,
            fmt, key, edge, original_only_reason,
        ) = self.requested
        generation = self.generation

        def render():
            import json
            import os
            import stat
            import tempfile
            from PySide6.QtGui import QImageReader
            from kim_process import checkpoint, open_inspection_fd, source_token
            from kim_psd_source import source_session
            from kim_recipe_core import enabled_steps, handler
            from kim_recipe_image import checked_input_headers

            source_path = Path(resolved_source)
            before_path = os.stat(source_path, follow_symlinks=False)
            if not stat.S_ISREG(before_path.st_mode):
                raise ValueError('Preview unavailable')
            actual_expected = (
                expected if expected is not None else source_token(before_path)
            )
            if source_token(before_path) != actual_expected:
                raise ValueError('Image changed since review')

            with (
                tempfile.TemporaryDirectory(
                    prefix='kimng-webexport-preview-'
                ) as tmp,
                source_session(),
                checked_input_headers({}),
            ):
                scratch = Path(tmp)
                original_copy = scratch / 'input'
                srcfd = open_inspection_fd(source_path)
                with os.fdopen(srcfd, 'rb') as inp, original_copy.open('xb') as out:
                    before = os.fstat(inp.fileno())
                    if (
                        not stat.S_ISREG(before.st_mode)
                        or source_token(before) != actual_expected
                    ):
                        raise ValueError('Image changed before preview')
                    while block := inp.read(1024 * 1024):
                        checkpoint()
                        out.write(block)
                    if source_token(os.fstat(inp.fileno())) != actual_expected:
                        raise ValueError('Image changed during preview')
                os.utime(original_copy, ns=(before.st_atime_ns, before.st_mtime_ns))

                original_img = _preview_srgb_thumbnail(original_copy, edge)
                checkpoint()

                if approved is None:
                    after_path = os.stat(source_path, follow_symlinks=False)
                    if (
                        not stat.S_ISREG(after_path.st_mode)
                        or source_token(after_path) != actual_expected
                    ):
                        raise ValueError('Image changed during preview')
                    if original_img.isNull():
                        raise ValueError('Preview unavailable')
                    return original_img, None, 0, None, '', actual_expected

                # Publish Original thumbnail immediately while recipe encoding runs.
                if not original_img.isNull():
                    self.original_ready.emit(
                        generation, original_img, orig_dims, planned_dims
                    )

                recipe = json.loads(approved.recipe_json)
                state = json.loads(approved.state_json)
                if state.get('_source_stem') is None:
                    state['_source_stem'] = source_path.stem
                output_path = scratch / ('output.' + state['extension'])
                handler(recipe['media']).execute(
                    original_copy,
                    output_path,
                    enabled_steps(recipe['steps']),
                    state,
                )
                checkpoint()
                if (
                    not output_path.is_file()
                    or output_path.is_symlink()
                    or output_path.stat().st_size == 0
                ):
                    raise ValueError('Preview encoder returned no image')

                # Independently verify encoded format and dimensions via header
                # inspection before reading the display thumbnail.
                reader = QImageReader(str(output_path))
                reader.setAutoTransform(True)
                actual_fmt_raw = bytes(reader.format()).decode('ascii', errors='replace')
                actual_size = reader.size()
                if not actual_size.isValid():
                    raise ValueError('Preview output dimensions are invalid')
                actual_dims = (actual_size.width(), actual_size.height())
                actual_fmt_norm = _normalize_preview_format(actual_fmt_raw)
                expected_fmt_norm = _normalize_preview_format(state.get('extension') or fmt)
                if expected_fmt_norm and actual_fmt_norm != expected_fmt_norm:
                    raise ValueError(
                        f'Preview format mismatch: expected {expected_fmt_norm.upper()}, '
                        f'got {(actual_fmt_norm or "unknown").upper()}'
                    )
                if planned_dims and actual_dims != tuple(planned_dims):
                    raise ValueError(
                        f'Preview dimension mismatch: expected {planned_dims[0]} × {planned_dims[1]}, '
                        f'got {actual_dims[0]} × {actual_dims[1]}'
                    )

                encoded_bytes = output_path.stat().st_size
                planned_img = _preview_srgb_thumbnail(output_path, edge)
                checkpoint()

            after_path = os.stat(source_path, follow_symlinks=False)
            if (
                not stat.S_ISREG(after_path.st_mode)
                or source_token(after_path) != actual_expected
            ):
                raise ValueError('Image changed during preview')

            if original_img.isNull() or planned_img.isNull():
                raise ValueError('Preview unavailable')

            return (
                original_img, planned_img, encoded_bytes,
                actual_dims, actual_fmt_norm.upper(), actual_expected,
            )

        def completed(task, value, error, cancelled):
            if self.worker is task:
                self.worker = None

            if self.closed:
                return

            if generation != self.generation or cancelled:
                if self.requested is not None and not self.closed:
                    self.timer.start()
                return

            if error or value is None:
                self.comparison.show_images(
                    None,
                    None,
                    orig_dims,
                    None if approved is None else planned_dims,
                    message=original_only_reason or error or 'Preview unavailable',
                )
                return

            (
                original_img, planned_img, encoded_bytes,
                verified_dims, verified_fmt, verified_identity,
            ) = value
            if approved is None:
                self.cache[key] = (original_img, verified_identity)
                self.cache.move_to_end(key)
                while len(self.cache) > self.maximum_cached:
                    self.cache.popitem(last=False)
                self._show_cached(
                    (original_img, None, 0), orig_dims, None, fmt,
                    original_only_reason=original_only_reason,
                )
                return

            self.cache[key] = (
                original_img, planned_img, encoded_bytes,
                verified_dims, verified_fmt,
            )
            self.cache.move_to_end(key)
            while len(self.cache) > self.maximum_cached:
                self.cache.popitem(last=False)

            self._show_cached(
                (original_img, planned_img, encoded_bytes),
                orig_dims, verified_dims, verified_fmt,
            )

        thread = ReviewPreviewTask(
            render,
            completed,
            QApplication.instance(),
        )
        self.worker = thread
        thread.start()


def visible_inventory_rows(
    table, *, buffer=0, fallback_rows=0,
    require_visible=False, count=None,
):
    """Return visible rows plus a bounded adjacent buffer."""
    total = table.model().rowCount()
    if count is not None:
        total = min(total, count)

    if total <= 0:
        return ()

    height = table.viewport().height()

    first = table.rowAt(0)

    if first < 0:
        if require_visible:
            return ()

        first = next(
            (
                row for row in range(total)
                if not table.isRowHidden(row)
            ),
            -1,
        )

    if first < 0:
        return ()

    last = table.rowAt(max(0, height - 1))

    if last < first:
        # When the viewport has unused space or its
        # layout has not settled, avoid queuing an
        # unbounded remainder of the inventory.
        row_height = max(
            1,
            table.verticalHeader().defaultSectionSize(),
        )

        capacity = max(
            1,
            height // row_height + 2,
            fallback_rows,
        )

        visible = []

        for row in range(first, total):
            if table.isRowHidden(row):
                continue

            visible.append(row)

            if len(visible) >= capacity:
                break

        last = visible[-1] if visible else first

    result = [
        row for row in range(first, min(total, last + 1))
        if not table.isRowHidden(row)
    ]

    if not result:
        return ()

    if buffer:
        adjacent = []

        for row in range(result[0] - 1, -1, -1):
            if not table.isRowHidden(row):
                adjacent.append(row)

                if len(adjacent) >= buffer:
                    break

        result = list(reversed(adjacent)) + result

        added = 0

        for row in range(last + 1, total):
            if not table.isRowHidden(row):
                result.append(row)
                added += 1

                if added >= buffer:
                    break

    return tuple(result)


from collections import deque


class InventoryThumbnailScheduler:
    """Shared bounded visible-row thumbnail scheduler backed by ReviewPreviewTask.

    Ownership & lifecycle:
    - Every started ReviewPreviewTask remains tracked (either as _active_task
      or in _retiring_tasks) until its Qt finished signal fires.
    - Scheduling is strictly bounded: no new task starts while an active or
      retiring task is still unwinding.
    - Background render_fn receives only immutable GUI-extracted payloads from
      prepare_fn (never QTableWidgetItem objects).
    - Delivers results via O(1) stable key->item associations verified with
      shiboken6 validity checks; survives sorting, filtering, and row moves.
    - shutdown() waits on all active and retiring workers before destruction.
    """

    def __init__(
        self,
        table,
        parent,
        *,
        render_fn,
        apply_fn,
        key_fn=None,
        prepare_fn=None,
        is_eligible_fn=None,
        is_busy_fn=None,
        buffer=2,
        fallback_rows=6,
        interval_ms=20,
        busy_interval_ms=100,
        extra_keys_fn=None,
        extra_apply_fn=None,
        table_enabled_fn=None,
    ):
        from PySide6.QtCore import Qt, QTimer

        self.table = table
        self.parent = parent
        self.render_fn = render_fn
        self.apply_fn = apply_fn
        self.key_fn = key_fn or (lambda item: item.data(Qt.UserRole))
        self.prepare_fn = prepare_fn
        self.is_eligible_fn = is_eligible_fn
        self.is_busy_fn = is_busy_fn
        self.buffer = buffer
        self.fallback_rows = fallback_rows
        self.interval_ms = interval_ms
        self.busy_interval_ms = busy_interval_ms
        self.extra_keys_fn = extra_keys_fn
        self.extra_apply_fn = extra_apply_fn
        self.table_enabled_fn = table_enabled_fn
        self._extra_keys = set()

        self._generation = 0
        self._loaded = set()
        self._items_by_key = {}
        self._pending = deque()
        self._active_task = None
        self._active_key = None
        self._retiring_tasks = set()
        self._paused = False
        self._closed = False

        self._timer = QTimer(parent)
        self._timer.setSingleShot(True)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self._load_next)

        table.verticalScrollBar().valueChanged.connect(self.schedule)
        self._item_widget = hasattr(table, "item")
        table.selectionModel().selectionChanged.connect(self.schedule)
        if hasattr(parent, 'finished'):
            parent.finished.connect(self.shutdown)

    @staticmethod
    def _is_qt_valid(obj):
        if obj is None:
            return False
        try:
            import shiboken6
            return bool(shiboken6.isValid(obj))
        except ImportError:
            return True

    def bind_item(self, key, item):
        """Register an O(1) stable association from source key to column-0 item."""
        if key is not None and item is not None:
            self._items_by_key[key] = item

    def _row_item(self, row):
        if self._item_widget:
            return self.table.item(row, 0)
        from PySide6.QtCore import QPersistentModelIndex
        return QPersistentModelIndex(self.table.model().index(row, 0))

    def reindex(self):
        """Rebuild the O(1) key-to-item index from live column-0 items."""
        self._items_by_key.clear()
        if not self._is_qt_valid(self.table):
            return
        for row in range(self.table.model().rowCount()):
            item = self._row_item(row)
            if not self._is_qt_valid(item):
                continue
            key = self.key_fn(item)
            if key is not None:
                self._items_by_key[key] = item

    def mark_loaded(self, key):
        self._loaded.add(key)

    def is_loaded(self, key):
        return key in self._loaded

    def _retire_active(self):
        task = self._active_task
        self._active_task = None
        self._active_key = None
        if task is None:
            return
        self._retiring_tasks.add(task)
        task.finished.connect(
            lambda t=task: self._on_retiring_finished(t),
            Qt.ConnectionType.QueuedConnection,
        )
        task.discard(wait=False)
        if not task.isRunning():
            self._retiring_tasks.discard(task)

    def _on_retiring_finished(self, task):
        self._retiring_tasks.discard(task)
        if not self._closed and not self._paused:
            self.schedule()

    def reset_inventory(self):
        """Clear item references and invalidate generation before replacing rows."""
        self._generation += 1
        self._timer.stop()
        self._loaded.clear()
        self._extra_keys.clear()
        self._pending.clear()
        self._items_by_key.clear()
        self._retire_active()

    def invalidate(self, keys=None):
        """Invalidate all or specific keys and safely retire matching active work."""
        if keys is None:
            self.reset_inventory()
            return

        targets = set(keys)
        self._loaded.difference_update(targets)
        self._pending = deque(k for k in self._pending if k not in targets)
        if self._active_task is not None and self._active_key in targets:
            self._retire_active()

    def pause(self):
        self._paused = True
        self._timer.stop()

    def suspend(self):
        """Pause scheduling and interrupt outstanding thumbnail work."""
        self.pause()
        self._retire_active()

    def is_idle(self):
        """Return whether all thumbnail workers have stopped."""
        return (
            self._active_task is None
            and not self._retiring_tasks
        )

    def resume(self):
        self._paused = False
        if not self._closed:
            self.schedule()

    def stop(self):
        """Stop scheduling and retire any active task without blocking GUI."""
        self._closed = True
        self._timer.stop()
        self._pending.clear()
        self._items_by_key.clear()
        self._retire_active()

    def shutdown(self, *_):
        """Wait for all active and retiring workers to terminate cleanly."""
        self._closed = True
        self._timer.stop()
        self._pending.clear()
        self._items_by_key.clear()
        if self._active_task is not None:
            task = self._active_task
            self._active_task = None
            self._active_key = None
            task.discard(wait=False)
            self._retiring_tasks.add(task)
        for task in list(self._retiring_tasks):
            task.discard(wait=True)
            self._retiring_tasks.discard(task)

    def _resolve_item(self, key):
        if not self._is_qt_valid(self.table):
            return None
        item = self._items_by_key.get(key)
        if self._is_qt_valid(item):
            try:
                attached = (
                    item.tableWidget() is self.table if self._item_widget
                    else item.isValid() and item.model() is self.table.model()
                )
                if attached and self.key_fn(item) == key:
                    return item
            except RuntimeError:
                pass
        self._items_by_key.pop(key, None)
        return None

    def schedule(self, *_):
        if self._closed or self._paused or not self._is_qt_valid(self.table):
            return
        if self.is_eligible_fn is not None and not self.is_eligible_fn():
            return

        table = self.table
        candidates = []
        seen = set()

        def _consider_row(row):
            if row < 0 or row >= table.model().rowCount() or table.isRowHidden(row):
                return
            item = self._row_item(row)
            if not self._is_qt_valid(item):
                return
            key = self.key_fn(item)
            if key is None or key in seen or key in self._loaded or key == self._active_key:
                return
            seen.add(key)
            self._items_by_key[key] = item
            candidates.append(key)

        # Existing consumers retain their original table behavior.
        if (
            self.table_enabled_fn is None
            or self.table_enabled_fn()
        ):
            _consider_row(table.currentIndex().row())

            for row in visible_inventory_rows(
                table,
                buffer=self.buffer,
                fallback_rows=self.fallback_rows,
            ):
                _consider_row(row)

        # Non-table consumers supply stable source identities.
        # The same bounded worker processes both candidate types.
        extra = (
            tuple(dict.fromkeys(self.extra_keys_fn()))
            if self.extra_keys_fn is not None else ()
        )

        self._extra_keys = set(extra)

        for key in extra:
            if (
                key is None
                or key in seen
                or key in self._loaded
                or key == self._active_key
            ):
                continue

            seen.add(key)
            candidates.append(key)

        # Avoid retaining references to every table row that has ever been
        # encountered or bound on large inventories. Visible rows are rebound
        # automatically by _consider_row() when scrolled back into view.
        self._items_by_key = {
            key: item
            for key, item in self._items_by_key.items()
            if key in seen or key == self._active_key
        }

        self._pending = deque(candidates)
        if self._pending and self._active_task is None and not self._retiring_tasks:
            self._timer.start(self.interval_ms)

    def _load_next(self):
        if self._closed or self._paused or self._active_task is not None:
            return
        if self._retiring_tasks:
            self._timer.start(self.busy_interval_ms)
            return
        if self.is_eligible_fn is not None and not self.is_eligible_fn():
            return

        while self._pending:
            key = self._pending.popleft()
            if key in self._loaded:
                continue
            item = self._resolve_item(key)

            if item is None and key not in self._extra_keys:
                continue

            if (
                item is not None
                and self.is_busy_fn is not None
                and self.is_busy_fn(key, item)
            ):
                self._pending.append(key)
                self._timer.start(self.busy_interval_ms)
                return

            payload = None
            if self.prepare_fn is not None:
                payload = self.prepare_fn(key, item)
                if payload is None:
                    # Source is not yet ready (e.g. header inspection pending);
                    # do not spin in a retry loop or permanently mark failed.
                    continue

            generation = self._generation

            def _render(key=key, payload=payload):
                return self.render_fn(key, payload)

            def _completed(task, value, error, cancelled, key=key, generation=generation):
                if self._active_task is not task:
                    self._retiring_tasks.discard(task)
                    return
                self._active_task = None
                self._active_key = None

                if self._closed or generation != self._generation:
                    return

                if not cancelled:
                    target_item = self._resolve_item(key)
                    if (
                        self.extra_apply_fn is not None
                        and (
                            target_item is not None
                            or key in self._extra_keys
                        )
                    ):
                        settled = self.extra_apply_fn(
                            key, target_item, value, error
                        )

                        if settled is not False:
                            self._loaded.add(key)

                    elif target_item is not None:
                        settled = self.apply_fn(key, target_item, value, error)

                        if settled is not False:
                            self._loaded.add(key)
                    else:
                        self._loaded.add(key)

                if not self._paused:
                    self.schedule()

            task = ReviewPreviewTask(_render, _completed, self.parent)
            self._active_task = task
            self._active_key = key
            task.start()
            return


def grouped_image_review_details(records, *, max_samples_per_group=100):
    """Group review reasons and warnings without altering plans."""
    from collections import defaultdict
    from kim_translation import trn

    groups = defaultdict(list)
    warnings = defaultdict(list)

    for record in records:
        groups[record["status"]].append(record)

        for warning in dict.fromkeys(
            str(value).strip()
            for value in record.get("warnings", ())
            if str(value).strip()
        ):
            warnings[warning].append(record["source"])

    sections = []

    for status in ("Blocked", "Skipped", "Ready", "Partial", "Pending"):
        items = groups.get(status, ())

        if not items:
            continue

        lines = [f"{status.upper()} ({len(items):,})"]
        reasons = defaultdict(list)

        for record in items:
            reason = tuple(dict.fromkeys(
                str(value).strip()
                for value in record.get("reasons", ())
                if str(value).strip()
            ))
            reasons[reason].append(record)

        for reason, members in reasons.items():
            if reason:
                lines.append(
                    "  " + "; ".join(reason)
                    + f" ({len(members):,})"
                )

            shown = (
                members[:max_samples_per_group]
                if max_samples_per_group is not None
                else members
            )
            for record in shown:
                lines.append("    " + record["source"])

                if record.get("target"):
                    lines.append(
                        "      Output: " + record["target"]
                    )
            remaining = len(members) - len(shown)
            if remaining > 0:
                lines.append(
                    trn(
                        "    … and {count:,} more",
                        "    … and {count:,} more",
                        remaining,
                    ).format(count=remaining)
                )

        sections.append("\n".join(lines))

    if warnings:
        lines = ["PRESERVATION WARNINGS"]

        for warning, sources in warnings.items():
            lines.append(
                "  " + warning
                + f" ({len(sources):,})"
            )

            shown = (
                sources[:max_samples_per_group]
                if max_samples_per_group is not None
                else sources
            )
            lines.extend(
                "    " + source
                for source in shown
            )
            remaining = len(sources) - len(shown)
            if remaining > 0:
                lines.append(
                    trn(
                        "    … and {count:,} more",
                        "    … and {count:,} more",
                        remaining,
                    ).format(count=remaining)
                )

        sections.append("\n".join(lines))

    return "\n\n".join(sections)
