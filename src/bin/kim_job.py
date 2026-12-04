"""Shared job state and source-based diagnostic grouping, independent of Qt."""
from dataclasses import dataclass, field
import os
from pathlib import Path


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

    def __post_init__(self):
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


def completion_dialog(action, outputs, groups):
    """One modeless result window. Advisory details open only on an explicit click."""
    from PySide6.QtCore import QUrl, Qt
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QPlainTextEdit,QLayout,QSizePolicy)
    dialog=QDialog(); dialog.setWindowTitle('KIMng - '+action)
    dialog.setModal(False); layout=QVBoxLayout(dialog)
    # Hidden diagnostics must contribute no initial size. Qt's intrinsic layout
    # then gives the same compact geometry before and after every expansion.
    layout.setSizeConstraint(QLayout.SetFixedSize)
    dialog.result_label=QLabel(action+' created successfully'); dialog.result_label.setWordWrap(True)
    layout.addWidget(dialog.result_label)
    saved=QLabel('Saved as: '+'\n'.join(outputs)); saved.setTextFormat(Qt.PlainText)
    saved.setWordWrap(True); saved.setMinimumWidth(0)
    saved.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Preferred)
    saved.setMaximumWidth(dialog.screen().availableGeometry().width()*3//4)
    saved.setTextInteractionFlags(Qt.TextSelectableByMouse|Qt.TextSelectableByKeyboard)
    layout.addWidget(saved); dialog.saved_label=saved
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
    from PySide6.QtWidgets import QApplication
    dialog.copy.clicked.connect(lambda:QApplication.clipboard().setText(dialog.details.toPlainText()))
    buttons=QHBoxLayout(); folder=QPushButton('Open folder'); dialog.done_button=QPushButton('Done')
    folder.clicked.connect(lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(outputs[0]).parent))))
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
    # Successful publications return quietly unless source advisories need attention.
    if not groups: return None
    if not graphical:
        print(action+' created successfully\nSaved as: '+'; '.join(outputs),file=sys.stderr)
        for caption,details in groups: print(caption+'\n'+details,file=sys.stderr)
        return None
    from PySide6.QtWidgets import QApplication
    app=QApplication.instance() or QApplication([])
    dialog=completion_dialog(action,outputs,groups); dialog.show()
    app.exec()
    return dialog


def show_shell_warnings(directory, disclosed=None):
    rows = shell_warning_rows(directory)

    if disclosed:
        import json
        disclosed_pairs = set()

        try:
            for line in Path(disclosed).read_text().splitlines():
                if not line.strip():
                    continue
                item = json.loads(line)
                disclosed_pairs.add((
                    os.path.realpath(item["source"]),
                    item["category"],
                ))
        except (OSError, ValueError, KeyError, TypeError):
            # On corrupt disclosure state, retain every warning.
            disclosed_pairs.clear()

        rows = [
            row for row in rows
            if (
                os.path.realpath(row.source),
                warning_category(row.warnings[0])
            ) not in disclosed_pairs
        ]

    groups = grouped_warnings(rows)
    if not groups: return
    if not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        import sys
        for caption,details in groups: print(caption+'\n'+details,file=sys.stderr)
        return
    from PySide6.QtWidgets import QApplication,QDialog,QVBoxLayout,QDialogButtonBox
    from kim_recipe_run import WarningView
    app=QApplication.instance() or QApplication([]); dialog=QDialog(); dialog.setWindowTitle('KIMng - Source notices')
    layout=QVBoxLayout(dialog); view=WarningView(); view.set_rows(rows); layout.addWidget(view)
    buttons=QDialogButtonBox(QDialogButtonBox.Close); buttons.rejected.connect(dialog.reject); layout.addWidget(buttons)
    dialog.resize(660,220); dialog.exec()




