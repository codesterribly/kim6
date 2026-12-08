#!/usr/bin/env python3
"""KIMng single-window settings for video contact sheets and GIFs."""
from kim_dialog_buttons import (
    style_button_box,
)

import re
import sys
from pathlib import Path

from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
)


def frame_review(records, destination, contact_config=None, *,
                 allow_back=False, rename_filename=None):
    """Mandatory review for frame, thumbnail and contact-sheet extraction."""
    import os

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QAbstractItemView,
        QFileDialog,
        QHBoxLayout,
        QHeaderView,
        QInputDialog,
        QMessageBox,
        QPushButton,
        QTableWidget,
        QTableWidgetItem,
    )

    app = QApplication.instance() or QApplication(sys.argv)
    dialog = QDialog()
    from kim_review_ui import (
        DestinationControls, review_title, review_buttons,
    )

    dialog.setWindowTitle(review_title(
        "Create Video Contact Sheet" if contact_config
        else "Video Frame Extraction"
    ))

    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(12, 10, 12, 10)
    layout.setSpacing(6)

    mode = records[0][7]
    names = {
        "single": "Extract frame at timestamp",
        "thumbnail": "Extract automatic thumbnail",
        "contact": "Create video contact sheet",
    }

    layout.addWidget(QLabel(
        f"{len(records)} selected "
        f"{'video' if len(records) == 1 else 'videos'} | "
        f"{names.get(mode, 'Extract video frames')}"
    ))

    table = QTableWidget(len(records), 7)
    table.setHorizontalHeaderLabels([
        "Source video",
        "Frame selection",
        "Output size",
        "Format",
        "Output filename",
        "Destination",
        "Status",
    ])
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.verticalHeader().setVisible(False)

    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.Interactive)

    for col, width in enumerate(
        (205, 240, 110, 70, 240, 245, 90)
    ):
        table.setColumnWidth(col, width)

    for row, record in enumerate(records):
        source, when, size, fmt, target, status, detail, _ = record

        values = (
            os.path.basename(source),
            when or "Unavailable",
            size or "Unknown",
            fmt.upper(),
            os.path.basename(target) if target else "None",
            os.path.dirname(target) if target else "None",
            status,
        )

        for col, value in enumerate(values):
            item = QTableWidgetItem(value)

            item.setToolTip(
                source if col == 0
                else when if col == 1
                else os.path.dirname(target) if col == 5 and target
                else target if col == 4
                else detail
            )

            table.setItem(row, col, item)

    visible_rows = min(len(records), 8)
    table.setFixedHeight(
        table.horizontalHeader().height()
        + sum(table.rowHeight(row) for row in range(visible_rows))
        + 2 * table.frameWidth()
        + table.horizontalScrollBar().sizeHint().height()
    )
    header.setSectionResizeMode(5, QHeaderView.Stretch)
    layout.addWidget(table)

    if rename_filename is not None:
        filename_row = QHBoxLayout()
        edit_filename = QPushButton("Edit filename…")
        edit_filename.setToolTip(
            "Change the output filename for the selected video"
        )
        filename_row.addWidget(edit_filename)
        filename_row.addStretch(1)
        layout.addLayout(filename_row)

        def edit_selected_filename():
            row = table.currentRow()

            if row < 0:
                return

            source = records[row][0]
            target = records[row][4]

            name, accepted = QInputDialog.getText(
                dialog,
                "Edit output filename",
                "Filename (blank for automatic naming):",
                text=Path(target).name if target else "",
            )

            if not accepted:
                return

            error = rename_filename(source, name)

            if error:
                QMessageBox.warning(
                    dialog,
                    "Invalid output filename",
                    error,
                )
                return

            request_change("filename", "")

        def update_filename_button():
            row = table.currentRow()

            edit_filename.setEnabled(
                row >= 0 and records[row][5] == "Ready"
            )

        edit_filename.clicked.connect(edit_selected_filename)
        table.itemSelectionChanged.connect(update_filename_button)
        update_filename_button()

    details = QLabel()
    details.setWordWrap(True)
    details.setMinimumHeight(38)
    details.setTextFormat(Qt.PlainText)
    details.setTextInteractionFlags(
        Qt.TextSelectableByMouse
    )
    layout.addWidget(details)

    def update_details():
        row = table.currentRow()
        if row >= 0:
            source, when, _, _, target, status, detail, _ = records[row]
            details.setText(
                f"Source: {source}\n"
                f"{status}: {detail}\n"
                + (f"Output: {target}" if target else "")
            )
            details.setToolTip(
                f"Frame selection: {when}"
            )

    table.itemSelectionChanged.connect(update_details)
    table.selectRow(0)
    update_details()

    contact_preview = None

    if contact_config:
        from kim_video_contactsheet import (
            ContactPreview,
        )

        config = dict(contact_config)
        contact_preview = ContactPreview(dialog)

        layout.addWidget(QLabel("Planned contact sheet"))
        layout.addWidget(contact_preview, 1)

        def update_contact_preview():
            row = table.currentRow()

            if row >= 0 and records[row][5] == "Ready":
                contact_preview.request(records[row][0], config)
            else:
                contact_preview.invalidate(
                    "Select a ready video to preview its contact sheet"
                )

        table.itemSelectionChanged.connect(update_contact_preview)
        update_contact_preview()


    ready = sum(r[5] == "Ready" for r in records)
    blocked = len(records) - ready

    summary = QLabel(
        f"{ready} ready · {blocked} blocked. "
        "Originals are not being changed."
    )
    summary.setWordWrap(True)
    layout.addWidget(summary)

    if mode == "single":
        note = QLabel(
            "Frame seeking uses the requested timestamp; "
            "the decoded frame may fall slightly after that point."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

    from PySide6.QtWidgets import QFrame

    separator = QFrame(dialog)
    separator.setFrameShape(QFrame.Shape.HLine)
    layout.addWidget(separator)

    destination_controls = DestinationControls(
        destination,
        str(Path(records[0][0]).parent),
        "Choose output directory",
        parent=dialog,
        preserve_alias=True,
    )
    layout.addWidget(destination_controls)

    destination_controls.entry.editingFinished.connect(
        destination_controls.submit
    )

    navigation = QHBoxLayout()
    outcome = None

    apply_button, buttons, back = review_buttons(
        navigation,
        dialog.accept,
        dialog.reject,
        back=(
            lambda: request_change("back", "")
        ) if allow_back else None,
    )

    layout.addLayout(navigation)

    preview_ready = contact_preview is None

    if contact_preview is not None:
        first_ready = next(
            (index for index, record in enumerate(records)
             if record[5] == "Ready"),
            -1,
        )
        if first_ready >= 0:
            table.selectRow(first_ready)

    def update_apply(*_):
        apply_button.setEnabled(
            ready > 0
            and preview_ready
            and destination_controls.entry.text() == destination
        )

    def preview_changed(value):
        nonlocal preview_ready
        preview_ready = value
        update_apply()

    if contact_preview is not None:
        contact_preview.changed.connect(preview_changed)

    destination_controls.edited.connect(update_apply)
    destination_controls.validation_failed.connect(
        lambda *_: apply_button.setEnabled(False)
    )

    update_apply()

    def request_change(kind, directory):
        nonlocal outcome
        outcome = (kind, directory)
        dialog.reject()

    def destination_submitted(directory):
        if directory == destination:
            destination_controls.set_current(directory)
            update_apply()
        else:
            request_change("destination", directory)

    destination_controls.submitted.connect(
        destination_submitted
    )

    dialog.resize(
        1130,
        min(750, 260 + 31 * visible_rows)
    )

    if contact_config:
        dialog.resize(1320, 850)

    try:
        result = dialog.exec()
        if result == QDialog.Accepted:
            return ("apply", destination)

        return outcome
    finally:
        if contact_preview is not None:
            contact_preview.shutdown()


def frame_options(mode, initial_at, initial_format, sources, *,
                  previous=None):
    """Per-video timestamps with a shared output format."""
    import os
    import re

    from PySide6.QtWidgets import (
        QApplication,
        QAbstractItemView,
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMessageBox,
        QPushButton,
        QTableWidget,
        QTableWidgetItem,
        QVBoxLayout,
    )

    if mode not in ("single", "thumbnail") or not sources:
        raise ValueError("Invalid frame options")

    app = QApplication.instance() or QApplication(sys.argv)
    dialog = QDialog()
    dialog.setWindowTitle(
        "KIMng - Extract frame options"
        if mode == "single"
        else "KIMng - Thumbnail options"
    )

    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(12, 10, 12, 10)
    layout.setSpacing(7)

    count = len(sources)

    heading = QLabel(
        f"{count} selected video(s) | "
        + (
            "Extract frame at timestamp"
            if mode == "single"
            else "Extract automatic thumbnail"
        )
    )
    layout.addWidget(heading)

    editors = []
    approved = None

    if mode == "single":
        bulk_row = QHBoxLayout()
        bulk_row.setSpacing(8)

        bulk_row.addWidget(QLabel("Set all timestamps to:"))

        bulk_time = QLineEdit(initial_at or "00:00:01")
        bulk_time.setPlaceholderText("HH:MM:SS[.sss]")
        bulk_row.addWidget(bulk_time, 1)

        apply_all = QPushButton("Apply to all")
        bulk_row.addWidget(apply_all)

        layout.addLayout(bulk_row)

        table = QTableWidget(count, 2)
        table.setHorizontalHeaderLabels([
            "Source video",
            "Extract at",
        ])
        table.verticalHeader().setVisible(False)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setColumnWidth(0, 330)
        table.setColumnWidth(1, 180)

        for index, source in enumerate(sources):
            item = QTableWidgetItem(os.path.basename(source))
            item.setToolTip(source)
            table.setItem(index, 0, item)

            editor = QLineEdit(
                (previous or {}).get("times", {}).get(
                    source, initial_at or "00:00:01"
                )
            )
            editor.setPlaceholderText("HH:MM:SS[.sss]")
            table.setCellWidget(index, 1, editor)
            editors.append(editor)

        table.setFixedHeight(
            48 + 33 * min(count, 8)
        )
        layout.addWidget(table)

        def apply_timestamp_to_all():
            value = bulk_time.text().strip()
            for editor in editors:
                editor.setText(value)

        apply_all.clicked.connect(apply_timestamp_to_all)

    else:
        note = QLabel(
            "KIMng automatically selects the midpoint "
            "of each video."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

    format_row = QHBoxLayout()
    format_row.addWidget(QLabel("Output format:"))

    output_format = QComboBox()
    output_format.addItem("PNG (lossless)", "png")
    output_format.addItem("JPEG", "jpg")
    index = output_format.findData(initial_format)
    output_format.setCurrentIndex(index if index >= 0 else 0)

    format_row.addWidget(output_format, 1)
    layout.addLayout(format_row)

    note = QLabel(
        "Original videos are never modified. "
        "Each timestamp and output destination "
        "will be checked before extraction."
    )
    note.setWordWrap(True)
    layout.addWidget(note)

    buttons = QDialogButtonBox(
        QDialogButtonBox.Ok | QDialogButtonBox.Cancel
    )
    from kim_dialog_buttons import configure_review_button

    style_button_box(buttons)
    configure_review_button(
        buttons.button(QDialogButtonBox.Ok)
    )

    pattern = (
        r"[0-9]{2,}:[0-5][0-9]:"
        r"[0-5][0-9](?:\.[0-9]{1,3})?"
    )

    def accept_options():
        nonlocal approved
        times = []

        if mode == "single":
            for row, editor in enumerate(editors):
                value = editor.text().strip()

                if re.fullmatch(pattern, value) is None:
                    QMessageBox.warning(
                        dialog,
                        "Invalid timestamp",
                        "Enter HH:MM:SS or HH:MM:SS.sss "
                        f"for {os.path.basename(sources[row])}."
                    )
                    editor.setFocus()
                    editor.selectAll()
                    return

                times.append(value)

        selected_format = output_format.currentData()

        if selected_format not in ("png", "jpg"):
            return

        approved = {
            "format": selected_format,
            "at": times[0] if times else initial_at,
            "times": dict(zip(sources, times)),
        }

        dialog.accept()

    buttons.accepted.connect(accept_options)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    dialog.resize(
        570 if mode == "single" else 480,
        min(740, 225 + (33 * min(count, 8) if mode == "single" else 0))
    )

    if dialog.exec() != QDialog.Accepted:
        return None

    return approved
