"""Dolphin-selected extension inspection and reviewed copy planning."""
from kim_dialog_buttons import style_button, style_button_box
import os
from pathlib import Path
import stat
import sys

from kim_annotations import identity, read_tags
from kim_process import inspection_context
from kim_ui import tr

# Deliberately distinguish JPEG 2000 containers from raw codestreams. Generic
# HEIF content is accepted under either established HEIF/HEIC image suffix.
FORMATS = {
    'JPEG': ('JPEG', ('jpg', 'jpeg', 'jpe', 'jfif')),
    'PNG': ('PNG', ('png', 'apng')),
    'WEBP': ('WebP', ('webp',)), 'Extended WEBP': ('WebP', ('webp',)),
    'AVIF': ('AVIF', ('avif',)),
    'HEIC': ('HEIC/HEIF', ('heic', 'heif')), 'HEIF': ('HEIC/HEIF', ('heif', 'heic')),
    'GIF': ('GIF', ('gif',)), 'TIFF': ('TIFF', ('tif', 'tiff')),
    'BMP': ('BMP', ('bmp', 'dib')), 'PSD': ('PSD', ('psd',)),
    'JP2': ('JPEG 2000', ('jp2',)), 'JPC': ('JPEG 2000 codestream', ('j2k', 'j2c', 'jpc')),
    'J2C': ('JPEG 2000 codestream', ('j2k', 'j2c', 'jpc')),
    'J2K': ('JPEG 2000 codestream', ('j2k', 'j2c', 'jpc')),
    'JXL': ('JPEG XL', ('jxl',)),
}
IMAGE_SUFFIXES = {ext for _, extensions in FORMATS.values() for ext in extensions}


def source_stamp(path):
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(tr('Select an ordinary file with no symlinks or hardlink aliases'))
    return ':'.join(map(str, identity(info)))


def inspect_file(path):
    suffix = Path(path).suffix.lstrip('.').lower()
    row = dict(path=path, format='', extension=suffix, suggested='', status='', stamp='')
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode): raise ValueError(tr('Select a regular file without a symlink'))
        stamp = ':'.join(map(str, identity(info)))
        data, inspected, rc = read_tags(path, ('FileType', 'MajorBrand', 'CompatibleBrands'), numeric=True)
        if stamp != ':'.join(map(str, inspected)): raise ValueError(tr('Source changed during inspection'))
        kind = data.get('File:FileType', '')
        brands = {str(data.get('QuickTime:MajorBrand', ''))}
        compatible = data.get('QuickTime:CompatibleBrands', [])
        brands.update(compatible if isinstance(compatible, list) else str(compatible).split())
        if kind in ('HEIF', 'HEIC') and brands.intersection(('avif', 'avis')): kind = 'AVIF'
        recognized = FORMATS.get(kind)
        # Generic HEIF brands establish the container, but not its codec. Do
        # not recommend HEVC suffixes for an ambiguous AV1/generic container.
        if kind == 'HEIF' and not brands.intersection(('heic', 'heix', 'hevc', 'hevx')):
            recognized = None
        error = str(data.get('ExifTool:Error', ''))
        if rc and not kind and error and 'Unknown file type' not in error and 'File is empty' not in error:
            raise ValueError(error)
        if recognized:
            row['format'], extensions = recognized
            row['suggested'] = extensions[0] if suffix not in extensions else suffix
            row['status'] = tr('Correct') if suffix in extensions else tr('Extension mismatch')
            row['stamp'] = stamp
            row['mismatch'] = suffix not in extensions
        elif rc and not kind:
            # ExifTool uses an error for unrecognized content too. That is an
            # unknown format, not proof that an image is damaged.
            row['status'] = tr('Unknown or unsupported format')
        else:
            row['format'] = str(kind)
            row['status'] = tr('Unknown or unsupported format')
    except Exception as exc:
        row['status'] = tr('Inspection failure')
        row['detail'] = str(exc)
    return row




