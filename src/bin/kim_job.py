"""Shared job state and source-based diagnostic grouping, independent of Qt."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()

from dataclasses import dataclass, field
import os
from pathlib import Path

from kim_process import run_observed, spawn_observed, trace_clock, trace_interval, trace_milestone


@dataclass
class JobStatus:
    action: str
    total: int
    index: int = 0
    source: str = ''
    stage: str = 'Inspecting source'
    results: list = field(default_factory=list)
    cancelling: bool = False

    def start(self, source, index):
        self.source, self.index = str(source), index

    def start_independent(self, source, index):
        self.start(source, index)
        self._active_sources[str(source)] = index

        if len(self._active_sources) > 1:
            self._concurrent = True

    def finish_independent(self, result):
        self.finish(result)
        self._active_sources.pop(
            str(result.get("source", "")), None
        )

        if self._active_sources:
            self.source = next(iter(self._active_sources))
            self.index = self._active_sources[self.source]
        else:
            self.source = ""

    @property
    def concurrent(self):
        return self._concurrent

    @property
    def active_count(self):
        return len(self._active_sources)

    def __post_init__(self):
        self._active_sources = {}
        self._concurrent = False
        self._succeeded = sum(r.get('ok', False) for r in self.results)
        self._cancelled = sum(r.get('cancelled', False) for r in self.results)
        self._skipped = sum(r.get('skipped', False) for r in self.results)

    def finish(self, result):
        self.results.append(result)
        self._succeeded += result.get('ok', False)
        self._cancelled += result.get('cancelled', False)
        self._skipped += result.get('skipped', False)

    def counts(self):
        succeeded, cancelled, skipped = self._succeeded, self._cancelled, self._skipped
        failed=len(self.results)-succeeded-cancelled-skipped
        return succeeded,failed,cancelled,skipped,max(0,self.total-len(self.results))

    def label(self):
        ok,failed,cancelled,skipped,remaining=self.counts()
        stage='Cancelling current operation…' if self.cancelling else self.stage
        return (f'{self.action}: file {self.index} of {self.total}: {Path(self.source).name}\n'
                f'{self.source}\n{stage}\nSucceeded: {ok}; failed: {failed}; cancelled: {cancelled}; skipped: {skipped}; remaining: {remaining}')


def warning_category(warning):
    if warning.startswith('PSD compatibility:'): return 'psd'
    if 'IPTC digest' in warning or 'IPTCDigest' in warning: return 'digest'
    if warning.startswith('Unprofiled RGB/grayscale'): return 'unprofiled'
    return warning


class WarningGroups:
    """Presentation observations, scoped to one result generation."""
    def __init__(self): self.categories = {}

    def add(self, row):
        if not row.warnings: return
        source = os.path.realpath(row.source)
        identity = getattr(row, 'identity', None)
        if identity is None:
            try:
                st = os.stat(source); identity = (st.st_dev, st.st_ino)
            except OSError: identity = source
        else: identity = tuple(identity[:2])
        for warning in row.warnings:
            files = self.categories.setdefault(warning_category(warning), {})
            entry = files.setdefault(identity, {'source': source, 'details': []})
            if warning not in entry['details']: entry['details'].append(warning)

    def captions(self, compact=False):
        for category, files in self.categories.items():
            n = len(files)
            noun = 'file' if n == 1 else 'files'

            if compact:
                images = 'image' if n == 1 else 'images'

                if category.startswith(
                    'This output is a still image.'
                ) and 'Motion Photo' in category:
                    yield (
                        f'{n} {images}: HDR/Motion Photo '
                        'content not preserved.'
                    )
                    continue

                short = {
                    'psd': 'Photoshop composite compatibility.',
                    'digest': 'IPTC digest notice.',
                    'unprofiled': 'Unprofiled input assumed sRGB.',
                }

                if category in short:
                    yield f'{n} {images}: {short[category]}'
                    continue

            captions = {
                'psd': (
                    f'{n} PSD {noun} used Photoshop '
                    'composites / best-effort reconstruction'
                ),
                'digest': (
                    f'{n} source {noun} emitted an IPTC '
                    'staging digest notice'
                ),
                'unprofiled': (
                    f'{n} unprofiled RGB/grayscale '
                    f'source {noun} assumed sRGB'
                ),
            }

            yield captions.get(
                category,
                f'{n} source {noun}: {category}',
            )

    def groups(self):
        return [(caption, '\n\n'.join(entry['source']+'\n'+'\n'.join(entry['details']) for entry in files.values()))
                for caption, files in zip(self.captions(), self.categories.values())]


def grouped_warnings(rows):
    """Deduplicate by original source identity, never by a derived/staging path."""
    groups = WarningGroups()
    for row in rows: groups.add(row)
    return groups.groups()


def shell_warning_rows(directory):
    import json
    from types import SimpleNamespace
    path=Path(directory)/'warnings.jsonl'
    if not path.exists(): return []
    return [SimpleNamespace(source=entry['source'],identity=entry.get('identity'),warnings=[entry['warning']])
            for line in path.read_text().splitlines() if line.strip()
            for entry in [json.loads(line)]]


@dataclass(frozen=True)
class CompletionPreferences:
    """Persistent preferences captured for one completion event."""

    report_mode: str = 'issues'
    show_destinations: bool = True
    expand_details: bool = False
    notify: str = 'inactive'
    open_output: bool = False
    sound: bool = False


@dataclass(frozen=True)
class CompletionDecision:
    """Presentation decisions, independent of processing success."""

    show_report: bool
    show_destinations: bool
    expand_details: bool
    notify: bool
    open_directories: tuple
    play_sound: bool


def load_completion_preferences(*, env=None):
    """Read completion preferences through the protected Settings reader."""
    from kim_settings_file import read_setting_values

    values = read_setting_values({
        'KIM_AFTER_REPORT_MODE': 'issues',
        'KIM_AFTER_REPORT_DESTINATIONS': 'yes',
        'KIM_AFTER_REPORT_DETAILS': 'no',
        'KIM_COMPLETION_NOTIFY': 'inactive',
        'KIM_COMPLETION_OPEN_OUTPUT': 'no',
        'KIM_COMPLETION_SOUND': 'no',
    }, env=env)

    def choice(key, allowed, default):
        value = values[key]
        return value if value in allowed else default

    def flag(key, default):
        return choice(
            key, ('yes', 'no'), default
        ) == 'yes'

    return CompletionPreferences(
        report_mode=choice(
            'KIM_AFTER_REPORT_MODE',
            ('always', 'issues', 'never'),
            'issues',
        ),
        show_destinations=flag(
            'KIM_AFTER_REPORT_DESTINATIONS', 'yes'
        ),
        expand_details=flag(
            'KIM_AFTER_REPORT_DETAILS', 'no'
        ),
        notify=choice(
            'KIM_COMPLETION_NOTIFY',
            ('always', 'inactive', 'never'),
            'inactive',
        ),
        open_output=flag(
            'KIM_COMPLETION_OPEN_OUTPUT', 'no'
        ),
        sound=flag(
            'KIM_COMPLETION_SOUND', 'no'
        ),
    )


def successful_output_directories(outputs):
    """Return distinct existing directories of published results.

    Callers must supply only successfully published output paths.
    Planned paths and failed results do not belong in this collection.
    """
    directories = {}

    for output in outputs:
        path = Path(output)

        if not path.is_absolute():
            continue

        try:
            if path.is_dir():
                parent = path.resolve(strict=True)
            elif path.is_file():
                parent = path.parent.resolve(strict=True)
            else:
                continue

            if not parent.is_dir():
                continue

        except (OSError, RuntimeError):
            continue

        directories.setdefault(str(parent), None)

    return tuple(directories)


def completion_decision(
    preferences,
    *,
    succeeded=0,
    failed=0,
    cancelled=0,
    skipped=0,
    warnings=False,
    outputs=(),
    active=True,
):
    """Resolve presentation policy without changing a job's outcome."""

    counts = (succeeded, failed, cancelled, skipped)

    if any(type(count) is not int or count < 0 for count in counts):
        raise ValueError('Invalid completion result counts.')

    retained = bool(outputs)

    if retained and not succeeded:
        raise ValueError(
            'Published outputs require successful results.'
        )

    actionable = bool(
        failed
        or (succeeded and (cancelled or skipped))
        or (cancelled and retained)
    )

    issues = bool(actionable or warnings or skipped)

    cancelled_only = bool(
        cancelled
        and not succeeded
        and not failed
        and not retained
    )

    empty = not any(counts) and not warnings

    if cancelled_only or empty:
        show_report = False
    else:
        show_report = (
            preferences.report_mode == 'always'
            or (
                preferences.report_mode == 'issues'
                and issues
            )
        )

    completed = bool(succeeded or failed or skipped)

    notify = bool(
        completed
        and not cancelled_only
        and (
            preferences.notify == 'always'
            or (
                preferences.notify == 'inactive'
                and not active
            )
        )
    )

    open_directories = ()

    if (
        preferences.open_output
        and succeeded
        and retained
    ):
        open_directories = successful_output_directories(
            outputs
        )

    return CompletionDecision(
        show_report=show_report,
        show_destinations=(
            show_report and preferences.show_destinations
        ),
        expand_details=(
            show_report and preferences.expand_details
        ),
        notify=notify,
        open_directories=open_directories,
        play_sound=bool(
            preferences.sound
            and completed
            and not cancelled_only
        ),
    )


