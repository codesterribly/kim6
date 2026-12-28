"""Native KDE review and create-only copying of an explicit Live Photo pair."""
from __future__ import annotations

import os
from pathlib import Path
import sys

from PySide6.QtCore import QThread, Qt
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QMessageBox, QVBoxLayout,
)

from kim_diagnostics import require_action_dependencies
from kim_job import create_job_progress_dialog, run_progress_worker
from kim_live_photo_plan import build_live_photo_plan
from kim_live_photo_publication import publish_live_photo_pair
from kim_process import ProcessCancelled, inspection_context
from kim_review_ui import (
    DestinationControls, ReviewPreparationWorker, exact_field, review_buttons, review_title, set_exact,
)
from kim_translation import tr


def _selection(arguments):
    paths = tuple(Path(os.path.abspath(path)) for path in arguments)
    stills = [path for path in paths if path.suffix.casefold() in (".jpg", ".jpeg", ".heic")]
    movies = [path for path in paths if path.suffix.casefold() == ".mov"]
    if len(paths) != 2 or len(stills) != 1 or len(movies) != 1:
        raise ValueError(tr("Select exactly one JPEG or HEIC still and its MOV companion."))
    return stills[0], movies[0]


def _destinations(action, still, movie):
    dialog = QDialog()
    dialog.setWindowTitle(tr("KIMng – {action} – Settings").format(action=action))
    layout = QVBoxLayout(dialog)
    set_exact(exact_field(layout, tr("Still source")), str(still))
    set_exact(exact_field(layout, tr("MOV source")), str(movie))

    controls = DestinationControls(
        "", str(still.parent), tr("Choose the Live Photo output directory"),
        parent=dialog, preserve_alias=True,
    )
    layout.addWidget(controls)
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    box.button(QDialogButtonBox.Ok).setText(tr("Review Changes…"))
    box.rejected.connect(dialog.reject)
    layout.addWidget(box)

    directory = None

    def ready(value):
        nonlocal directory
        directory = value
        controls.set_current(value)

    def advance():
        nonlocal directory
        directory = None
        controls.submit()
        if directory is not None:
            dialog.accept()

    controls.submitted.connect(ready)
    box.accepted.connect(advance)
    dialog.resize(620, dialog.sizeHint().height())
    if dialog.exec() != QDialog.Accepted:
        return None

    stem = still.stem + "-live-photo"
    return tuple((Path(directory) if directory else source.parent) / (stem + source.suffix)
                 for source in (still, movie))


def _approve(action, plan):
    dialog = QDialog()
    dialog.setWindowTitle(review_title(action))
    layout = QVBoxLayout(dialog)
    status = QLabel(tr("Verified pair · 2 resources · matching embedded identifiers"))
    layout.addWidget(status)
    set_exact(exact_field(layout, tr("Association identifier")), plan.association.still.identifier)
    for output, source_label, target_label in zip(
        plan.outputs,
        (tr("Still source"), tr("MOV source")),
        (tr("Exact still output"), tr("Exact MOV output")),
    ):
        set_exact(exact_field(layout, source_label), output.resource.path)
        set_exact(exact_field(layout, target_label), output.target)

    notice = QLabel(tr(
        "Create two byte-for-byte copies. Each file is published separately. "
        "If publication stops after the first file, that file may remain."
    ))
    notice.setWordWrap(True)
    layout.addWidget(notice)
    row = QHBoxLayout()
    review_buttons(row, dialog.accept, dialog.reject)
    layout.addLayout(row)
    dialog.resize(680, dialog.sizeHint().height())
    return dialog.exec() == QDialog.Accepted


class PublicationWorker(QThread):
    """Deliver the publication result even when cancellation leaves visible output."""

    def __init__(self, approved_plan):
        super().__init__()
        self.approved_plan = approved_plan
        self.result = None
        self.error = None

    def run(self):
        try:
            with inspection_context(cancelled=self.isInterruptionRequested):
                self.result = publish_live_photo_pair(self.approved_plan, publication_authorized=True)
        except Exception as error:
            self.error = error


def _message(action, icon, heading, details=""):
    box = QMessageBox(icon, f"KIMng – {action}", heading)
    box.setTextFormat(Qt.PlainText)
    box.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
    box.setInformativeText(details)
    box.exec()


def _show_publication(action, plan, result):
    states = {
        "present": tr("Published"),
        "changed": tr("Published file has since changed"),
        "missing": tr("Published name is now missing"),
        "replaced": tr("Published name now refers to another file"),
        "unknown": tr("Could not verify the published file"),
    }
    publications = {record.target: record for record in result.publications}
    rows = []
    for output in plan.outputs:
        record = publications.get(output.target)
        status = states[record.state] if record else tr("No publication recorded")
        if record and not record.destination_bound:
            status += " · " + tr("Reviewed directory no longer resolves to the bound directory")
        rows.append(tr("{status} — {path}").format(status=status, path=output.target))
    if result.error:
        rows.append(result.error)
    rows.extend(result.warnings)

    if result.status == "partial":
        heading = (tr("Live Photo publication stopped after cancellation.")
                   if result.cancelled else tr("Live Photo publication was incomplete."))
    elif result.warnings:
        heading = tr("Both Live Photo files were published with a warning.")
    else:
        heading = tr("Both Live Photo files were published.")
    icon = QMessageBox.Warning if result.status == "partial" or result.warnings else QMessageBox.Information
    _message(action, icon, heading, "\n\n".join(rows))


def main(arguments=None):
    args = list(sys.argv[1:] if arguments is None else arguments)
    if args[:1] == ["--"]:
        args.pop(0)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    action = tr("Copy Live Photo Pair")
    try:
        still, movie = _selection(args)
        require_action_dependencies(("exiftool", "ffmpeg", "ffprobe"))
        targets = _destinations(action, still, movie)
        if targets is None:
            return 0

        preparation = ReviewPreparationWorker(None, lambda _emit: build_live_photo_plan(
            still, (movie,), still_target=targets[0], movie_target=targets[1],
        ))
        progress = create_job_progress_dialog(tr("Checking the still and MOV association…"), tr("Cancel"), 0, 0)
        run_progress_worker(progress, preparation)
        if preparation.was_cancelled:
            return 0
        if preparation.error is not None:
            raise preparation.error
        plan = preparation.result
        if not _approve(action, plan):
            return 0

        publication = PublicationWorker(plan)
        progress = create_job_progress_dialog(tr("Copying and verifying the Live Photo pair…"), tr("Cancel"), 0, 0)
        run_progress_worker(progress, publication)
        if publication.error is not None:
            raise publication.error
        result = publication.result
        _show_publication(action, plan, result)
        return 0 if result.status == "complete" else 1
    except ProcessCancelled:
        _message(action, QMessageBox.Information, tr("Live Photo publication cancelled before any file was published."))
        return 0
    except (ValueError, RuntimeError, OSError) as error:
        _message(action, QMessageBox.Warning, tr("The Live Photo pair could not be copied."), str(error))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