def stage_copy(source, stage, expected):
    """Stage verified bytes from an inspected independent source."""
    from kim_file_copy import stage_verified_copy
    from kim_process import source_token

    source = Path(source)
    stage = Path(stage)

    if source_stamp(source) != expected:
        raise ValueError(tr('Selected source changed'))

    token = source_token(source.lstat())

    if source_stamp(source) != expected:
        raise ValueError(tr('Selected source changed'))

    stage_verified_copy(source, stage, token)

    if source_stamp(source) != expected:
        raise ValueError(tr('Selected source changed'))



def build_extension_plan(rows, directory=""):
    """Create an exact, collision-safe plan from inspected sources."""
    from kim_destination import (
        validate_shared_directory,
        reserve_numbered_destination,
    )
    from kim_preview import (
        absolute,
        identity as reviewed_identity,
        physical_target_key,
        target_snapshot,
        verify_plan,
    )
    from kim_process import (
        checkpoint,
        validate_workflow_component,
    )

    directory = validate_shared_directory(directory)

    entries = []
    identities = set()
    reserved = set()

    allowed = {
        "jpg", "png", "webp", "avif", "heic", "heif",
        "gif", "tif", "bmp", "psd", "jp2", "j2k", "jxl",
    }

    for row in rows:
        checkpoint()

        source = Path(absolute(row["path"]))

        extension = row["suggested"]
        expected = row["stamp"]

        if extension not in allowed:
            raise ValueError("Unsupported proposed extension")

        if source_stamp(source) != expected:
            raise ValueError(
                "An inspected source changed. Inspect it again."
            )

        reviewed = reviewed_identity(source)

        key = tuple(reviewed[:2])

        if key in identities:
            raise ValueError("Duplicate selected source")

        identities.add(key)

        base = source.name

        if "." in base and not (
            base.startswith(".") and base.count(".") == 1
        ):
            stem = base.rsplit(".", 1)[0]
        else:
            stem = base

        parent = Path(directory) if directory else source.parent

        def candidate_for(number):
            suffix = "" if number == 0 else "_" + str(number)

            return parent / (
                stem + suffix + "." + extension
            )

        target, _ = reserve_numbered_destination(
            candidate_for,
            physical_target_key,
            reserved,
            maximum=100000,
        )

        validate_workflow_component(target.name)

        destination = target_snapshot(target)

        if destination["entry"] is not None:
            raise ValueError(
                "Destination changed during planning"
            )

        if source_stamp(source) != expected:
            raise ValueError(
                "Inspected source changed during planning"
            )

        if reviewed_identity(source) != reviewed:
            raise ValueError(
                "Source identity changed during planning"
            )

        entries.append({
            "source": str(source),
            "target": str(target),
            "identity": reviewed,
            "destination": destination,
            "status": "change",
            "publication": "create",
            "warnings": [],
            "rows": [],
            "args": [],
        })

    plan = {
        "operation": "checkextensions",
        "policy": "create",
        "config": {
            "directory": directory,
        },
        "entries": entries,
        "total": len(entries),
    }

    verify_plan(plan)

    return plan


def selected_sources(inputs):
    """Resolve only the selection supplied by Dolphin.

    Explicitly selected directories may be inspected nonrecursively.
    No internal source selection or directory navigation is provided.
    """
    seen = set()

    for raw in inputs:
        path = Path(os.path.abspath(raw))

        if path.is_symlink():
            continue

        if path.is_dir():
            with os.scandir(path) as entries:
                for entry in entries:
                    if entry.is_symlink():
                        continue

                    if not entry.is_file(follow_symlinks=False):
                        continue

                    candidate = entry.path

                    if candidate not in seen:
                        seen.add(candidate)
                        yield candidate, True

        elif str(path) not in seen:
            seen.add(str(path))
            yield str(path), False