def completion_application_active():
    """Return application activity, or None when it is unknown."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()

    if app is None:
        return None

    return app.applicationState() == Qt.ApplicationActive


def send_completion_notification(action, message):
    """Send an optional desktop notification without invoking a shell."""
    import shutil
    import subprocess

    executable = shutil.which('notify-send')

    if executable is None:
        return False

    result = run_observed(
        [
            executable,
            '--app-name=KIMng',
            '--icon=image-x-generic',
            '--',
            'KIMng - ' + action,
            message,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=3,
        check=False,
    )

    return result.returncode == 0


def open_completion_directory(directory):
    """Open an existing successful destination using the desktop."""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    path = Path(directory)

    if not path.is_absolute() or not path.is_dir():
        return False

    return QDesktopServices.openUrl(
        QUrl.fromLocalFile(str(path))
    )


def play_completion_sound():
    """Request the desktop's normal application alert sound."""
    from PySide6.QtWidgets import QApplication

    if QApplication.instance() is None:
        return False

    QApplication.beep()
    return True


def perform_completion_actions(
    action,
    decision,
    *,
    message,
    graphical=True,
):
    """Deliver optional completion actions independently of job results."""
    import sys
    import subprocess

    if not graphical:
        return ()

    failures = []

    def deliver(label, callback):
        try:
            if not callback():
                failures.append(label)
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.SubprocessError,
        ):
            failures.append(label)

    if decision.notify:
        deliver(
            'Desktop notification',
            lambda: send_completion_notification(
                action, message
            ),
        )

    if decision.play_sound:
        deliver(
            'Completion sound',
            play_completion_sound,
        )

    for directory in dict.fromkeys(decision.open_directories):
        deliver(
            'Open output directory: ' + directory,
            lambda directory=directory: open_completion_directory(
                directory
            ),
        )

    for failure in failures:
        print(
            'KIMng completion action unavailable: ' + failure,
            file=sys.stderr,
        )

    return tuple(failures)


def completion_preferences_or_default():
    """Keep presentation failures separate from completed publication."""
    import sys

    try:
        return load_completion_preferences()
    except (OSError, ValueError) as exc:
        print(
            'Unable to read KIMng completion preferences: ' + str(exc),
            file=sys.stderr,
        )
        return CompletionPreferences()


