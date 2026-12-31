#!/usr/bin/env python3
"""Own the review and execution of standalone date workflows."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()

import argparse
import re
import shutil
import sys
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QApplication, QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLabel, QComboBox, QLineEdit, QPushButton, QStyle,
    QCheckBox, QInputDialog, QMessageBox, QTableWidgetItem)
from kim_ui import CaptureDateInput, CaptureAdjustment, CaptureDateOptions

TITLES = {'set':'Set Image Capture Date', 'shift':'Adjust Image Capture Date',
          'exif-to-file':'Set File Date from Image Capture Date', 'file-to-exif':'Set Image Capture Date'}


class PhotoDateDialog(QDialog):
    def __init__(self, kind, files, policy, seeds, parent=None, *, preset=None):
        super().__init__(parent); self.kind, self.files = kind,list(files); self.worker=None; self.pending=False; self.closing=False
        self.policy,self.seeds,self.plan=policy,seeds,None
        self.preset = preset
        self.approved_plan = None
        self.form=None
        self.setWindowTitle('KIMng - ' + TITLES[kind]); self.resize(1050,620)
        layout=QVBoxLayout(self); form=QFormLayout(); self.form=form; layout.addLayout(form)
        # Both capture-date sources use the same preview and publisher.
        self.source_choice = None

        if kind == 'set':
            self.source_choice = QComboBox()
            self.source_choice.addItem(
                'Enter date and time', 'set'
            )
            self.source_choice.addItem(
                'Use each image file modification date', 'file-to-exif'
            )
            form.addRow('Image Capture Date source', self.source_choice)

        self.capture=CaptureDateInput(); form.addRow(self.capture)
        form.setRowVisible(self.capture,kind=='set')
        self.adjust=CaptureAdjustment(); form.addRow('Adjustment',self.adjust); form.setRowVisible(self.adjust,kind=='shift')
        self.advanced=CaptureDateOptions('embedded' if kind in ('shift','exif-to-file') else 'unknown',embedded=kind!='set')
        self.zone,self.offset,self.fields=self.advanced.zone,self.advanced.offset,self.advanced.fields
        form.addRow(self.advanced); self.fields.setEnabled(kind!='exif-to-file')
        # A filesystem instant requires an informed timezone choice, unlike
        # assigning an unknown-zone camera clock. Show that required choice.
        if kind in ('file-to-exif','exif-to-file'): self.advanced.toggle.setChecked(True)
        explanation = ('Changes the File Modification Date only; embedded metadata stays unchanged.' if kind=='exif-to-file' else
                       'Set the image capture date you want in image metadata. Original files are preserved; new copies are created.')
        self.explanation=QLabel(explanation + (f' The same entered date will apply to all {len(files)} selected files.' if kind=='set' and len(files)>1 else f' {len(files)} selected file(s); each source is calculated separately.'))
        self.explanation.setWordWrap(True); layout.addWidget(self.explanation)
        from kim_preview import qt_classes
        self.details=qt_classes()[0](self); layout.addWidget(QLabel('Review Changes')); layout.addWidget(self.details)
        self.review_destination = QLabel()
        self.review_destination.setTextFormat(Qt.PlainText)
        self.review_destination.setWordWrap(True)
        self.review_destination.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.review_destination)
        self.details.table.currentCellChanged.connect(self.show_review_destination)
        self.metadata_toggle = QCheckBox('Show metadata details')
        self.metadata_toggle.setChecked(False)
        self.metadata_toggle.toggled.connect(
            self.render_date_preview
        )
        layout.addWidget(self.metadata_toggle)

        self.fix=QPushButton('Set Image Capture Date…'); self.fix.clicked.connect(self.use_set); layout.addWidget(self.fix); self.fix.setVisible(kind!='set')
        self.exclude = QCheckBox('Apply changes to ready images and exclude blocked images')
        self.exclude.hide()
        self.exclude.toggled.connect(self.update_apply)
        layout.addWidget(self.exclude)
        if preset is not None:
            for control in (self.capture, self.adjust, self.advanced, self.source_choice):
                if control is not None:
                    form.setRowVisible(control, False)
            self.fix.hide()
            self.explanation.setText(
                'Review the preset date changes before updating the selected originals.'
                if policy == 'overwrite' else
                'Review the preset date changes before creating dated copies.'
            )
        button_row = QHBoxLayout()
        button_row.addStretch(1)

        self.apply = QPushButton(
            QIcon.fromTheme('dialog-ok-apply', self.style().standardIcon(QStyle.SP_DialogApplyButton)),
            'Apply Changes'
        )
        self.apply.setEnabled(False)
        self.apply.clicked.connect(self.accept)
        button_row.addWidget(self.apply)

        self.cancel_button = QPushButton(
            QIcon.fromTheme('dialog-cancel', self.style().standardIcon(QStyle.SP_DialogCancelButton)),
            'Cancel'
        )
        self.cancel_button.clicked.connect(self.reject)
        button_row.addWidget(self.cancel_button)

        layout.addLayout(button_row)
        if self.source_choice is not None:
            self.source_choice.currentIndexChanged.connect(
                self.capture_source_changed
            )

        self.capture.changed.connect(self.refresh); self.adjust.changed.connect(self.refresh)
        self.zone.currentIndexChanged.connect(self.refresh); self.offset.textChanged.connect(self.refresh); self.fields.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def capture_source_changed(self, *_):
        # Changing sources invalidates the previous approval.
        self.kind = self.source_choice.currentData()
        manual = self.kind == 'set'

        self.form.setRowVisible(self.capture, manual)
        self.fields.setEnabled(True)

        if manual:
            self.advanced.set_zone('unknown')
            self.advanced.toggle.setChecked(False)
            self.explanation.setText(
                'The entered image capture date applies to every selected image. '
                'File modification dates are preserved.'
            )
        else:
            self.advanced.set_zone('UTC')
            self.advanced.toggle.setChecked(True)
            self.explanation.setText(
                'Each image receives its own file modification date '
                'as its embedded image capture date. '
                'File modification dates are preserved.'
            )

        self.refresh()


    @staticmethod
    def readable_timestamp(value):
        """Human-readable clock without changing metadata precision."""
        import re

        value = str(value or '').strip()

        if not value:
            return 'Not set'

        match = re.match(
            r'^(\\d{4}):(\\d{2}):(\\d{2})[ T]'
            r'(\\d{2}:\\d{2}:\\d{2})(.*)$',
            value
        )

        if match:
            year, month, day, clock, remainder = match.groups()
            return f'{year}-{month}-{day} {clock}{remainder}'

        return value

    def render_date_preview(self, *_):
        """One default row per image; preserve full metadata inspection."""
        if not self.plan:
            return

        if self.metadata_toggle.isChecked():
            self.details.show_plan(self.plan)
            self.details.summary.setText(
                self.details.summary.text()
                .replace('Set Photo Capture Date from File Date',
                         'Set Image Capture Date')
                .replace('Set Photo Capture Date', 'Set Image Capture Date')
                .replace('Adjust Photo Capture Date', 'Adjust Image Capture Date')
            )
            self.show_review_destination()
            return

        # Reuse the technical summary before presenting the date-specific columns.
        self.details.show_plan(self.plan)
        summary = self.details.summary.text()

        summary = (
            summary
            .replace('Set Photo Capture Date from File Date',
                     'Set Image Capture Date')
            .replace('Set Photo Capture Date', 'Set Image Capture Date')
            .replace('Adjust Photo Capture Date', 'Adjust Image Capture Date')
            .replace('Set File Date from Photo Capture Date',
                     'Set File Date from Image Capture Date')
        )

        self.details.summary.setText(summary)

        table = self.details.table

        sorting = table.isSortingEnabled()
        table.setSortingEnabled(False)
        table.setColumnCount(4)
        table.setHorizontalHeaderLabels([
            'Image',
            'Current',
            'Proposed',
            'Status',
        ])

        entries = self.plan.get('entries', [])
        table.setRowCount(len(entries))

        for index, entry in enumerate(entries):
            result = entry.get('date_result') or {}
            current_tags = result.get('current') or {}

            rows = entry.get('rows') or []
            current = (
                current_tags.get('ExifIFD:DateTimeOriginal')
                or current_tags.get('XMP-exif:DateTimeOriginal')
                or current_tags.get('XMP-photoshop:DateCreated')
                or (rows[0][2] if rows else '')
            )

            proposed = result.get('preview') or ''

            status = entry.get('status', 'error')

            if status == 'change':
                status_label = 'Ready'
            elif status == 'skip':
                status_label = 'Unchanged'
            else:
                status_label = 'Blocked'

            warnings = entry.get('warnings') or []

            # The detailed metadata rows are retained in the plan.
            # This table is presentation only.
            values = [
                Path(entry['source']).name,
                self.readable_timestamp(current),
                self.readable_timestamp(proposed),
                status_label,
            ]

            # Show only relevant information on hover. The complete
            # metadata remains available through Show metadata details.
            status_details = '\n'.join(
                str(message) for message in (
                    entry.get('error'), entry.get('skip_reason'), *warnings
                ) if message
            )
            tooltips = (
                str(entry['source']),
                str(values[1]),
                str(values[2]),
                status_details or status_label,
            )

            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setToolTip(tooltips[column])
                if column == 0 and status == 'change':
                    item.setData(Qt.UserRole, entry['target'])
                table.setItem(index, column, item)

        # The compact Status column needs only enough room for
        # Ready, Unchanged or Blocked, not the old review width.
        table.resizeColumnToContents(3)
        table.setSortingEnabled(sorting)
        if entries and table.currentRow() < 0:
            table.setCurrentCell(0, 0)
        self.show_review_destination()

    def show_review_destination(self, *_):
        table = self.details.table
        image = table.item(table.currentRow(), 0) if table.currentRow() >= 0 else None
        target = image.data(Qt.UserRole) if image and not self.metadata_toggle.isChecked() else None
        self.review_destination.setText(f'Output file\n{target}' if target else '')
        self.review_destination.setVisible(bool(target))

    def config(self):
        if self.preset is not None:
            return self.preset
        zone=self.offset.text() if self.zone.currentData()=='custom' else self.zone.currentData()
        return {'kind':self.kind,'datetime':self.capture.value(),'timezone':zone,'seconds':self.adjust.value(),'fields':self.fields.currentData()}

    def use_set(self):
        if self.source_choice is not None:
            self.source_choice.setCurrentIndex(0)
        self.kind='set'; self.setWindowTitle('KIMng - '+TITLES['set']); self.form.setRowVisible(self.capture,True); self.form.setRowVisible(self.adjust,False); self.fix.hide()
        self.advanced.set_zone('unknown'); self.fields.setEnabled(True); self.advanced.toggle.setChecked(False)
        embedded=self.zone.findData('embedded')
        if embedded >= 0: self.zone.model().item(embedded).setEnabled(False)
        self.explanation.setText(f'Changes embedded Image Capture Date metadata in {len(self.files)} selected file(s). The same entered date applies to all. File Modification Dates are preserved.')
        self.refresh()

    def refresh(self,*_):
        self.plan = None
        self.apply.setEnabled(False)
        self.review_destination.hide()
        if self.worker:
            self.pending=True; self.worker.requestInterruption(); return
        self.pending=False

        # An empty capture-date form is incomplete, not an error.
        if self.preset is None and self.kind == 'set' and not self.capture.value():
            self.plan = None
            self.details.summary.setText(
                'Choose an image capture date and time to preview the changes.'
            )
            self.details.cancel_thumbnails()
            self.details.table.setRowCount(0)
            self.apply.setEnabled(False)
            return

        self.details.summary.setText('Checking selected image dates…')
        from kim_preview import qt_classes
        worker=qt_classes()[1]('date',self.policy,self.files,self.config(),self.seeds,self); self.worker=worker
        worker.progress.connect(lambda i,n,p:self.details.summary.setText(f'Inspecting image {i+1} of {n}: {Path(p).name}'))
        worker.finished.connect(self.finished_preview); worker.start()

    def finished_preview(self):
        worker,self.worker=self.worker,None
        if self.closing: worker.deleteLater(); super().reject(); return
        if self.pending: worker.deleteLater(); self.refresh(); return
        if worker.error: self.details.summary.setText(worker.error)
        else:
            self.plan=worker.plan
            self.render_date_preview()
            self.exclude.setChecked(False)
            self.exclude.setVisible(
                self.preset is not None
                and any(entry['status'] == 'error' for entry in self.plan['entries'])
            )
            self.update_apply()
        worker.deleteLater()

    def update_apply(self, *_):
        try:
            self.approval()
        except (ValueError, OSError, KeyError) as exc:
            self.apply.setEnabled(False)
            self.apply.setToolTip(str(exc))
        else:
            self.apply.setEnabled(True)
            self.apply.setToolTip('')

    def approval(self):
        from kim_preview import approve_reviewed_subset

        if not self.plan or self.worker or self.pending or self.closing:
            raise ValueError('Review is incomplete.')
        excluded = [entry['source'] for entry in self.plan['entries']
                    if entry['status'] == 'error' and self.preset is not None and self.exclude.isChecked()]
        return approve_reviewed_subset(self.plan, 'date', self.policy, self.config(), self.files, excluded, seeds=self.seeds)

    def accept(self):
        try:
            approved = self.approval()
        except (ValueError, OSError, KeyError) as exc:
            self.details.summary.setText(str(exc) + ' Review a fresh plan.')
            self.apply.setEnabled(False)
            return
        if approved['policy'] == 'overwrite' and QMessageBox.warning(
            self, 'Confirm updating originals',
            'Apply the reviewed date changes to the selected original files?',
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
        ) != QMessageBox.Yes:
            return
        self.approved_plan = approved
        super().accept()

    def reject(self):
        if self.worker:
            self.closing=True; self.worker.requestInterruption(); self.apply.setEnabled(False); return
        super().reject()

    def closeEvent(self,event):
        if self.worker: self.reject(); event.ignore()
        else: event.accept()


def parse_arguments(argv):
    command, *arguments = argv or ['--help']
    parser = argparse.ArgumentParser(prog=f'kim_all {command}' if command in (
        'capturedate', 'timeshift', 'datesync'
    ) else 'kim_date_dialog.py', description='Review and apply image date changes.')
    parser.add_argument('--interactive', action='store_true')
    parser.add_argument('--fields', choices=('capture', 'all'),
                        default='all' if command == 'timeshift' else 'capture')
    if command == 'capturedate':
        parser.add_argument('--mode', '--direction', default='set',
                            choices=('unified', *TITLES))
        parser.add_argument('--datetime', default='')
        parser.add_argument('--timezone')
        parser.add_argument('--seconds', default=0, type=int)
    elif command == 'timeshift':
        parser.add_argument('--offset', help='Signed HH:MM:SS')
    elif command == 'datesync':
        parser.add_argument('--direction', choices=('exif-to-file', 'file-to-exif'))
    elif command in ('--help', '-h'):
        parser.description = 'Choose capturedate, timeshift or datesync.'
        parser.print_help()
        return None
    else:
        parser.error('Choose capturedate, timeshift or datesync.')

    parser.add_argument('files', nargs='*')
    boundary = arguments.index('--') if '--' in arguments else len(arguments)
    options = arguments[:boundary]
    for key in ('--offset', '--timezone'):
        if key not in options:
            continue
        index = options.index(key)
        if index + 1 < len(options) and re.fullmatch(r'[+-][0-9:]+', options[index + 1]):
            options[index:index + 2] = [key + '=' + options[index + 1]]
    args = parser.parse_intermixed_args(options)
    args.files.extend(arguments[boundary + 1:])
    if not args.files:
        parser.error('Select one or more image files.')
    args.command = command
    return args


def date_request(args):
    fields = args.fields
    if args.command == 'capturedate':
        kind = args.mode
        default_zone = 'embedded' if kind in ('shift', 'exif-to-file') else 'unknown'
        return kind, 'dated', None if args.interactive or kind == 'unified' else dict(
            kind=kind, datetime=args.datetime, timezone=args.timezone or default_zone,
            seconds=args.seconds, fields=fields,
        )
    if args.command == 'timeshift':
        if args.interactive or args.offset is None:
            return 'shift', 'dated', None
        match = re.fullmatch(r'([+-])([0-9]{2,4}):([0-5][0-9]):([0-5][0-9])', args.offset)
        if not match:
            raise ValueError('Enter a signed HH:MM:SS adjustment.')
        sign, hours, minutes, seconds = match.groups()
        interval = int(hours) * 3600 + int(minutes) * 60 + int(seconds)
        return 'shift', 'timeshift', dict(kind='shift', fields=fields, legacy_cli=True,
                                         seconds=interval if sign == '+' else -interval)
    if args.interactive or args.direction is None:
        return args.direction or 'exif-to-file', 'dated', None
    return args.direction, 'datesync', dict(kind=args.direction, fields=fields, legacy_cli=True)


def execute_review(plan: dict, reviewed_entries: list[dict], *, original_update_authorized: bool) -> int:
    from kim_date_execution import execute_dates
    from kim_metadata_workflow import run_metadata_progress

    excluded = [entry for entry in reviewed_entries if entry['status'] == 'error']
    return run_metadata_progress(
        'Set dates', plan, excluded,
        lambda **callbacks: execute_dates(
            plan, original_update_authorized=original_update_authorized, **callbacks
        ),
    )


def main(argv=None):
    from kim_selection import expand_selection_arguments

    raw_argv = expand_selection_arguments(
        sys.argv[1:] if argv is None else argv
    )
    args = parse_arguments(raw_argv)
    if args is None:
        return 0

    import shiboken6

    from kim_preview import absolute, derivative_filename_seed, identity
    from kim_plan_validation import verify_plan
    from kim_recipe_image import literal_settings

    app = QApplication(sys.argv[:1])
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)
    dialog = None
    try:
        from kim_selection import selected_images
        args.files = selected_images(args.files)
        if not args.files:
            return 0
        if shutil.which('exiftool') is None:
            raise ValueError('ExifTool is required to inspect image dates.')
        kind, affix, preset = date_request(args)
        selected = {}
        for path in args.files:
            source = absolute(path)
            selected.setdefault(tuple(identity(source)[:2]), source)
        files = list(selected.values())
        key = 'KIM_AFFIX_' + affix.upper()
        settings = literal_settings({
            'KIM_NAME_AFFIX_POSITION': 'suffix',
            'KIM_AFFIX_TIMESHIFT': 'timeshift', 'KIM_AFFIX_DATESYNC': 'datesync',
        })
        from kim_settings_file import validated_affix, affix_position

        affix = validated_affix(settings.get(key), affix)
        position = affix_position(settings['KIM_NAME_AFFIX_POSITION'])
        seeds = [str(Path(source).with_name(derivative_filename_seed(source, affix, position)))
                 for source in files]

        from kim_settings_file import read_output_policy
        from kim_review_ui import choose_output_policy

        policy = 'create'
        if kind == 'unified':
            policy, _ = read_output_policy()
        elif preset is not None:
            policy = choose_output_policy(
                'KIMng - Set dates',
                'Save date changes',
                create_label='Create dated copies',
                overwrite_label='Update selected originals (confirmation required)',
            )
            if policy is None:
                return 130
        if kind == 'unified':
            from kim_dates_unified import SetDatesDialog

            dialog = SetDatesDialog(files, policy, seeds)
        else:
            dialog = PhotoDateDialog(kind, files, policy, seeds, preset=preset)

        if dialog.exec() != QDialog.Accepted:
            return 130
        plan = dialog.approved_plan
        verify_plan(plan)
        return execute_review(plan, dialog.plan['entries'], original_update_authorized=dialog.policy == 'overwrite')
    except (OSError, ValueError) as exc:
        QMessageBox.critical(None, 'KIMng - Set dates', str(exc))
        return 1
    finally:
        if dialog is not None:
            shiboken6.delete(dialog)
        shiboken6.delete(app)


if __name__ == '__main__':
    raise SystemExit(main())
