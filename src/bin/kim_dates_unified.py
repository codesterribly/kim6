"""Unified image-date interface, using the existing verified publisher."""
from kim_dialog_buttons import style_button, style_button_box

import datetime as dt
import json
import os
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QBrush, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QStyle,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from kim_ui import (
    CaptureAdjustment,
    CaptureDateInput,
    CaptureDateOptions,
)
from kim_preview import qt_classes, approve_reviewed_subset
from kim_plan_validation import verify_plan


TARGETS = (
    ("capture", "Set image capture date"),
    ("file", "Set file modification date"),
    ("adjust", "Adjust image capture date"),
)

SOURCES = {
    "capture": (
        ("manual", "Enter manually"),
        ("own-file", "Each image's file modification date"),
        ("ref-capture", "Reference image's capture date"),
        ("ref-file", "Reference image's file modification date"),
    ),
    "file": (
        ("manual", "Enter manually"),
        ("own-capture", "Each image's capture date"),
        ("ref-capture", "Reference image's capture date"),
        ("ref-file", "Reference image's file modification date"),
    ),
}



def publication_rows(plan):
    """Read-only presentation of the approved planner's exact outputs."""
    from pathlib import Path

    config = plan.get('config') or {}
    reference = config.get('reference_path')

    rows = []

    for entry in plan['entries']:
        source = entry['source']
        target = entry.get('target')
        state = entry.get('status')

        if state == 'error':
            filename = ''
            directory = ''
            action = 'Blocked'

        elif state == 'skip':
            filename = ''
            directory = ''
            action = (
                'Reference'
                if source == reference
                else 'Unchanged'
            )

        elif not target:
            raise ValueError(
                'Approved date plan has no output for '
                + str(source)
            )

        else:
            filename = Path(target).name
            directory = str(Path(target).parent)

            publication = entry.get('publication')

            if publication == 'create':
                action = 'Create copy'
            elif publication == 'overwrite':
                action = (
                    'Replace original'
                    if source == target
                    else 'Replace existing output'
                )
            else:
                raise ValueError(
                    'Unknown publication action for '
                    + str(source)
                )

        rows.append((
            Path(source).name,
            filename,
            directory,
            action,
        ))

    return rows


class ReadDates(QThread):
    inspected = Signal(int, str, str, str)

    def __init__(self, files, parent):
        super().__init__(parent)
        self.files = files

    def run(self):
        from kim_date_tools import source_date
        from kim_recipe_dates import display

        for index, path in enumerate(self.files):
            if self.isInterruptionRequested():
                return

            capture = 'Not set'
            modified = 'Unavailable'
            error = ''

            try:
                info = os.stat(path, follow_symlinks=False)
                seconds, _ = divmod(info.st_mtime_ns, 10**9)

                modified = dt.datetime.fromtimestamp(
                    seconds, dt.timezone.utc
                ).astimezone().strftime(
                    '%Y-%m-%d %H:%M:%S %Z (%z)'
                )

                value, fraction, _, _ = source_date(
                    path,
                    ignore_invalid=True,
                    allow_animation=True,
                )

                if value is not None:
                    capture = display(value, fraction)

            except Exception as exc:
                error = str(exc)

            if not self.isInterruptionRequested():
                self.inspected.emit(
                    index, capture, modified, error
                )