def completion_dialog(action, outputs, groups, *, decision=None):
    """One modeless result window using captured presentation preferences."""
    if decision is None:
        decision = completion_decision(
            CompletionPreferences(report_mode='always'),
            succeeded=len(outputs),
            warnings=bool(groups),
            outputs=outputs,
        )
    from PySide6.QtCore import QUrl, Qt
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QPlainTextEdit,QLayout,QSizePolicy)
    dialog=QDialog(); dialog.setWindowTitle('KIMng - '+action)
    dialog.setModal(False); layout=QVBoxLayout(dialog)
    # Hidden diagnostics must contribute no initial size. Qt's intrinsic layout
    # then gives the same compact geometry before and after every expansion.
    layout.setSizeConstraint(QLayout.SetFixedSize)
    dialog.result_label=QLabel(action+' created successfully'); dialog.result_label.setWordWrap(True)
    from kim_ui import information_summary
    information_summary(dialog.result_label)
    layout.addWidget(dialog.result_label)
    saved=QLabel('Saved as: '+'\n'.join(outputs)); saved.setTextFormat(Qt.PlainText)
    saved.setWordWrap(True); saved.setMinimumWidth(0)
    saved.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Preferred)
    saved.setMaximumWidth(dialog.screen().availableGeometry().width()*3//4)
    saved.setTextInteractionFlags(Qt.TextSelectableByMouse|Qt.TextSelectableByKeyboard)
    layout.addWidget(saved); dialog.saved_label=saved
    saved.setVisible(bool(outputs) and decision.show_destinations)
    dialog.details=QPlainTextEdit(); dialog.details.setReadOnly(True)
    dialog.details.setPlainText('\n\n'.join(caption+'\n'+details for caption,details in groups))
    dialog.details.hide(); layout.addWidget(dialog.details)
    dialog.copy=QPushButton('Copy Details'); dialog.copy.hide(); layout.addWidget(dialog.copy)
    dialog.details_button=QPushButton(f'Details ({len(groups)})'); dialog.details_button.setCheckable(True)
    dialog.details_button.setAccessibleName(f'Details ({len(groups)})')
    dialog.details_button.setVisible(bool(groups))
    def expand(opened):
        dialog.details.setVisible(opened); dialog.copy.setVisible(opened)
        layout.invalidate(); layout.activate(); dialog.adjustSize()
    dialog.details_button.toggled.connect(expand)
    dialog.details_button.setChecked(bool(groups) and decision.expand_details)
    from PySide6.QtWidgets import QApplication
    dialog.copy.clicked.connect(lambda:QApplication.clipboard().setText(dialog.details.toPlainText()))
    buttons=QHBoxLayout(); folder=QPushButton('Open folder'); dialog.done_button=QPushButton('Done')
    dialog.folder_button = folder
    folder.setEnabled(bool(outputs))
    folder.clicked.connect(lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(outputs[0]).parent))) if outputs else None)
    buttons.addWidget(folder); buttons.addStretch(1); buttons.addWidget(dialog.details_button); buttons.addWidget(dialog.done_button); layout.addLayout(buttons)
    dialog.done_button.clicked.connect(dialog.accept); dialog.done_button.setDefault(True)
    dialog.ensurePolished(); layout.activate(); dialog.adjustSize()
    return dialog