def create_job_progress_dialog(
    text, cancel_text, minimum, maximum, parent=None
):
    """Common native cancellable execution progress widget.

    Keep Qt imports local so headless job accounting and
    execution do not acquire a mandatory GUI dependency.
    """
    from PySide6.QtCore import Qt, Signal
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
            layout.invalidate()
            layout.activate()

            minimum = layout.minimumSize()

            self.setMinimumHeight(minimum.height())

            if self.height() < minimum.height():
                self.resize(self.width(), minimum.height())
        def setLabelText(self,text): self.label.setText(text)
        def setStatusText(self, text):
            self.status_label.setText(text)
            self.status_label.setVisible(bool(text))
        def setValue(self,value): self.bar.setValue(value)

        def setBatchStatus(self, job):
            succeeded, failed, cancelled, skipped, remaining = (
                job.counts()
            )

            self.bar.setMaximum(max(1, job.total))
            self.bar.setValue(len(job.results))

            if job.source:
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

            self.setStatusText(
                'Cancelling current operation…'
                if job.cancelling
                else job.stage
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

        def cancel(self):
            if self.finished_job or self.cancelling:
                return
            self.cancelling = True
            self.cancel_button.setText('Cancelling…')
            self.cancel_button.setEnabled(False)
            self.canceled.emit()

        def complete(self):
            self.finished_job=True; self.accept()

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

    dialog.canceled.connect(request_cancel)
    worker.finished.connect(dialog.complete)

    worker.start()

    try:
        dialog.exec()
    finally:
        if worker.isRunning():
            worker.requestInterruption()

            while worker.isRunning():
                app.processEvents()
                worker.wait(50)

        worker.wait()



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


def show_compression_result(
    *,
    ok: int,
    failed: int,
    cancelled: int,
    skipped: int,
    original: int,
    output: int,
    measured: int,
    settings: str,
    stopped: bool,
    detail_lines: list[str] | tuple[str, ...] = (),
) -> None:
    """Present one native compression result for success, failure or cancellation."""
    import gettext
    import sys
    tr = gettext.translation('kimng', localedir=os.environ.get('TEXTDOMAINDIR') or
                             Path(__file__).resolve().parent.parent/'locale', fallback=True).gettext
    if stopped or cancelled:
        heading = tr('Compression cancelled. Successfully saved results were kept')
    elif failed and not ok:
        heading = tr('Compression failed')
    elif failed or skipped:
        heading = tr('Compression partially completed')
    else:
        heading = tr('Compression completed')
    lines = [heading, '', tr('Files successfully processed:') + f' {ok}',
             tr('Files failed:') + f' {failed}']
    if cancelled or skipped or stopped:
        lines += [tr('Files cancelled:') + f' {cancelled}', tr('Files skipped:') + f' {skipped}']
    if measured == ok:
        factor, unit = 1, 'B'
        for candidate in ('KiB', 'MiB', 'GiB', 'TiB', 'PiB'):
            if max(original, output) < factor * 1024: break
            factor *= 1024
            unit = candidate
        def size(value): return f'{value / factor:,.2f} {unit} ({value:,} ' + tr('bytes') + ')'
        saved = original - output
        lines += ['', tr('Original total size:') + ' ' + size(original),
                  tr('Output total size:') + ' ' + size(output),
                  (tr('Size increase:') if saved < 0 else tr('Bytes saved:')) + ' ' + size(abs(saved))]
        percent = f'{abs(saved) * 100 / original:.2f}%' if original and ok else tr('Not applicable (zero original size)')
        lines.append((tr('Percentage increased:') if saved < 0 else tr('Percentage saved:')) + ' ' + percent)
    elif ok:
        lines += ['', tr('Size statistics unavailable: a published output size could not be read.')]
    if not ok:
        lines += ['', tr('No outputs were successfully published; size savings are not applicable.')]
    if settings: lines += ['', tr('Compression settings:'), settings]
    message = '\n'.join(lines)
    details = '\n'.join(detail_lines)
    if not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        print(message + ('\n\n' + details if details else ''), file=sys.stderr)
        return
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication.instance() or QApplication([])
    dialog = QMessageBox()
    dialog.setWindowTitle(tr('KIMng - Compression results'))
    dialog.setTextFormat(Qt.PlainText)
    dialog.setText(message)
    if details: dialog.setDetailedText(details)
    dialog.setIcon(QMessageBox.Warning if failed or cancelled or stopped else QMessageBox.Information)
    dialog.exec()


BATCH_ACTION_NAMES = {
    'convert': 'Conversion',
    'resize': 'Resize',
    'flipflop': 'Flip',
    'rotate': 'Rotation',
    'rotatewithexif': 'Rotation',
    'rename': 'Rename',
    'stripmeta': 'Metadata removal',
    'copyright': 'Copyright',
    'capturedate': 'Set dates',
    'timeshift': 'Adjust dates',
    'datesync': 'Set dates',
    'webexport': 'Web export',
    'location-gpx': 'GPS metadata',
    'location-copy': 'GPS metadata',
    'location-apply': 'GPS metadata',
    'location-reduce': 'GPS metadata',
    'album': 'PDF album',
    'contactsheet': 'Contact sheet',
    'collage': 'Collage',
    'gallery': 'Gallery',
    'slideshow': 'Slideshow',
    'animate': 'Animation',
    'print': 'Print PDF',
    'tiffjoin': 'TIFF document',
    'video': 'Video conversion',
    'videoframes': 'Video frame extraction',
    'videoaudio': 'Audio extraction',
    'videogif': 'Video to GIF',
}


def read_batch_result(path):
    """Read invocation-private outcome records without inspecting images."""
    import json

    path = Path(path)
    fields = [
        os.fsdecode(value)
        for value in path.read_bytes().split(b'\0')[:-1]
    ]

    if len(fields) < 7 or (len(fields) - 7) % 2:
        raise ValueError('Incomplete batch result records.')

    action, stopped = fields[:2]
    if stopped not in ('true', 'false'):
        raise ValueError('Invalid cancellation state.')

    counts = list(map(int, fields[2:7]))
    if any(count < 0 for count in counts):
        raise ValueError('Invalid batch result counts.')

    ok, failed, cancelled, skipped, unprocessed = counts

    groups = {
        'failed': [],
        'cancelled': [],
        'skipped': [],
        'unprocessed': [],
        'excluded': [],
        'diagnostic': [],
        'retained': [],
    }

    for category, value in zip(fields[7::2], fields[8::2]):
        if category not in groups:
            raise ValueError('Unknown batch result category.')
        groups[category].append(value)

    # Convert's approved executable inventory excludes blocked
    # and skipped review entries. Report them separately.
    approval_path = path.parent / 'preview.approved'

    if action == 'convert' and approval_path.is_file():
        approval = json.loads(approval_path.read_text())

        for entry in approval.get('excluded_entries', []):
            reason = entry.get('reason') or 'Excluded during review'
            groups['excluded'].append(
                str(entry['source']) + '\n' + str(reason)
            )

    return {
        'action': BATCH_ACTION_NAMES.get(
            action, action.replace('-', ' ').capitalize()
        ),
        'stopped': stopped == 'true',
        'succeeded': ok,
        'failed': failed,
        'cancelled': cancelled,
        'skipped': skipped,
        'unprocessed': unprocessed,
        'excluded': len(groups['excluded']),
        'groups': groups,
    }


def build_batch_result(
    action, entries, sources, results,
    stopped=False, error=None,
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
        'succeeded': 0,
        'failed': 0,
        'cancelled': 0,
        'skipped': 0,
        'unprocessed': 0,
        'excluded': 0,
        'groups': groups,
    }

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

    for source in sources:
        if os.path.abspath(source) not in observed:
            report['unprocessed'] += 1
            groups['unprocessed'].append(str(source))

    for entry in entries:
        if entry['status'] == 'change':
            continue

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
            f"{report['succeeded']:,} successfully saved images."
        )

    return report