class SetDatesDialog(QDialog):
    def __init__(self, files, policy, seeds, parent=None):
        super().__init__(parent)

        from kim_settings_file import read_output_policy

        self.files = list(files)
        self.output_preferences = read_output_policy()
        default, locked = self.output_preferences
        self.policy = default if locked else policy
        self.seeds = list(seeds)
        self.original_seeds = list(seeds)

        self.target = 'capture'
        self.source = 'manual'
        self.reference = None
        self.external_reference = None
        self.reference_identity = None

        self.plan = None
        self.approved_plan = None
        self.worker = None
        self.reader = None

        self.pending = False
        self.closing = False
        self._changing = False

        self.source_info = {}
        self.cache = {}
        self._zones = {}

        self.setWindowTitle('KIMng - Set dates')
        self.resize(1060, 720)
        self.setMinimumWidth(800)

        main = QVBoxLayout(self)
        main.setSpacing(6)

        target_row = QHBoxLayout()
        target_row.addWidget(QLabel('Change:'))

        self.targets = QButtonGroup(self)
        self.target_buttons = {}

        for index, (key, label) in enumerate(TARGETS):
            button = QRadioButton(label)
            self.targets.addButton(button, index)
            self.target_buttons[key] = button
            target_row.addWidget(button)

        target_row.addStretch(1)
        main.addLayout(target_row)

        self.source_row = QFormLayout()
        self.source_box = QComboBox()
        self.source_box.setSizePolicy(
            QSizePolicy.Maximum, QSizePolicy.Fixed
        )
        self.source_box.setMinimumContentsLength(35)
        self.source_box.setSizeAdjustPolicy(
            QComboBox.AdjustToMinimumContentsLengthWithIcon
        )
        self.source_row.setFieldGrowthPolicy(
            QFormLayout.FieldsStayAtSizeHint
        )
        self.source_row.setFormAlignment(
            Qt.AlignLeft | Qt.AlignTop
        )

        self.source_row.addRow(
            'Use date from', self.source_box
        )
        main.addLayout(self.source_row)

        reference_row = QHBoxLayout()

        self.reference_text = QLabel(
            'No reference image selected'
        )
        self.reference_text.setWordWrap(True)

        reference_row.addWidget(self.reference_text)

        self.use_reference = QPushButton(
            'Use selected as reference'
        )
        self.use_reference.clicked.connect(
            self.choose_reference
        )

        reference_row.addWidget(self.use_reference)

        self.choose_external_reference = QPushButton(
            'Choose reference image…'
        )
        self.choose_external_reference.clicked.connect(
            self.select_external_reference
        )
        reference_row.addWidget(self.choose_external_reference)
        reference_row.addStretch(1)
        main.addLayout(reference_row)

        self.date = CaptureDateInput()
        self.adjustment = CaptureAdjustment()

        # Limit these controls locally. The shared Recipe
        # date widgets retain their established behavior.
        self.date.setSizePolicy(
            QSizePolicy.Maximum, QSizePolicy.Preferred
        )
        self.date.layout().setFieldGrowthPolicy(
            QFormLayout.FieldsStayAtSizeHint
        )
        self.date.time.setSizePolicy(
            QSizePolicy.Fixed, QSizePolicy.Fixed
        )
        self.date.time.setMinimumWidth(
            self.date.time.sizeHint().width()
        )

        self.adjustment.setSizePolicy(
            QSizePolicy.Maximum, QSizePolicy.Preferred
        )
        self.adjustment.sign.setSizePolicy(
            QSizePolicy.Maximum, QSizePolicy.Fixed
        )

        for control, _unit in self.adjustment.parts:
            control.setSizePolicy(
                QSizePolicy.Maximum, QSizePolicy.Fixed
            )
            control.setMinimumWidth(
                control.sizeHint().width()
            )

        self.input_form = QFormLayout()
        self.input_form.setFieldGrowthPolicy(
            QFormLayout.FieldsStayAtSizeHint
        )
        self.input_form.setFormAlignment(
            Qt.AlignLeft | Qt.AlignTop
        )
        self.input_form.addRow(self.date)
        self.input_form.addRow(
            'Adjustment', self.adjustment
        )
        main.addLayout(self.input_form)

        self.advanced = CaptureDateOptions(
            'unknown', embedded=True
        )

        self.zone = self.advanced.zone
        self.offset = self.advanced.offset
        self.fields = self.advanced.fields

        self.advanced.form.setFieldGrowthPolicy(
            QFormLayout.FieldsStayAtSizeHint
        )
        self.advanced.form.setFormAlignment(
            Qt.AlignLeft | Qt.AlignTop
        )

        for control in (
            self.zone, self.offset, self.fields
        ):
            control.setSizePolicy(
                QSizePolicy.Maximum, QSizePolicy.Fixed
            )

        main.addWidget(self.advanced)

        self.heading = QLabel()
        main.addWidget(self.heading)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        main.addWidget(self.summary)

        self.table = QTableWidget(len(self.files), 4)
        self.table.setHorizontalHeaderLabels(
            ['Image', 'Current', 'Proposed', 'Status']
        )

        self.table.setEditTriggers(
            QAbstractItemView.NoEditTriggers
        )
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectRows
        )
        self.table.setSelectionMode(
            QAbstractItemView.SingleSelection
        )

        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)

        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)

        # All columns are user-resizable. Preserve their widths
        # when the dialog changes date sources or refreshes its plan.
        for column in range(4):
            header.setSectionResizeMode(
                column, QHeaderView.Interactive
            )

        self.table.setColumnWidth(0, 330)
        self.table.setColumnWidth(1, 220)
        self.table.setColumnWidth(2, 250)
        self.table.setColumnWidth(3, 110)

        # Allocate spare width to readable image filenames
        # rather than leaving an unused table column.
        header.setSectionResizeMode(
            0, QHeaderView.Stretch
        )
        header.setMinimumSectionSize(80)

        self.table.setHorizontalScrollMode(
            QAbstractItemView.ScrollPerPixel
        )

        for index, path in enumerate(self.files):
            initial = (
                Path(path).name,
                '',
                '',
                'Needs input',
            )

            for column, value in enumerate(initial):
                self.table.setItem(
                    index,
                    column,
                    QTableWidgetItem(value),
                )

        self.table.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Expanding
        )
        self.table.setMinimumHeight(180)
        main.addWidget(self.table, 1)

        self.message = QLabel(
            'Select an image to inspect its details.'
        )
        self.message.setWordWrap(True)
        main.addWidget(self.message)

        policy_note = (
            'Create copies, originals unchanged'
            if policy == 'create'
            else
            'Replace originals only under the approved overwrite policy'
        )

        self.policy_note = QLabel(policy_note)
        self.policy_note.hide()

        self.policy_radio_widget = QWidget(self)
        policy_row = QHBoxLayout(self.policy_radio_widget)
        policy_row.setContentsMargins(0, 0, 0, 0)

        self.policy_group = QButtonGroup(self)
        self.policy_create = QRadioButton(
            'Create new files (originals untouched)'
        )
        self.policy_overwrite = QRadioButton(
            'Overwrite originals (confirmation required)'
        )
        self.policy_group.addButton(self.policy_create)
        self.policy_group.addButton(self.policy_overwrite)
        from kim_review_ui import configure_output_policy_radios
        configure_output_policy_radios(
            self.policy_create,
            self.policy_overwrite,
            preferred=self.policy,
            preferences=self.output_preferences,
        )

        policy_row.addWidget(self.policy_create)
        policy_row.addWidget(self.policy_overwrite)
        policy_row.addStretch(1)
        save_policy_row = QHBoxLayout()
        save_policy_row.addWidget(QLabel('Save images:'))
        save_policy_row.addWidget(
            self.policy_radio_widget, 1
        )
        main.addLayout(save_policy_row)

        from kim_review_ui import DestinationControls, DestinationReviewLifecycle
        from kim_destination import preferred_destination_from_settings

        initial_directory = preferred_destination_from_settings(validate=False)

        self.destination_controls = DestinationControls(
            initial_directory, str(Path(self.files[0]).parent) if self.files else str(Path.home()),
            'Choose output directory', validator=self.validate_directory, parent=self,
        )
        self.destination_controls.setVisible(self.policy == 'create')
        self.destination_lifecycle = DestinationReviewLifecycle(
            self.destination_controls, self, invalidate=self.invalidate,
            replan=lambda _: self.invalidate(), unchanged=self.invalidate,
        )

        buttons = QHBoxLayout()
        buttons.addStretch()

        self.apply = QPushButton('Review changes…')
        style_button(
            self.apply, 'review', workflow_colors=True
        )
        self.apply.setEnabled(False)
        self.apply.clicked.connect(self.review_changes)

        buttons.addWidget(self.apply)

        cancel = QPushButton('Cancel')
        style_button(
            cancel, 'cancel', workflow_colors=True
        )
        cancel.clicked.connect(self.reject)

        buttons.addWidget(cancel)
        main.addWidget(self.destination_controls)
        main.addLayout(buttons)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(280)
        self.timer.timeout.connect(
            self.plan_changes
        )

        self.targets.idClicked.connect(
            self.choose_target
        )
        self.source_box.currentIndexChanged.connect(
            self.choose_source
        )

        self.date.changed.connect(self.invalidate)
        self.adjustment.changed.connect(self.invalidate)
        self.zone.currentIndexChanged.connect(self.invalidate)
        self.offset.textChanged.connect(self.invalidate)
        self.fields.currentIndexChanged.connect(self.invalidate)

        self.table.itemSelectionChanged.connect(
            self.show_selected
        )

        self.policy_create.toggled.connect(
            lambda checked: checked and self.change_output_policy()
        )
        self.policy_overwrite.toggled.connect(
            lambda checked: checked and self.change_output_policy()
        )
        self.target_buttons['capture'].setChecked(True)
        self.choose_target(0)

        if self.files:
            self.table.selectRow(0)

        self.reader = ReadDates(self.files, self)
        self.reader.inspected.connect(self.inspected)
        self.reader.finished.connect(self.read_done)
        self.reader.start()


    def change_output_policy(self, *_):
        selected = (
            'create' if self.policy_create.isChecked()
            else 'overwrite'
        )
        if selected == self.policy:
            return

        self.policy = selected
        self.seeds = []
        self.cache.clear()
        self.policy_note.setText(
            'Create copies, originals unchanged'
            if selected == 'create'
            else 'Original files will be replaced only after final confirmation'
        )
        self.destination_controls.setVisible(selected == 'create')
        if selected == 'create' and self.destination_lifecycle.dirty:
            self.destination_lifecycle.submit()
        self.invalidate()

    @staticmethod
    def validate_directory(text):
        if not text:
            return ''
        from kim_destination import validate_shared_directory
        if Path(text).is_symlink():
            raise ValueError('Choose a writable directory that is not a symbolic link.')
        return validate_shared_directory(text)

    def destination_seeds(self):
        if self.policy != 'create':
            return list(self.files)
        if self.destination_lifecycle.dirty:
            raise ValueError('Review the output directory.')
        directory = self.validate_directory(self.destination_controls.entry.text())
        if not directory:
            return list(self.original_seeds)
        directory = Path(directory)

        if len(self.original_seeds) != len(self.files):
            raise ValueError(
                'Date output candidates do not match '
                'the selected images.'
            )

        return [
            str(directory / Path(seed).name)
            for seed in self.original_seeds
        ]

    def choose_target(self, index):
        self._zones[
            (self.target, self.source)
        ] = self.advanced.zone_value()

        self.target = TARGETS[index][0]
        self._changing = True

        try:
            old = self.source_box.currentData()
            self.source_box.clear()

            for code, label in SOURCES.get(
                self.target, ()
            ):
                self.source_box.addItem(label, code)

            index = self.source_box.findData(old)

            if index < 0:
                index = 0

            if index >= 0:
                self.source_box.setCurrentIndex(index)

            self.source = (
                self.source_box.currentData()
                if self.target != 'adjust'
                else None
            )

            self.source_row.setRowVisible(
                self.source_box,
                self.target != 'adjust',
            )

        finally:
            self._changing = False

        self.configure_source()

    def choose_source(self, *_):
        if self._changing:
            return

        self._zones[
            (self.target, self.source)
        ] = self.advanced.zone_value()

        self.source = self.source_box.currentData()
        self.configure_source()

    def configure_source(self):
        reference_mode = bool(
            self.source
            and self.source.startswith('ref-')
        )

        self.reference_text.setVisible(
            reference_mode
        )
        self.use_reference.setVisible(
            reference_mode
        )
        self.choose_external_reference.setVisible(
            reference_mode
        )

        reference_path = (
            self.external_reference
            if self.external_reference is not None
            else self.files[self.reference]
            if self.reference is not None
            else None
        )
        self.reference_text.setText(
            'Reference: ' + Path(reference_path).name
            if reference_path
            else 'No reference image selected'
        )
        if reference_path:
            self.reference_text.setToolTip(str(reference_path))

        manual = (
            self.target != 'adjust'
            and self.source == 'manual'
        )

        self.input_form.setRowVisible(
            self.date, manual
        )
        self.input_form.setRowVisible(
            self.adjustment,
            self.target == 'adjust',
        )

        date_field = self.date.layout().itemAt(
            0, QFormLayout.LabelRole
        )

        if date_field and date_field.widget():
            date_field.widget().setText(
                'File modification date'
                if self.target == 'file'
                else 'Image capture date'
            )

        requires_timezone = (
            self.target == 'file'
            and self.source != 'ref-file'
        ) or (
            self.target == 'capture'
            and self.source in (
                'own-file', 'ref-file'
            )
        )

        zone = self._zones.get(
            (self.target, self.source)
        )

        if zone is None:
            zone = (
                'unknown'
                if manual
                else 'UTC'
                if self.source in (
                    'own-file', 'ref-file'
                )
                else 'embedded'
            )

        embedded_index = self.zone.findData(
            'embedded'
        )

        if embedded_index >= 0:
            allowed = (
                self.source in (
                    'own-capture',
                    'ref-capture',
                )
                or self.target == 'adjust'
            )

            self.zone.model().item(
                embedded_index
            ).setEnabled(allowed)

            if zone == 'embedded' and not allowed:
                zone = (
                    'unknown'
                    if manual
                    else 'UTC'
                )

        self._changing = True

        try:
            self.advanced.set_zone(zone)

            # CaptureDateOptions registers a wrapper widget,
            # not self.fields, as the Date fields form row.
            # Row 2 is Date fields in CaptureDateOptions.
            self.advanced.form.setRowVisible(
                2,
                self.target != 'file',
            )

            self.advanced.toggle.setChecked(
                requires_timezone
            )

        finally:
            self._changing = False

        heading = (
            'File modification dates'
            if self.target == 'file'
            else 'Image capture dates'
        )

        self.heading.setText(
            f'{heading} for '
            f'{len(self.files)} selected images'
        )

        self.invalidate()

    def choose_reference(self):
        selected = (
            self.table.selectionModel().selectedRows()
        )

        if not selected:
            return

        from kim_preview import identity

        index = selected[0].row()

        try:
            snapshot = identity(
                self.files[index]
            )
        except Exception as exc:
            self.reference = None
            self.reference_identity = None
            self.summary.setText(
                'Cannot use reference: ' + str(exc)
            )
            return

        self.reference = index
        self.external_reference = None
        self.reference_identity = snapshot

        self.reference_text.setText(
            'Reference: '
            + Path(self.files[index]).name
        )

        self.invalidate()

    def select_external_reference(self):
        if not self.files:
            return

        path, _filter = QFileDialog.getOpenFileName(
            self,
            'Choose reference image',
            str(Path(self.files[0]).parent),
            'Images (*.jpg *.jpeg *.png *.webp *.tif *.tiff '
            '*.heic *.heif *.avif *.dng *.nef *.cr2 *.arw);;'
            'All files (*)',
        )
        if not path:
            return

        from kim_preview import identity

        try:
            candidate = Path(path)

            if (
                not candidate.is_absolute()
                or candidate.is_symlink()
                or not candidate.is_file()
            ):
                raise ValueError(
                    'Choose a regular, local image file.'
                )

            candidate = str(candidate.resolve(strict=True))

            if any(
                os.path.samefile(candidate, source)
                for source in self.files
            ):
                raise ValueError(
                    'The external reference must be different '
                    'from the images being changed. '
                    'Use selected as reference for selected images.'
                )

            snapshot = identity(candidate)

        except (OSError, ValueError) as exc:
            self.summary.setText(
                'Invalid reference image: ' + str(exc)
            )
            return

        self.reference = None
        self.external_reference = candidate
        self.reference_identity = snapshot
        self.reference_text.setText(
            'Reference: ' + Path(candidate).name
        )
        self.reference_text.setToolTip(candidate)
        self.invalidate()

    def config(self):
        source = self.source

        if self.target == 'adjust':
            kind = 'shift'
        elif source == 'manual':
            kind = (
                'set'
                if self.target == 'capture'
                else 'set-file'
            )
        elif source == 'own-file':
            kind = 'file-to-exif'
        elif source == 'own-capture':
            kind = 'exif-to-file'
        else:
            kind = (
                'reference-to-exif'
                if self.target == 'capture'
                else 'reference-to-file'
            )

        result = {
            'kind': kind,
            'datetime': self.date.value(),
            'timezone': self.advanced.zone_value(),
            'seconds': self.adjustment.value(),
            'fields': self.fields.currentData(),
        }

        if (
            source
            and source.startswith('ref-')
            and (
                self.external_reference is not None
                or self.reference is not None
            )
        ):
            result.update({
                'reference_path': (
                    self.external_reference
                    if self.external_reference is not None
                    else self.files[self.reference]
                ),
                'reference_type': (
                    'capture'
                    if source == 'ref-capture'
                    else 'file'
                ),
                'reference_identity': (
                    self.reference_identity
                ),
            })

        return result

    def inspected(self, index, capture, modified, error):
        self.source_info[index] = (
            capture, modified, error
        )

        if self.plan is None:
            self.render_rows()

    def read_done(self):
        worker, self.reader = self.reader, None
        worker.deleteLater()

        if self.closing:
            self.finish_close()
        else:
            self.plan_changes()

    def invalidate(self, *_):
        if self._changing or self.closing:
            return

        self.plan = None
        self.approved_plan = None
        self.apply.setEnabled(False)

        if self.worker:
            self.pending = True
            self.worker.requestInterruption()

        self.timer.start()
        self.render_rows()

    def plan_changes(self):
        self.timer.stop()

        if self.closing or (self.policy == 'create' and self.destination_lifecycle.dirty):
            return

        if self.worker:
            self.pending = True
            self.worker.requestInterruption()
            return

        if self.reader:
            self.summary.setText(
                'Inspecting selected image dates…'
            )
            return

        self.pending = False

        if (
            self.target != 'adjust'
            and self.source == 'manual'
            and not self.date.value()
        ):
            self.summary.setText(
                'Choose a date and time to continue.'
            )
            self.render_rows()
            return

        if (
            self.source
            and self.source.startswith('ref-')
            and self.reference is None
            and self.external_reference is None
        ):
            self.summary.setText(
                'Use a selected image as reference, '
                'or choose a separate reference image.'
            )
            self.render_rows()
            return

        try:
            config = self.config()

            if self.source == 'manual':
                from kim_recipe_dates import specific

                specific(
                    config['datetime'],
                    config['timezone'],
                )

            if (
                self.target == 'file'
                and self.source != 'ref-file'
                and config['timezone'] in (
                    'unknown', ''
                )
            ):
                raise ValueError(
                    'Choose UTC or an explicit timezone '
                    'offset to set a file date.'
                )

        except Exception as exc:
            self.summary.setText(str(exc))
            self.render_rows()
            return

        try:
            candidates = self.destination_seeds()
        except ValueError as exc:
            self.summary.setText(str(exc))
            self.render_rows()
            return

        if candidates != self.seeds:
            self.seeds = candidates
            self.cache.clear()

        key = json.dumps(
            {
                'config': config,
                'seeds': self.seeds,
            },
            sort_keys=True,
        )

        cached = self.cache.get(key)

        if cached:
            try:
                verify_plan(cached)
            except Exception:
                self.cache.pop(key, None)
            else:
                self.plan = cached
                self.present()
                return

        self.summary.setText(
            'Inspecting image dates…'
        )

        self.render_rows(inspecting=True)

        self.worker = qt_classes()[1](
            'date',
            self.policy,
            self.files,
            config,
            self.seeds,
            self,
        )

        self.worker.progress.connect(
            lambda index, total, path:
            self.summary.setText(
                f'Inspecting {index + 1} of {total}: '
                f'{Path(path).name}'
            ) if not self.pending else None
        )

        self.worker.finished.connect(
            self.plan_done
        )
        self.worker.start()

    def plan_done(self):
        worker, self.worker = self.worker, None

        try:
            if self.closing:
                return

            if self.pending:
                self.pending = False
                QTimer.singleShot(
                    0, self.plan_changes
                )
                return

            if worker.error:
                self.summary.setText(
                    'Unable to prepare preview: '
                    + str(worker.error)
                )

                self.render_rows(
                    problem=str(worker.error)
                )
                return

            self.plan = worker.plan

            if not any(
                entry['status'] == 'error'
                for entry in self.plan['entries']
            ):
                self.cache[
                    json.dumps(
                        {
                            'config': self.config(),
                            'seeds': self.seeds,
                        },
                        sort_keys=True,
                    )
                ] = self.plan

            self.present()

        finally:
            worker.deleteLater()

            if self.closing:
                self.finish_close()

    def present(self):
        entries = self.plan['entries']

        ready = sum(
            entry['status'] == 'change'
            for entry in entries
        )
        skipped = sum(
            entry['status'] == 'skip'
            for entry in entries
        )
        blocked = sum(
            entry['status'] == 'error'
            for entry in entries
        )
        warnings = sum(
            bool(entry.get('warnings'))
            for entry in entries
        )

        self.summary.setText(
            f'{ready} ready  ·  '
            f'{skipped} unchanged/reference  ·  '
            f'{warnings} warnings  ·  '
            f'{blocked} blocked'
        )

        self.render_rows()

        self.apply.setEnabled(
            self.plan is not None
            and self.worker is None
            and self.reader is None
        )

    def render_rows(self, inspecting=False, problem=''):
        entries = (
            self.plan['entries']
            if self.plan
            else [None] * len(self.files)
        )

        file_target = self.target == 'file'

        reference_mode = bool(
            self.source
            and self.source.startswith('ref-')
        )

        for index, path in enumerate(self.files):
            capture, modified, source_error = (
                self.source_info.get(
                    index,
                    ('Inspecting…', 'Inspecting…', ''),
                )
            )

            current = (
                modified if file_target else capture
            )

            entry = entries[index]

            if entry:
                result = entry.get(
                    'date_result'
                ) or {}

                proposed = str(
                    result.get('preview')
                    or 'Unavailable'
                )

                if file_target and 'epoch_ns' in result:
                    try:
                        seconds, nanos = divmod(
                            int(result['epoch_ns']),
                            10**9,
                        )

                        proposed = dt.datetime.fromtimestamp(
                            seconds,
                            dt.timezone.utc,
                        ).astimezone().strftime(
                            '%Y-%m-%d %H:%M:%S'
                        )

                        if nanos:
                            proposed += (
                                '.'
                                + f'{nanos:09d}'.rstrip('0')
                            )

                        proposed += dt.datetime.fromtimestamp(
                            seconds,
                            dt.timezone.utc,
                        ).astimezone().strftime(' %Z (%z)')

                    except (
                        ValueError,
                        OverflowError,
                        OSError,
                    ):
                        proposed = 'Out of range'

                status = {
                    'change': 'Ready',
                    'skip': 'Unchanged',
                    'error': 'Blocked',
                }.get(
                    entry.get('status'),
                    'Blocked',
                )

            else:
                proposed = (
                    'Enter date'
                    if (
                        self.source == 'manual'
                        and not self.date.value()
                    )
                    else 'Select reference'
                    if (
                        reference_mode
                        and self.reference is None
                    )
                    else 'Inspecting…'
                    if (
                        inspecting
                        or self.reader
                        or self.worker
                    )
                    else 'Needs input'
                )

                status = (
                    'Blocked'
                    if source_error or problem
                    else 'Inspecting'
                    if (
                        inspecting
                        or self.reader
                        or self.worker
                    )
                    else 'Needs input'
                )

            if (
                reference_mode
                and self.reference == index
            ):
                proposed = current
                status = 'Reference'

            values = (
                Path(path).name,
                current,
                proposed,
                status,
            )

            for column, value in enumerate(values):
                item = self.table.item(
                    index, column
                )

                item.setText(str(value))
                item.setToolTip(
                    str(path)
                    if column == 0
                    else str(value)
                )

                is_reference = (
                    reference_mode
                    and self.reference == index
                )

                item.setIcon(
                    QIcon.fromTheme('emblem-favorite')
                    if column == 0 and is_reference
                    else QIcon()
                )

                item.setBackground(
                    QBrush(
                        self.palette().alternateBase().color()
                    )
                    if is_reference
                    else QBrush()
                )

        self.show_selected()

    def show_selected(self):
        selected = self.table.selectionModel().selectedRows()

        if not selected:
            self.message.setText(
                'Select an image to inspect its warnings or errors.'
            )
            return

        index = selected[0].row()
        entry = self.plan['entries'][index] if self.plan else None
        source_error = self.source_info.get(index, ('', '', ''))[2]

        if entry:
            messages = [
                str(message)
                for message in (
                    entry.get('error'),
                    entry.get('skip_reason'),
                    *(entry.get('warnings') or []),
                )
                if message
            ]
            self.message.setText(
                '\n'.join(messages) or 'No issues for the selected image.'
            )
        else:
            self.message.setText(
                source_error or 'Preview not yet available for this image.'
            )


    def review_changes(self):
        try:
            self.open_date_review()
        except Exception as exc:
            QMessageBox.warning(
                self,
                'KIMng - Set dates - Review Changes',
                'Unable to open the review.\n\n' + str(exc),
            )

    def open_date_review(self):
        """Review exact destinations before accepting the date plan."""
        if (
            not self.apply.isEnabled()
            or not self.plan
            or self.worker
            or self.reader
        ):
            return

        try:
            if self.destination_seeds() != self.seeds:
                raise ValueError(
                    'Output directory changed. '
                    'Review a fresh plan.'
                )

            rows = publication_rows(self.plan)
            eligible = sum(
                entry['status'] == 'change'
                for entry in self.plan['entries']
            )
            if eligible:
                approve_reviewed_subset(self.plan, 'date', self.policy, self.config(), self.files,
                                        [entry['source'] for entry in self.plan['entries'] if entry['status'] == 'error'], seeds=self.seeds)
        except Exception as exc:
            self.apply.setEnabled(False)
            self.summary.setText('Review required: ' + str(exc))
            QMessageBox.warning(
                self,
                'KIMng - Set dates - Review Changes',
                'The current plan could not be approved.\n\n' + str(exc),
            )
            return

        from kim_review_ui import review_title
        from kim_translation import tr, trn

        review = QDialog(self)
        review.setWindowTitle(review_title(tr('Set dates')))
        review.resize(
            1280,
            min(560, 290 + 35 * max(1, len(rows)))
        )
        review.setMinimumWidth(760)

        layout = QVBoxLayout(review)
        layout.setSpacing(8)

        title = QLabel(
            '<b>Review date changes and output files</b>'
        )
        layout.addWidget(title)

        action_label = {
            'capture': 'Set image capture dates',
            'file': 'Set file modification dates',
            'adjust': 'Adjust image capture dates',
        }[self.target]

        reference = (
            Path(
                self.external_reference
                if self.external_reference is not None
                else self.files[self.reference]
            ).name
            if (
                self.source
                and self.source.startswith('ref-')
                and (
                    self.external_reference is not None
                    or self.reference is not None
                )
            )
            else None
        )

        description = action_label

        if reference:
            description += (
                ' using reference: ' + reference
            )

        layout.addWidget(QLabel(description))

        created = sum(
            item[3] == 'Create copy'
            for item in rows
        )
        replaced = sum(
            item[3].startswith('Replace')
            for item in rows
        )
        unchanged = sum(
            item[3] in ('Reference', 'Unchanged')
            for item in rows
        )
        blocked = sum(
            item[3] == 'Blocked'
            for item in rows
        )

        summary = QLabel(
            f'{created} new copies  |  '
            f'{replaced} replacements  |  '
            f'{unchanged} unchanged/reference  |  '
            f'{blocked} blocked'
        )
        layout.addWidget(summary)

        date_heading = (
            'Modification date'
            if self.target == 'file'
            else 'Capture date'
        )

        def reviewed_date_rows():
            publication = publication_rows(self.plan)
            result = []

            for index, values in enumerate(publication):
                current = self.table.item(index, 1)
                proposed = self.table.item(index, 2)

                result.append((
                    values[0],
                    current.text() if current is not None else '',
                    proposed.text() if proposed is not None else '',
                    values[1],
                    values[2],
                    values[3],
                ))

            return result

        displayed_rows = reviewed_date_rows()

        table = QTableWidget(len(displayed_rows), 6, review)
        table.setHorizontalHeaderLabels([
            'Original image',
            'Current ' + date_heading.lower(),
            'Proposed ' + date_heading.lower(),
            'Output filename',
            'Destination directory',
            'Publication',
        ])

        from kim_review_ui import (
            configure_image_review_table,
            save_review_columns,
        )

        configure_image_review_table(
            table,
            'UnifiedDateReviewColumnsV1',
            [220, 200, 200, 240, 260, 125],
            compact_columns=(5,),
        )
        review.finished.connect(
            lambda _: save_review_columns(
                table, 'UnifiedDateReviewColumnsV1'
            )
        )

        for index, values in enumerate(displayed_rows):
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                table.setItem(index, column, item)

        layout.addWidget(table, 1)

        policy = (
            tr('Create copies: original images will not be modified.')
            if self.policy == 'create'
            else
            tr('Replacement mode: review every Replace action above.')
        )

        policy_note = QLabel(policy)
        policy_note.setWordWrap(True)
        layout.addWidget(policy_note)

        layout.addWidget(QLabel(tr(
            'Filenames and destinations come from the current '
            'KIMng preview plan, including collision handling.'
        )))

        excluded = [
            entry for entry in self.plan['entries']
            if entry['status'] == 'error'
        ]

        if excluded:
            from PySide6.QtWidgets import QPlainTextEdit
            from kim_review_ui import grouped_image_review_details

            issues_box = QPlainTextEdit()
            issues_box.setReadOnly(True)
            issues_box.setMaximumHeight(110)
            issues_box.setAccessibleName(tr('Blocked images and reasons'))
            issues_box.setPlainText(
                grouped_image_review_details(
                    {
                        'source': entry['source'],
                        'target': entry.get('target', ''),
                        'status': 'error',
                        'reasons': (entry.get('error', tr('Inspection failed')),),
                    }
                    for entry in excluded
                )
            )
            layout.addWidget(issues_box)

        exclusion_confirm = QCheckBox(
            trn(
                'Exclude {count} blocked image from this operation',
                'Exclude {count} blocked images from this operation',
                len(excluded),
            ).format(count=len(excluded))
        )
        exclusion_confirm.setVisible(bool(excluded))
        layout.addWidget(exclusion_confirm)

        error_label = QLabel()
        error_label.setWordWrap(True)
        layout.addWidget(error_label)

        def reviewed_date_selection():
            if self.destination_seeds() != self.seeds:
                raise ValueError('Output directory changed. Review a fresh plan.')
            selected = [entry['source'] for entry in excluded] if exclusion_confirm.isChecked() else ()
            return approve_reviewed_subset(self.plan, 'date', self.policy, self.config(),
                                           self.files, selected, seeds=self.seeds)

        def confirm_changes():
            try:
                approved = reviewed_date_selection()

                # Reject a plan whose publication details changed
                # while the final review was open.
                if (
                    publication_rows(self.plan) != rows
                    or reviewed_date_rows() != displayed_rows
                ):
                    raise ValueError(
                        'Reviewed dates or output destinations changed. '
                        'Review a fresh plan.'
                    )

            except Exception as exc:
                confirm.setEnabled(False)
                error_label.setText(str(exc))
                return

            if self.policy == 'overwrite':
                decision = QMessageBox.warning(
                    review,
                    'Confirm overwriting originals',
                    'Apply the reviewed date changes to the '
                    'selected original files?',
                    QMessageBox.Yes | QMessageBox.Cancel,
                    QMessageBox.Cancel,
                )
                if decision != QMessageBox.Yes:
                    return

            self.approved_plan = approved
            review.accept()

        from kim_review_ui import review_buttons

        button_row = QHBoxLayout()
        confirm, action_buttons, _back = review_buttons(
            button_row, confirm_changes, review.reject, back=review.reject,
        )

        def update_confirmation(*_):
            try:
                reviewed_date_selection()
            except (OSError, ValueError) as exc:
                confirm.setEnabled(False)
                confirm.setToolTip(str(exc))
            else:
                confirm.setEnabled(True)
                confirm.setToolTip('')

        exclusion_confirm.toggled.connect(update_confirmation)
        update_confirmation()

        if self.policy == 'create':
            from kim_review_ui import DestinationControls, DestinationReviewLifecycle

            review_destination = DestinationControls(
                self.destination_lifecycle.directory,
                str(Path(self.files[0]).parent) if self.files else '',
                'Choose output directory',
                editable=False,
                parent=review,
                preserve_alias=True,
                validator=self.validate_directory,
                allow_beside=True,
            )

            def _apply_review_destination(directory):
                if directory == self.destination_lifecycle.directory:
                    try:
                        approved = reviewed_date_selection()
                        verify_plan(approved)
                    except Exception as exc:
                        confirm.setEnabled(False)
                        error_label.setText(str(exc))
                        return False
                    error_label.clear()
                    confirm.setEnabled(True)
                    confirm.setToolTip('')
                    return True
                # set_current() blocks signals, so notify the parent
                # lifecycle directly to invalidate the old plan and
                # schedule re-planning for the new destination.
                self.destination_controls.set_current(directory)
                self.destination_lifecycle.submitted(directory)
                review.reject()
                return None

            review._destination_lifecycle = DestinationReviewLifecycle(
                review_destination,
                review,
                invalidate=lambda: confirm.setEnabled(False),
                replan=_apply_review_destination,
                unchanged=lambda: _apply_review_destination(
                    self.destination_lifecycle.directory
                ),
            )
            layout.addWidget(review_destination)

        layout.addLayout(button_row)

        if review.exec() == QDialog.Accepted:
            # Verify the approved plan again before passing it to execution.
            self.accept()


    def accept(self):
        if (
            not self.apply.isEnabled()
            or not self.plan
            or self.worker
        ):
            return

        try:
            if self.approved_plan is None:
                raise ValueError(
                    'Complete the final output review.'
                )
            verify_plan(self.approved_plan)
        except Exception as exc:
            self.apply.setEnabled(False)
            self.summary.setText(
                str(exc)
                + '. Review the images again.'
            )
            return

        super().accept()

    def finish_close(self):
        if (
            self.closing
            and self.worker is None
            and self.reader is None
        ):
            super().reject()

    def reject(self):
        if self.worker or self.reader:
            self.closing = True
            self.timer.stop()
            self.apply.setEnabled(False)

            if self.worker:
                self.worker.requestInterruption()

            if self.reader:
                self.reader.requestInterruption()
        else:
            super().reject()

    def closeEvent(self, event):
        if self.worker or self.reader:
            self.reject()
            event.ignore()
        else:
            event.accept()