def publication_result(directory, action, outputs, status, graphical=None):
    rows=shell_warning_rows(directory)
    if status=='success' and outputs:
        from kim_source_advisories import undisclosed_warning_rows
        rows=undisclosed_warning_rows(directory,rows)
    groups=grouped_warnings(rows)
    import sys
    # Only a successful, validated publication is a success. Failures retain
    # their existing action error UI; the EXIT adapter never adds a notice modal.
    if status!='success' or not outputs:
        if outputs: print('Saved results retained: '+'; '.join(outputs),file=sys.stderr)
        for caption,details in groups: print(caption+'\n'+details,file=sys.stderr)
        return None
    if graphical is None: graphical=bool(os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'))
    preferences = completion_preferences_or_default()

    # This EXIT adapter may run separately from the original
    # operation window. Unknown activity must not be treated
    # as confirmed inactivity.
    decision = completion_decision(
        preferences,
        succeeded=len(outputs),
        warnings=bool(groups),
        outputs=outputs,
        active=True,
    )

    app = None

    if graphical and (
        decision.show_report
        or decision.notify
        or decision.open_directories
        or decision.play_sound
    ):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        if _kimng_gui_trace_started is not None:
            from kim_trace_qt import install_gui_trace
            install_gui_trace(app, _kimng_gui_trace_started)

        count = len(outputs)
        noun = 'output' if count == 1 else 'outputs'
        message = f'{count} {noun} created successfully.'

        if groups:
            message += ' Source advisories are available.'

        perform_completion_actions(
            action,
            decision,
            message=message,
        )

    if not decision.show_report:
        return None
    if not graphical:
        print(action+' created successfully', file=sys.stderr)
        if decision.show_destinations:
            print('Saved as: '+'; '.join(outputs), file=sys.stderr)
        for caption,details in groups: print(caption+'\n'+details,file=sys.stderr)
        return None
    dialog=completion_dialog(action,outputs,groups,decision=decision); dialog.show()
    app.exec()
    return dialog






def create_job_progress_dialog(
    text, cancel_text, minimum, maximum, parent=None
):
    """Common native cancellable execution progress widget.

    Keep Qt imports local so headless job accounting and
    execution do not acquire a mandatory GUI dependency.
    """
    from PySide6.QtCore import Qt, Signal, QTimer
    from PySide6.QtWidgets import (
        QDialog, QLabel, QProgressBar, QVBoxLayout,
        QHBoxLayout, QGridLayout, QPushButton,
        QSizePolicy, QWidget,
    )
    from kim_dialog_buttons import style_button

    class JobProgressDialog(QDialog):
        canceled = Signal()

        def __init__(self, text, cancel_text, minimum, maximum, parent=None):
            super().__init__(parent)
            self.finished_job = False
            self.completion_active = None
            self.cancelling = False
            self.setWindowModality(Qt.ApplicationModal)
            self.setWindowTitle('KIMng - Job progress')

            metrics = self.fontMetrics()
            available = self.screen().availableGeometry().width()

            self.setMinimumWidth(
                min(
                    metrics.horizontalAdvance('M') * 40,
                    available * 3 // 4,
                )
            )

            layout=QVBoxLayout(self)
            layout.setSpacing(8)
            self.label=QLabel(text); self.label.setWordWrap(True); self.label.setTextFormat(Qt.PlainText)
            self.label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard); layout.addWidget(self.label)
            self.source_directory = QLabel('')
            self.source_directory.setTextFormat(Qt.PlainText)
            self.source_directory.setWordWrap(True)
            self.source_directory.setSizePolicy(
                QSizePolicy.Preferred,
                QSizePolicy.Minimum,
            )
            self.source_directory.setTextInteractionFlags(
                Qt.TextSelectableByMouse
                | Qt.TextSelectableByKeyboard
            )
            self.source_directory.hide()
            layout.addWidget(self.source_directory)

            self.bar = QProgressBar()
            self.bar.setRange(minimum, maximum)
            layout.addWidget(self.bar)
            self.status_label = QLabel('')
            self.status_label.setWordWrap(True)
            self.status_label.setTextFormat(Qt.PlainText)
            self.status_label.hide()
            layout.addWidget(self.status_label)

            self.accounting = QWidget(self)
            accounting_layout = QGridLayout(self.accounting)
            accounting_layout.setContentsMargins(0, 0, 0, 0)

            self.count_labels = {}

            for column, (key, caption) in enumerate((
                ('succeeded', 'Succeeded'),
                ('failed', 'Failed'),
                ('cancelled', 'Cancelled'),
                ('skipped', 'Skipped'),
                ('remaining', 'Remaining'),
            )):
                heading = QLabel(caption)
                heading.setAlignment(Qt.AlignCenter)

                value = QLabel('0')
                value.setAlignment(Qt.AlignCenter)

                font = value.font()
                font.setBold(True)
                value.setFont(font)

                accounting_layout.addWidget(
                    heading, 0, column
                )
                accounting_layout.addWidget(
                    value, 1, column
                )
                accounting_layout.setColumnStretch(
                    column, 1
                )

                self.count_labels[key] = value

            self.accounting.hide()
            layout.addWidget(self.accounting)

            layout.setAlignment(Qt.AlignTop)

            for widget in (
                self.label,
                self.source_directory,
                self.bar,
                self.status_label,
                self.accounting,
            ):
                policy = widget.sizePolicy()
                policy.setVerticalPolicy(QSizePolicy.Maximum)
                widget.setSizePolicy(policy)

            accounting_layout.setVerticalSpacing(4)

            btn_row = QHBoxLayout()
            btn_row.setContentsMargins(0, 4, 0, 0)
            btn_row.addStretch(1)
            self.cancel_button = QPushButton(cancel_text)
            style_button(self.cancel_button, 'cancel', workflow_colors=True)
            self.cancel_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            self.cancel_button.clicked.connect(self.cancel)
            btn_row.addWidget(self.cancel_button)
            layout.addLayout(btn_row)

        def setMinimumDuration(self, _):
            self.ensurePolished()
            self.layout().activate()
            self.adjustSize()
            self.show()

        def _fit_visible_progress(self):
            layout = self.layout()

            # Reset previously calculated constraints before
            # measuring the current visible content.
            self.setMinimumHeight(0)
            self.source_directory.setMinimumHeight(0)

            layout.invalidate()
            layout.activate()

            minimum = layout.minimumSize()
            height = max(
                minimum.height(),
                layout.sizeHint().height(),
            )

            if layout.hasHeightForWidth():
                required = layout.heightForWidth(self.width())
                if required >= 0:
                    height = max(height, required)

            height = max(height, self.minimumSizeHint().height())

            self.setMinimumHeight(height)

            if self.height() != height:
                self.resize(self.width(), height)

        def setLabelText(self,text): self.label.setText(text)
        def setStatusText(self, text):
            visibility_changed = (
                self.status_label.isHidden() != (not bool(text))
            )

            self.status_label.setText(text)
            self.status_label.setVisible(bool(text))

            if visibility_changed and self.isVisible():
                self._fit_visible_progress()
        def setValue(self,value): self.bar.setValue(value)

        def configureItemProgress(self, total, *, determinate=True):
            """Enable optional per-item progress for a derivative batch."""
            from PySide6.QtWidgets import QLabel, QProgressBar

            self._item_progress_total = max(1, int(total))
            self._item_progress_determinate = bool(determinate)

            layout = self.bar.parentWidget().layout()
            index = layout.indexOf(self.bar)

            if index < 0:
                raise RuntimeError("Shared progress bar layout unavailable")

            self._item_progress_label = QLabel("Current video")
            self._item_progress_bar = QProgressBar()

            self._item_progress_bar.setRange(0, 100)
            self._item_progress_bar.setValue(0)
            self._item_progress_bar.setFormat("%p%")

            layout.insertWidget(index, self._item_progress_label)
            layout.insertWidget(index + 1, self._item_progress_bar)

            if self._item_progress_total == 1:
                self.bar.hide()
                self._item_progress_label.hide()
            else:
                self.bar.setRange(0, self._item_progress_total)
                self.bar.setValue(0)
                self.bar.setFormat("%v of %m completed")

            if not determinate:
                self._item_progress_bar.setRange(0, 0)

            if hasattr(self, "_fit_visible_progress"):
                self._fit_visible_progress()

        def setCurrentItemProgress(self, percent):
            """Update the current stage without claiming job completion."""
            if not hasattr(self, "_item_progress_bar"):
                return

            if percent is None:
                self._item_progress_bar.setRange(0, 0)
                return

            self._item_progress_bar.setRange(0, 100)
            self._item_progress_bar.setValue(
                max(0, min(100, int(percent)))
            )

        def setVideoBatchAccounting(
            self, completed, succeeded, failed, cancelled, skipped,
        ):
            """Use the existing shared accounting presentation."""
            remaining = max(
                0, self._item_progress_total - completed
            )

            if self._item_progress_total > 1:
                self.bar.setValue(completed)

            for key, value in (
                ("succeeded", succeeded),
                ("failed", failed),
                ("cancelled", cancelled),
                ("skipped", skipped),
                ("remaining", remaining),
            ):
                self.count_labels[key].setText(f"{value:,}")

            show_accounting = self._item_progress_total > 1
            visibility_changed = (
                self.accounting.isHidden() == show_accounting
            )

            self.accounting.setVisible(show_accounting)

            if visibility_changed and self.isVisible():
                self._fit_visible_progress()

        def setBatchStatus(self, job):
            succeeded, failed, cancelled, skipped, remaining = (
                job.counts()
            )

            self.bar.setMaximum(max(1, job.total))
            self.bar.setValue(len(job.results))

            if job.concurrent:
                active = job.active_count

                if active:
                    noun = "image" if active == 1 else "images"
                    self.setLabelText(
                        f"Processing {active:,} {noun}"
                        + (" concurrently" if active > 1 else "")
                    )
                else:
                    self.setLabelText(
                        f"{len(job.results):,} of "
                        f"{job.total:,} images completed"
                    )

                self.label.setToolTip("")
                self.source_directory.clear()
                self.source_directory.setToolTip("")
                self.source_directory.hide()

            elif job.source:
                source = Path(job.source)

                self.setLabelText(
                    f'Image {job.index} of {job.total}: '
                    + source.name
                )

                self.label.setToolTip(str(source))

                directory = str(source.parent)

                self.source_directory.setText(directory)
                self.source_directory.setToolTip(directory)
                self.source_directory.show()
            else:
                self.setLabelText(
                    f'{len(job.results):,} of '
                    f'{job.total:,} images completed'
                )

                self.label.setToolTip("")
                self.source_directory.clear()
                self.source_directory.setToolTip("")
                self.source_directory.hide()

            self.setStatusText(
                'Cancelling current operation…'
                if job.cancelling
                else (
                    f"{len(job.results):,} of "
                    f"{job.total:,} images completed"
                    if job.concurrent
                    else job.stage
                )
            )

            for key, value in (
                ('succeeded', succeeded),
                ('failed', failed),
                ('cancelled', cancelled),
                ('skipped', skipped),
                ('remaining', remaining),
            ):
                self.count_labels[key].setText(
                    f'{value:,}'
                )

            self.accounting.show()
            self._fit_visible_progress()

            if not getattr(self, '_initial_progress_fit', False):
                self._initial_progress_fit = True
                QTimer.singleShot(0, self._fit_visible_progress)

        def resizeEvent(self, event):
            super().resizeEvent(event)

            if hasattr(self, 'source_directory'):
                self.source_directory.setMinimumHeight(0)

                if not getattr(self, '_progress_refit_pending', False):
                    self._progress_refit_pending = True

                    def refit():
                        self._progress_refit_pending = False
                        if self.isVisible():
                            self._fit_visible_progress()

                    QTimer.singleShot(0, refit)

        def cancel(self):
            if self.finished_job or self.cancelling:
                return
            self.cancelling = True
            self.cancel_button.setText('Cancelling…')
            self.cancel_button.setEnabled(False)
            self.canceled.emit()

        def complete(self):
            self.completion_active = completion_application_active()
            self.finished_job = True
            self.accept()

        def closeEvent(self,event):
            if self.finished_job: event.accept()
            else: self.cancel(); event.ignore()

        def reject(self):
            if self.finished_job: super().reject()
            else: self.cancel()

    return JobProgressDialog(
        text, cancel_text, minimum, maximum, parent
    )