def batch_result_heading(result):
    action = result['action']

    if result['stopped'] or result['cancelled']:
        if result['failed']:
            return action + ' cancelled with errors'
        return action + ' cancelled'

    if result['failed']:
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


def batch_result_dialog(result):
    """Native compact result summary with optional wrapped details."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QApplication, QDialog, QDialogButtonBox,
        QFormLayout, QHBoxLayout, QLabel,
        QPlainTextEdit, QPushButton, QStyle, QVBoxLayout,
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

    layout.addLayout(header)

    if result['stopped'] or result['cancelled']:
        explanation = (
            'Processing was cancelled. '
            'Previously saved results have been kept.'
        )
    else:
        explanation = (
            'Review the results below. '
            'Successfully saved results have been kept.'
        )

    message = QLabel(explanation)
    message.setTextFormat(Qt.PlainText)
    message.setWordWrap(True)
    layout.addWidget(message)

    counts = QFormLayout()

    for label, value in batch_result_rows(result):
        number = QLabel(f'{value:,}')
        number.setTextInteractionFlags(Qt.TextSelectableByMouse)
        counts.addRow(label + ':', number)

    layout.addLayout(counts)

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

    button_row.addWidget(dialog.details_button)
    button_row.addWidget(copy)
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

    dialog.ensurePolished()
    layout.activate()
    dialog.adjustSize()
    dialog.resize(
        max(460, dialog.sizeHint().width()),
        dialog.sizeHint().height(),
    )
    clamp_review_geometry(dialog)

    return dialog


def show_batch_result(path):
    import sys

    result = read_batch_result(path)

    if not (
        os.environ.get('DISPLAY')
        or os.environ.get('WAYLAND_DISPLAY')
    ):
        print(batch_result_heading(result), file=sys.stderr)

        for label, count in batch_result_rows(result):
            print(f'{label}: {count}', file=sys.stderr)

        details = batch_result_details(result)
        if details:
            print(details, file=sys.stderr)

        return

    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    dialog = batch_result_dialog(result)
    dialog.exec()


if __name__=='__main__':
    import sys
    if sys.argv[1:2] == ['--batch-result']:
        if len(sys.argv) != 3:
            raise SystemExit(2)
        show_batch_result(sys.argv[2])
    elif len(sys.argv)>2 and sys.argv[2]=='--publication':
        directory,_,action,status,manifest=sys.argv[1:]
        path=Path(manifest)
        outputs=[os.fsdecode(name) for name in path.read_bytes().split(b'\0') if name] if path.exists() else []
        publication_result(directory,action,outputs,status)
    else: show_shell_warnings(sys.argv[1])