def review_extensions(parent, rows, directory=""):
    """Use shared destination controls and review button conventions."""
    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import (
        QDialog,
        QVBoxLayout,
        QHBoxLayout,
        QLabel,
        QTableWidget,
        QTableWidgetItem,
        QAbstractItemView,
        QMessageBox,
    )

    from kim_review_ui import (
        DestinationControls,
        DestinationReviewLifecycle,
        review_title,
        review_buttons,
        remember_dialog_size,
        configure_review_columns,
        save_review_columns,
    )

    from kim_preview import verify_plan

    plan = build_extension_plan(rows, directory)

    dialog = QDialog(parent)

    dialog.setWindowTitle(
        review_title("Check extensions")
    )

    layout = QVBoxLayout(dialog)

    summary = QLabel()
    layout.addWidget(summary)

    note = QLabel(
        tr("Originals will be kept.")
    )

    note.setWordWrap(True)

    layout.addWidget(note)

    table = QTableWidget(0, 4)

    table.setHorizontalHeaderLabels([
        tr("Current"),
        tr("Planned"),
        tr("Source directory"),
        tr("Status"),
    ])

    table.setEditTriggers(
        QAbstractItemView.NoEditTriggers
    )

    table.setSelectionBehavior(
        QAbstractItemView.SelectRows
    )

    table.verticalHeader().hide()

    layout.addWidget(table, 1)

    settings_name = "ExtensionCorrectionReview"

    configure_review_columns(
        table,
        settings_name,
        [260, 260, 280, 90],
        adaptive=True,
        compact_columns=(3,),
    )

    destination = DestinationControls(
        directory,
        str(Path(rows[0]["path"]).parent),
        tr("Change destination"),
        editable=False,
        parent=dialog,
    )

    layout.addSpacing(8)
    layout.addWidget(destination)

    button_row = QHBoxLayout()
    layout.addLayout(button_row)

    approved = None

    def approve():
        nonlocal approved

        if not apply_button.isEnabled():
            return

        try:
            verify_plan(plan)

        except (OSError, ValueError, RuntimeError) as exc:
            apply_button.setEnabled(False)

            QMessageBox.warning(
                dialog,
                tr("Review Changes"),
                str(exc),
            )

            return

        approved = plan
        dialog.accept()

    apply_button, _, _ = review_buttons(
        button_row,
        approve,
        dialog.reject,
        back=lambda: dialog.done(2),
    )

    def refresh():
        table.setSortingEnabled(False)

        entries = plan["entries"]

        table.setRowCount(len(entries))

        for row_number, entry in enumerate(entries):
            source = Path(entry["source"])
            target = Path(entry["target"])

            values = (
                source.name,
                target.name,
                str(source.parent),
                tr("Ready"),
            )

            tooltips = (
                str(source),
                str(target),
                str(source.parent),
                tr("Ready"),
            )

            for column, value in enumerate(values):
                item = QTableWidgetItem(value)

                item.setToolTip(tooltips[column])

                table.setItem(
                    row_number,
                    column,
                    item,
                )

        table.setSortingEnabled(True)

        summary.setText(
            str(len(entries)) + " Ready"
        )

        apply_button.setEnabled(bool(entries))

    def invalidate():
        apply_button.setEnabled(False)

    def replan(new_directory):
        nonlocal plan

        apply_button.setEnabled(False)

        try:
            replacement = build_extension_plan(
                rows,
                new_directory,
            )

        except (OSError, ValueError, RuntimeError) as exc:
            destination.feedback.setText(str(exc))

            # Do not allow an old plan to be applied while
            # the destination control displays a new path.

            return

        plan = replacement

        refresh()

    def unchanged():
        replan(destination.entry.text())

    lifecycle = DestinationReviewLifecycle(
        destination,
        dialog,
        invalidate=invalidate,
        replan=replan,
        unchanged=unchanged,
    )

    # Retain the lifecycle throughout the modal review.
    dialog._destination_lifecycle = lifecycle

    remember_dialog_size(
        dialog,
        settings_name,
        QSize(1000, 440),
    )

    dialog.finished.connect(
        lambda *_: save_review_columns(
            table,
            settings_name,
        )
    )

    refresh()

    import shiboken6

    try:
        result = dialog.exec()

        return (
            result,
            approved,
            plan["config"]["directory"],
        )

    finally:
        lifecycle.close()
        shiboken6.delete(dialog)