def run_progress_worker(dialog, worker, *, request_cancel=None):
    """Run an execution worker until it has fully terminated.

    The caller owns operation-specific progress signals,
    result accounting and error reporting.
    """
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()

    if app is None:
        raise RuntimeError(
            "Execution progress requires a QApplication"
        )

    if request_cancel is None:
        request_cancel = worker.requestInterruption

    cancelled_at = None

    def cancel():
        nonlocal cancelled_at
        if cancelled_at is None:
            cancelled_at = trace_clock()
            trace_milestone("cancel.requested")
        request_cancel()

    dialog.canceled.connect(cancel)
    worker.finished.connect(dialog.complete)

    worker.start()

    try:
        dialog.exec()
    finally:
        if worker.isRunning():
            if cancelled_at is None:
                cancelled_at = trace_clock()
                trace_milestone("cancel.requested")
            worker.requestInterruption()

            while worker.isRunning():
                app.processEvents()
                worker.wait(50)

        worker.wait()
        trace_interval("cancel.worker_settlement", cancelled_at)



def BatchProgressController(
    dialog, action, total, *, normalize_result=None
):
    """Construct a GUI-thread-owned batch progress controller.

    Operation-specific result normalization occurs inside
    the receiving GUI-thread slot.
    """
    from PySide6.QtCore import QObject, QThread, Slot
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()

    if app is None or QThread.currentThread() != app.thread():
        raise RuntimeError(
            "Batch progress must be created on the GUI thread"
        )

    class Controller(QObject):
        def __init__(self):
            super().__init__(dialog)
            self.dialog = dialog
            self.job = JobStatus(action=action, total=total)
            self.refresh()

        def refresh(self):
            if QThread.currentThread() != self.thread():
                raise RuntimeError(
                    "Batch progress accessed outside the GUI thread"
                )
            self.dialog.setBatchStatus(self.job)

        @Slot(str, int)
        def started(self, source, index, stage='Inspecting source'):
            self.job.start(source, index)
            self.job.stage = stage
            self.refresh()

        @Slot(int, int, str, str)
        def progressed(self, index, total, source, stage):
            self.job.total = total
            self.started(source, index, stage)

        @Slot(str)
        def stage_changed(self, stage):
            self.job.stage = stage
            self.refresh()

        @Slot(object)
        @Slot(object, int)
        def item_finished(self, result, index=None):
            if QThread.currentThread() != self.thread():
                raise RuntimeError(
                    "Batch result delivered outside the GUI thread"
                )

            if normalize_result is not None:
                result = normalize_result(result)

            self.job.finish(result)
            self.refresh()

        def request_cancel(self, worker):
            self.job.cancelling = True
            worker.requestInterruption()
            self.refresh()

        def run(self, worker):
            run_progress_worker(
                self.dialog,
                worker,
                request_cancel=lambda: self.request_cancel(worker),
            )

    return Controller()


def requires_actionable_result(*, failed, diagnostics=()):
    """Return whether an ordinary image action needs a result dialog.

    Ordinary success and cancellation return directly to Dolphin.
    Reviewed exclusions and unprocessed items do not independently
    require another dialog.

    Actual failures, execution errors and publication warnings
    remain visible through actionable diagnostics.
    """
    return bool(failed or diagnostics)


