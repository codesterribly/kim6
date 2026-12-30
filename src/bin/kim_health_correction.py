"""Identity-bound Image Health correction planning and review."""

import os
import stat
from pathlib import Path

from kim_annotations import identity
from kim_translation import tr
from kim_health_policy import CORRECTABLE_SUFFIXES


def source_stamp(path):
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(tr('Select an ordinary file with no symlinks or hardlink aliases'))
    return ':'.join(map(str, identity(info)))


def build_extension_plan(rows, directory=""):
    """Create an exact, collision-safe plan from inspected sources."""
    from kim_destination import (
        DestinationReservations,
        logical_absolute,
        physical_target_key,
        reserve_numbered_destination,
        target_snapshot,
        validate_shared_directory,
    )
    from kim_plan_validation import verify_plan
    from kim_process import (
        checkpoint,
        identity as reviewed_identity,
        validate_workflow_component,
    )

    directory = validate_shared_directory(
        directory, preserve_alias=True
    )

    entries = []
    identities = set()
    reserved = DestinationReservations()

    allowed = CORRECTABLE_SUFFIXES

    for row in rows:
        checkpoint()

        source = Path(logical_absolute(row["path"]))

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

        correct_suffix = "." + extension

        if (
            stem.casefold().endswith(correct_suffix.casefold())
            and len(stem) > len(correct_suffix)
        ):
            stem = stem[:-len(correct_suffix)]

        parent = Path(directory) if directory else source.parent

        def candidate_for(number):
            suffix = "" if number == 0 else "_" + str(number)

            return parent / (
                stem + suffix + "." + extension
            )

        planned_parent = physical_target_key(
            parent / (stem + "." + extension)
        )[:2]
        parent_dev, parent_ino = planned_parent

        target, _ = reserve_numbered_destination(
            candidate_for,
            lambda candidate: (parent_dev, parent_ino, candidate.name),
            reserved,
            maximum=100000,
            family=(parent_dev, parent_ino, stem, "_", "." + extension),
        )

        validate_workflow_component(target.name)

        destination = target_snapshot(target)

        if tuple(destination["parent"]) != tuple(planned_parent):
            raise ValueError(
                "Destination directory changed during planning"
            )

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

    from kim_plan_validation import verify_plan

    plan = build_extension_plan(rows, directory)

    dialog = QDialog(parent)

    dialog.setWindowTitle(
        review_title("Check image health")
    )

    layout = QVBoxLayout(dialog)

    summary = QLabel()
    layout.addWidget(summary)

    note = QLabel(
        tr("Image content will remain unchanged. Original files will be kept.")
    )

    note.setWordWrap(True)

    layout.addWidget(note)

    table = QTableWidget(0, 5)

    table.setHorizontalHeaderLabels([
        tr("Current"),
        tr("Proposed"),
        tr("Source directory"),
        tr("Action"),
        tr("Status"),
    ])

    table.setEditTriggers(
        QAbstractItemView.NoEditTriggers
    )

    table.setSelectionBehavior(
        QAbstractItemView.SelectRows
    )

    from PySide6.QtCore import Qt
    table.setTextElideMode(Qt.ElideMiddle)
    table.verticalHeader().hide()

    layout.addWidget(table, 1)

    settings_name = "ImageHealthCorrectionReviewV2"

    configure_review_columns(
        table,
        settings_name,
        [240, 240, 240, 115, 85],
        adaptive=True,
        compact_columns=(3, 4),
    )

    destination = DestinationControls(
        directory,
        str(Path(rows[0]["path"]).parent),
        tr("Change destination"),
        editable=True,
        preserve_alias=True,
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
                tr("Fix extension"),
                tr("Ready"),
            )

            tooltips = (
                str(source),
                str(target),
                str(source.parent),
                tr("Fix extension"),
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
            (
                tr("Create 1 correctly named image copy.")
                if len(entries) == 1
                else tr("Create {count:,} correctly named image copies.").format(
                    count=len(entries)
                )
            )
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

            return False

        plan = replacement

        refresh()
        return True

    def unchanged():
        return replan(destination.entry.text())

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