def run_selection(inputs):
    """Inspect the Dolphin selection and review corrections in one process."""
    from PySide6.QtCore import QThread, Signal, QSize, QTimer

    from PySide6.QtWidgets import (
        QApplication,
        QDialog,
        QVBoxLayout,
        QHBoxLayout,
        QLabel,
        QTableWidget,
        QTableWidgetItem,
        QHeaderView,
        QAbstractItemView,
        QDialogButtonBox,
        QMessageBox,
        QPushButton,
    )

    from kim_review_ui import (
        remember_dialog_size,
        configure_review_columns,
        save_review_columns,
    )

    from kim_filename_execution import run_interactive_copies

    if not inputs:
        raise ValueError(
            "Select images or a folder in Dolphin."
        )

    class Scan(QThread):
        found = Signal(object)
        failed = Signal(str)

        def __init__(self, parent=None):
            super().__init__(parent)
            self.error = ""

        def run(self):
            try:
                with inspection_context(
                    cancelled=self.isInterruptionRequested
                ):
                    for path, folder in selected_sources(inputs):
                        if self.isInterruptionRequested():
                            break

                        row = inspect_file(path)

                        if self.isInterruptionRequested():
                            break

                        if (
                            not folder
                            or row["stamp"]
                            or row["extension"] in IMAGE_SUFFIXES
                        ):
                            self.found.emit(row)

            except Exception as exc:
                self.error = str(exc)
                self.failed.emit(self.error)

    class Inspector(QDialog):
        def __init__(self):
            super().__init__()

            self.rows = []
            self.worker = None
            self.closing = False
            self.approved = None
            self.directory = ""

            self.setWindowTitle(
                tr("KIMng - Check extensions")
            )

            layout = QVBoxLayout(self)

            self.summary = QLabel(
                tr("Inspecting selected images…")
            )

            self.summary.setWordWrap(True)

            layout.addWidget(self.summary)

            self.table = QTableWidget(0, 5)

            self.table.setHorizontalHeaderLabels([
                tr("Filename"),
                tr("Detected format"),
                tr("Current extension"),
                tr("Suggested extension"),
                tr("Status"),
            ])

            self.table.setEditTriggers(
                QAbstractItemView.NoEditTriggers
            )

            self.table.setSelectionBehavior(
                QAbstractItemView.SelectRows
            )

            self.table.verticalHeader().hide()
            self.table.setSortingEnabled(False)

            layout.addWidget(self.table, 1)

            configure_review_columns(
                self.table,
                "ExtensionInspection",
                [300, 160, 120, 120, 180],
                adaptive=True,
                compact_columns=(2, 3),
            )

            self.note = QLabel(
                tr(
                    "Inspection uses file content. "
                    "Unknown formats are not necessarily corrupt."
                )
            )

            self.note.setWordWrap(True)

            layout.addWidget(self.note)

            self.buttons = QDialogButtonBox(
                QDialogButtonBox.Ok
                | QDialogButtonBox.Cancel
            )

            style_button_box(
                self.buttons,
                workflow_colors=True,
            )

            self.review = self.buttons.button(
                QDialogButtonBox.Ok
            )

            self.review.setText(
                tr("Review Changes…")
            )

            self.review.setEnabled(False)

            style_button(
                self.review,
                "apply",
                workflow_colors=True,
            )

            self.buttons.accepted.connect(
                self.open_review
            )

            self.buttons.rejected.connect(
                self.reject
            )

            layout.addWidget(self.buttons)

            remember_dialog_size(
                self,
                "ExtensionInspection",
                QSize(1000, 500),
            )

            self.finished.connect(
                lambda *_: save_review_columns(
                    self.table,
                    "ExtensionInspection",
                )
            )

            QTimer.singleShot(0, self.start_scan)

        def start_scan(self):
            self.worker = Scan(self)

            self.worker.found.connect(
                self.add_row
            )

            self.worker.failed.connect(
                self.note.setText
            )

            self.worker.finished.connect(
                self.scan_finished
            )

            self.worker.start()

        def add_row(self, row):
            self.rows.append(row)

            index = self.table.rowCount()
            self.table.insertRow(index)

            values = (
                Path(row["path"]).name,
                row["format"],
                "." + row["extension"]
                if row["extension"] else "",
                "." + row["suggested"]
                if row["suggested"] else "",
                row["status"],
            )

            for column, value in enumerate(values):
                item = QTableWidgetItem(value)

                item.setToolTip(
                    row["path"]
                    + (
                        chr(10) + row["detail"]
                        if row.get("detail") else ""
                    )
                )

                self.table.setItem(
                    index,
                    column,
                    item,
                )

        def scan_finished(self):
            worker = self.worker
            self.worker = None

            worker.wait()
            worker.deleteLater()

            if self.closing:
                super().reject()
                return

            self.table.setSortingEnabled(True)

            count = sum(
                bool(row.get("mismatch"))
                for row in self.rows
            )

            self.summary.setText(
                str(len(self.rows))
                + " inspected; "
                + str(count)
                + (" extension mismatch" if count == 1 else " extension mismatches")
            )

            self.review.setEnabled(
                count > 0 and not worker.error
            )

        def open_review(self):
            if self.worker is not None:
                return

            rows = [
                row.copy()
                for row in self.rows
                if row.get("mismatch")
            ]

            if not rows:
                return

            try:
                result, plan, directory = review_extensions(
                    self,
                    rows,
                    self.directory,
                )

            except (OSError, ValueError, RuntimeError) as exc:
                QMessageBox.warning(
                    self,
                    tr("Review Changes"),
                    str(exc),
                )

                return

            self.directory = directory

            if result == 2:
                # Back retains the existing inspector, source
                # inventory, table sorting and destination.
                return

            if result != QDialog.Accepted:
                self.reject()
                return

            self.approved = plan

            self.accept()

        def reject(self):
            if self.worker is not None:
                self.closing = True

                self.review.setEnabled(False)

                self.summary.setText(
                    tr("Cancelling inspection…")
                )

                self.worker.requestInterruption()

                return

            super().reject()

        def closeEvent(self, event):
            if self.worker is not None:
                self.reject()
                event.ignore()
                return

            event.accept()

    app = (
        QApplication.instance()
        or QApplication(sys.argv[:1])
    )

    import shiboken6

    previous_quit_policy = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)

    try:
        dialog = Inspector()
        approved = None

        try:
            if dialog.exec() == QDialog.Accepted:
                approved = dialog.approved

        finally:
            if dialog.worker is not None:
                dialog.worker.requestInterruption()
                dialog.worker.wait()

            shiboken6.delete(dialog)

        if approved is None:
            return 1

        return run_interactive_copies(approved)

    except Exception as exc:
        import traceback
        traceback.print_exc()

        QMessageBox.critical(
            None,
            tr("KIMng - Check extensions"),
            str(exc),
        )

        return 1

    finally:
        app.setQuitOnLastWindowClosed(previous_quit_policy)


def main():
    args = sys.argv[1:]

    # These two private execution helpers remain necessary
    # for the legacy Rename dispatcher.

    if args[:1] == ["--stamp"]:
        if len(args) != 2:
            raise ValueError("Invalid source stamp arguments")

        print(source_stamp(args[1]))
        return 0

    if args[:1] == ["--stage-copy"]:
        if len(args) != 4:
            raise ValueError("Invalid protected copy arguments")

        stage_copy(*args[1:])
        return 0

    if args[:1] == ["--selection"]:
        return run_selection(args[1:])

    raise ValueError(
        "Expected a selection supplied by Dolphin."
    )


if __name__ == "__main__":
    try:
        raise SystemExit(main())

    except (OSError, ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