def build_batch_result(
    action, entries, sources, results,
    stopped=False, error=None,
    *, statistics=None, settings_summary='',
):
    """Translate ordinary execution outcomes into a structured batch report."""
    groups = {
        category: []
        for category in (
            'failed', 'cancelled', 'skipped',
            'unprocessed', 'excluded',
            'diagnostic', 'retained',
        )
    }

    report = {
        'action': action,
        'stopped': bool(stopped),
        'execution_error': str(error) if error else '',
        'succeeded': 0,
        'failed': 0,
        'cancelled': 0,
        'skipped': 0,
        'unprocessed': 0,
        'excluded': 0,
        'groups': groups,
    }
    if statistics:
        report['statistics'] = [
            (str(label), str(value)) for label, value in statistics
        ]
    if settings_summary:
        report['settings_summary'] = str(settings_summary)

    observed = set()

    for result in results:
        source = os.path.abspath(result['source'])
        observed.add(source)

        reason = result.get('error', '')
        detail = source + ('\n' + reason if reason else '')

        if result.get('ok'):
            report['succeeded'] += 1

            if result.get('warning'):
                groups['diagnostic'].append(
                    source + '\n' + result['warning']
                )

        elif result.get('cancelled'):
            report['cancelled'] += 1
            report['stopped'] = True
            groups['cancelled'].append(detail)

        elif result.get('skipped'):
            report['skipped'] += 1
            groups['skipped'].append(detail)

        else:
            report['failed'] += 1
            groups['failed'].append(detail)

    accounted = set(observed)

    for source in sources:
        source_abs = os.path.abspath(source)
        if source_abs not in accounted:
            accounted.add(source_abs)
            report['unprocessed'] += 1
            groups['unprocessed'].append(str(source))

    for entry in entries:
        source_abs = os.path.abspath(entry['source'])
        if entry['status'] == 'change' or source_abs in accounted:
            continue

        accounted.add(source_abs)
        report['excluded'] += 1

        reason = (
            entry.get('skip_reason')
            or entry.get('error')
            or 'Excluded during review'
        )

        groups['excluded'].append(
            entry['source'] + '\n' + reason
        )

    if error:
        groups['diagnostic'].append(str(error))

    if report['succeeded'] and (
        report['stopped']
        or report['failed']
        or report['unprocessed']
    ):
        groups['retained'].append(
            f"{report['succeeded']:,} successfully saved "
            f"{'image' if report['succeeded'] == 1 else 'images'}."
        )

    return report



def batch_result_heading(result):
    action = result['action']
    if action == 'Compress':
        action = 'Compression'

    if result['stopped'] or result['cancelled']:
        if result['failed']:
            return action + ' cancelled with errors'
        return action + ' cancelled'

    if (
        result['failed']
        or result.get('execution_error')
        or result.get('unprocessed', 0)
    ):
        if result['succeeded']:
            return action + ' partially completed'
        return action + ' failed'

    return action + ' completed'


def batch_result_rows(result):
    rows = [
        ('Succeeded', result['succeeded']),
        ('Failed', result['failed']),
    ]

    for label, key in (
        ('Cancelled during processing', 'cancelled'),
        ('Skipped', 'skipped'),
        ('Not processed', 'unprocessed'),
        ('Excluded during review', 'excluded'),
    ):
        if result[key]:
            rows.append((label, result[key]))

    return rows


def batch_result_details(result):
    sections = []

    for key, title in (
        ('failed', 'Failed files (up to first 10)'),
        ('cancelled', 'Cancelled files'),
        ('skipped', 'Skipped files'),
        ('unprocessed', 'Files not processed'),
        ('excluded', 'Excluded during review'),
        ('diagnostic', 'Additional diagnostics'),
        ('retained', 'Saved results retained'),
    ):
        values = result['groups'][key]

        if values:
            sections.append(
                title + '\n' + '\n\n'.join(values)
            )

    return '\n\n'.join(sections)


def batch_result_report_text(result, *, outputs=(), show_destinations=True):
    """Format the complete structured batch report for Copy Report and headless logs."""
    blocks = [batch_result_heading(result)]
    blocks.append('\n'.join(
        f'{label}: {count:,}' for label, count in batch_result_rows(result)
    ))

    stats = result.get('statistics') or ()
    if stats:
        blocks.append('\n'.join(f'{label}: {value}' for label, value in stats))

    settings_summary = result.get('settings_summary') or ''
    if settings_summary:
        settings_heading = (
            'Compression settings'
            if result['action'] == 'Compress'
            else 'Settings'
        )
        blocks.append(settings_heading + ':\n' + settings_summary)

    if show_destinations and outputs:
        blocks.append('Saved as:\n' + '\n'.join(str(p) for p in outputs))

    details = batch_result_details(result)
    if details:
        blocks.append(details)

    return '\n\n'.join(blocks)


def published_batch_outputs(entries, results):
    """Collect successful result paths, never unsuccessful planned outputs."""
    approved = {
        os.path.abspath(entry['source']): entry
        for entry in entries
        if entry['status'] == 'change'
    }

    outputs = {}

    for result in results:
        if not result.get('ok'):
            continue

        entry = approved.get(
            os.path.abspath(result['source'])
        )

        if entry is None:
            continue

        target = entry.get('target') or entry.get('output')
        observed = result.get('target') or result.get('output')

        if observed and target:
            if os.path.abspath(observed) != os.path.abspath(target):
                continue

        destination = observed or target

        if not destination:
            continue

        path = Path(destination)

        if path.is_absolute() and path.is_file():
            outputs.setdefault(str(path), None)

    return tuple(outputs)


def present_batch_completion(
    report,
    *,
    outputs=(),
    graphical=True,
    active=None,
    force_report=False,
):
    """Present one completed batch without changing its execution outcome."""
    import sys

    preferences = completion_preferences_or_default()

    diagnostics = report['groups']['diagnostic']
    failed = max(
        int(report['failed']),
        int(bool(report.get('execution_error'))),
    )
    succeeded = int(report['succeeded'])

    cancelled = int(report['cancelled'])
    skipped = int(report['skipped']) + int(report['excluded'])

    if report['stopped']:
        cancelled += int(report['unprocessed'])

        if not cancelled:
            cancelled = 1

    elif report['unprocessed']:
        skipped += int(report['unprocessed'])

    decision = completion_decision(
        preferences,
        succeeded=succeeded,
        failed=failed,
        cancelled=cancelled,
        skipped=skipped,
        warnings=bool(diagnostics),
        outputs=outputs,
        active=active is not False,
    )

    # Existing execution diagnostics remain actionable.
    # A zero per-file failure count does not prove that
    # execution itself completed without errors.
    if force_report or failed or diagnostics:
        if preferences.report_mode != 'never':
            from dataclasses import replace

            decision = replace(
                decision,
                show_report=True,
                show_destinations=preferences.show_destinations,
                expand_details=preferences.expand_details,
            )
        else:
            print(
                batch_result_heading(report),
                file=sys.stderr,
            )

            for label, count in batch_result_rows(report):
                print(f'{label}: {count}', file=sys.stderr)

            details = batch_result_details(report)

            if details:
                print(details, file=sys.stderr)

    message = batch_result_heading(report) + '. '
    message += '; '.join(
        f'{count} {label.lower()}'
        for label, count in batch_result_rows(report)
    ) + '.'

    if diagnostics:
        message += ' Diagnostics available.'

    if graphical:
        perform_completion_actions(
            report['action'],
            decision,
            message=message,
        )

    if not decision.show_report:
        return decision

    if not graphical:
        print(
            batch_result_report_text(
                report,
                outputs=outputs,
                show_destinations=decision.show_destinations,
            ),
            file=sys.stderr,
        )
        return decision

    batch_result_dialog(
        report,
        decision=decision,
        outputs=outputs,
    ).exec()

    return decision


def batch_result_dialog(result, *, decision=None, outputs=()):
    """Native compact result summary with optional wrapped details."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QApplication, QDialog, QDialogButtonBox,
        QFormLayout, QHBoxLayout, QLabel,
        QPlainTextEdit, QPushButton, QStyle, QVBoxLayout,
        QSizePolicy,
    )
    from kim_review_ui import clamp_review_geometry

    dialog = QDialog()
    heading = batch_result_heading(result)
    dialog.setWindowTitle('KIMng - ' + heading)

    layout = QVBoxLayout(dialog)

    header = QHBoxLayout()
    icon = QLabel()

    standard_icon = (
        QStyle.SP_MessageBoxWarning
        if result['failed']
        else QStyle.SP_MessageBoxInformation
    )

    icon.setPixmap(
        dialog.style().standardIcon(standard_icon).pixmap(36, 36)
    )
    icon.setAlignment(Qt.AlignTop)
    header.addWidget(icon)

    title = QLabel(heading)
    title.setTextFormat(Qt.PlainText)
    title.setWordWrap(True)
    font = title.font()
    font.setBold(True)
    title.setFont(font)
    header.addWidget(title, 1)
    title.setSizePolicy(
        QSizePolicy.Preferred, QSizePolicy.Maximum
    )
    header.setAlignment(Qt.AlignTop)

    layout.addLayout(header)

    if result['stopped'] or result['cancelled']:
        explanation = (
            'Processing was cancelled. '
            'Previously saved results have been kept.'
        )
    elif result['failed'] and result['succeeded']:
        explanation = 'Successfully saved results have been kept.'
    else:
        explanation = ''

    message = QLabel(explanation)
    message.setTextFormat(Qt.PlainText)
    message.setWordWrap(True)
    message.setSizePolicy(
        QSizePolicy.Preferred, QSizePolicy.Maximum
    )
    layout.addWidget(message)
    message.setVisible(bool(explanation))

    from kim_ui import (
        information_panel, information_caption, information_value,
    )
    from PySide6.QtWidgets import QWidget

    counts_panel = QWidget()
    information_panel(counts_panel)

    counts = QFormLayout(counts_panel)
    counts.setContentsMargins(12, 9, 12, 10)
    counts.setHorizontalSpacing(20)
    counts.setVerticalSpacing(6)
    counts.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)

    for label, value in batch_result_rows(result):
        number = QLabel(f'{value:,}')
        number.setTextInteractionFlags(
            Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard
        )

        caption = QLabel(label + ':')
        caption.setTextFormat(Qt.PlainText)
        information_caption(caption)
        information_value(number, increase=1)

        counts.addRow(caption, number)

    dialog.statistic_labels = {}
    for label, value in result.get('statistics') or ():
        stat_text = str(value)
        stat_label = QLabel(stat_text)
        stat_label.setTextFormat(Qt.PlainText)
        stat_label.setWordWrap(len(stat_text) > 48)
        stat_label.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Preferred
        )
        stat_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        caption = QLabel(label + ':')
        caption.setTextFormat(Qt.PlainText)
        information_caption(caption)
        information_value(stat_label, increase=1)
        counts.addRow(caption, stat_label)
        dialog.statistic_labels[str(label)] = stat_label

    counts.setFormAlignment(Qt.AlignTop | Qt.AlignLeft)
    layout.addWidget(counts_panel)

    settings_summary = result.get('settings_summary') or ''
    if settings_summary:
        settings_heading = QLabel(
            'Compression settings'
            if result['action'] == 'Compress'
            else 'Settings'
        )
        heading_font = settings_heading.font()
        heading_font.setBold(True)
        settings_heading.setFont(heading_font)
        settings_heading.setSizePolicy(
            QSizePolicy.Preferred, QSizePolicy.Maximum
        )
        layout.addWidget(settings_heading)

        settings_label = QLabel(settings_summary)
        settings_label.setTextFormat(Qt.PlainText)
        settings_label.setWordWrap(True)
        settings_label.setSizePolicy(
            QSizePolicy.Preferred, QSizePolicy.Maximum
        )
        settings_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(settings_label)
        dialog.settings_label = settings_label

    dialog.destinations = None
    if (
        decision is not None
        and decision.show_destinations
        and outputs
    ):
        from PySide6.QtCore import QSize

        class _OutputsTextEdit(QPlainTextEdit):
            def __init__(self, preferred_h, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self._preferred_h = preferred_h

            def sizeHint(self):
                return QSize(420, self._preferred_h)

            def minimumSizeHint(self):
                # QAbstractScrollArea reports a larger minimum than its
                # natural list height; keep one to three outputs compact.
                return QSize(120, self.minimumHeight())

        probe_edit = QPlainTextEdit()
        line_height = probe_edit.fontMetrics().lineSpacing()
        hbar_h = probe_edit.horizontalScrollBar().sizeHint().height()
        frame_h = probe_edit.frameWidth() * 2
        margin_h = int(probe_edit.document().documentMargin() * 2)
        chrome_h = hbar_h + frame_h + margin_h + 6
        probe_edit.deleteLater()

        output_count = len(outputs)
        visible_lines = min(8, max(1, output_count))
        preferred_height = line_height * visible_lines + chrome_h
        min_lines = min(3, max(1, output_count))
        min_height = line_height * min_lines + chrome_h

        destinations = _OutputsTextEdit(preferred_height)
        destinations.setReadOnly(True)
        destinations.setLineWrapMode(QPlainTextEdit.NoWrap)
        destinations.setPlainText('\n'.join(outputs))
        destinations.setMinimumHeight(min_height)
        if output_count <= 6:
            destinations.setMaximumHeight(preferred_height + 4)
            destinations.setSizePolicy(
                QSizePolicy.Expanding, QSizePolicy.Preferred
            )
            dest_stretch = 0
        else:
            destinations.setSizePolicy(
                QSizePolicy.Expanding, QSizePolicy.Expanding
            )
            dest_stretch = 1
        saved_label = QLabel('Saved as:')
        saved_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        layout.addWidget(saved_label)
        layout.addWidget(destinations, dest_stretch)
        dialog.destinations = destinations

        output_actions = QHBoxLayout()

        reveal = QPushButton(
            'Show in Dolphin'
            if len(outputs) == 1
            else 'Open output folders'
        )
        reveal.setAutoDefault(False)

        from PySide6.QtGui import QIcon

        reveal.setIcon(QIcon.fromTheme('folder-open'))

        def reveal_outputs():
            from pathlib import Path
            from PySide6.QtWidgets import QMessageBox

            try:
                if len(outputs) == 1:
                    spawn_observed([
                        'dolphin', '--select',
                        str(outputs[0]),
                    ])
                else:
                    directories = dict.fromkeys(
                        str(Path(output).parent)
                        for output in outputs
                    )

                    spawn_observed([
                        'dolphin', *directories,
                    ])
            except OSError as exc:
                QMessageBox.warning(
                    dialog,
                    'Open output location',
                    str(exc),
                )

        reveal.clicked.connect(reveal_outputs)
        output_actions.addWidget(reveal)
        output_actions.addStretch(1)

        layout.addLayout(output_actions)

    details_text = batch_result_details(result)

    dialog.details = QPlainTextEdit()
    dialog.details.setReadOnly(True)
    dialog.details.setPlainText(details_text)
    dialog.details.setLineWrapMode(QPlainTextEdit.WidgetWidth)
    dialog.details.setHorizontalScrollBarPolicy(
        Qt.ScrollBarAlwaysOff
    )
    dialog.details.setMinimumHeight(180)
    dialog.details.hide()
    layout.addWidget(dialog.details, 1)

    # Surplus height (enlarged or restored geometry) goes to expanded
    # details first, then the scrollable output list; with neither it
    # collects below the content instead of widening section gaps.
    spacer_index = layout.count()
    layout.addStretch(1)

    def distribute_surplus():
        details_open = dialog.details.isVisible()
        has_list = dialog.destinations is not None
        scrollable_list = has_list and len(outputs) > 6
        layout.setStretch(
            spacer_index,
            0 if details_open or scrollable_list else 1,
        )
        if has_list:
            layout.setStretchFactor(
                dialog.destinations,
                1 if (scrollable_list and not details_open) else 0,
            )

    button_row = QHBoxLayout()

    dialog.details_button = QPushButton('Show details')
    dialog.details_button.setCheckable(True)
    dialog.details_button.setVisible(bool(details_text))

    copy = QPushButton('Copy details')
    copy.hide()
    copy.clicked.connect(
        lambda: QApplication.clipboard().setText(
            dialog.details.toPlainText()
        )
    )

    dialog.copy_report_button = QPushButton('Copy Report')
    dialog.copy_report_button.setAutoDefault(False)
    dialog.copy_report_button.clicked.connect(
        lambda: QApplication.clipboard().setText(
            batch_result_report_text(
                result,
                outputs=outputs,
                show_destinations=bool(
                    outputs and (decision is None or decision.show_destinations)
                ),
            )
        )
    )

    button_row.addWidget(dialog.details_button)
    button_row.addWidget(copy)
    button_row.addWidget(dialog.copy_report_button)
    button_row.addStretch()

    buttons = QDialogButtonBox(QDialogButtonBox.Close)
    buttons.rejected.connect(dialog.reject)
    button_row.addWidget(buttons)

    layout.addLayout(button_row)

    def expand(opened):
        dialog.details_button.setText(
            'Hide details' if opened else 'Show details'
        )
        dialog.details.setVisible(opened)
        copy.setVisible(opened)
        distribute_surplus()
        layout.invalidate()
        layout.activate()

        if opened:
            dialog.resize(
                max(dialog.width(), 650),
                max(dialog.height(), 440),
            )
        else:
            dialog.adjustSize()
            dialog.resize(
                max(460, dialog.sizeHint().width()),
                dialog.sizeHint().height(),
            )

        clamp_review_geometry(dialog)

    dialog.details_button.toggled.connect(expand)
    if decision is not None and decision.expand_details and details_text:
        dialog.details_button.setChecked(True)

    distribute_surplus()
    dialog.ensurePolished()
    layout.activate()
    dialog.adjustSize()
    dialog.resize(
        max(460, dialog.sizeHint().width()),
        dialog.sizeHint().height(),
    )
    clamp_review_geometry(dialog)

    return dialog
