#!/usr/bin/env python3
"""KIMng single-window settings for video contact sheets and GIFs."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()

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
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)
    dialog = QDialog()
    from kim_review_ui import (
        DestinationControls, DestinationReviewLifecycle,
        review_title, review_buttons,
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

    destinations = {
        os.path.dirname(record[4])
        for record in records if record[4]
    }
    show_destination = len(destinations) > 1

    columns = [
        "Source video",
        "Time" if mode == "single" else "Frame selection",
        "Size",
        "Format",
        "Output filename",
    ]
    if show_destination:
        columns.append("Destination")
    columns.append("Status")

    table = QTableWidget(len(records), len(columns))
    table.setHorizontalHeaderLabels(columns)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.verticalHeader().setVisible(False)

    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.Interactive)

    for col, width in (
        (1, 135), (2, 105), (3, 70),
        (len(columns) - 1, 90),
    ):
        table.setColumnWidth(col, width)

    header.setSectionResizeMode(0, QHeaderView.Stretch)
    header.setSectionResizeMode(4, QHeaderView.Stretch)

    if show_destination:
        header.setSectionResizeMode(5, QHeaderView.Stretch)

    for row, record in enumerate(records):
        source, when, size, fmt, target, status, detail, _ = record

        values = [
            (os.path.basename(source), source),
            (when or "Unavailable", when or ""),
            (size or "Unknown", detail),
            (fmt.upper(), detail),
            (os.path.basename(target) if target else "No output", target or ""),
        ]

        if show_destination:
            directory = os.path.dirname(target) if target else ""
            values.append((directory or "None", directory))

        values.append((status, detail))

        for col, (value, tooltip) in enumerate(values):
            item = QTableWidgetItem(value)
            item.setToolTip(tooltip)
            table.setItem(row, col, item)

    visible_rows = min(len(records), 8)
    table.setFixedHeight(
        table.horizontalHeader().height()
        + sum(table.rowHeight(row) for row in range(visible_rows))
        + 2 * table.frameWidth()
        + table.horizontalScrollBar().sizeHint().height()
    )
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

    details_toggle = QPushButton("Show details")
    details_toggle.setObjectName("videoFrameReviewDetailsToggle")
    details_toggle.setCheckable(True)
    layout.addWidget(details_toggle, 0, Qt.AlignLeft)

    details = QLabel()
    details.setObjectName("videoFrameReviewDetails")
    details.setWordWrap(True)
    details.setTextFormat(Qt.PlainText)
    details.setTextInteractionFlags(Qt.TextSelectableByMouse)
    details.hide()
    layout.addWidget(details)

    def toggle_details(visible):
        details.setVisible(visible)
        details_toggle.setText(
            "Hide details" if visible else "Show details"
        )

    details_toggle.toggled.connect(toggle_details)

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
    contact_prefetch = None

    if contact_config:
        from kim_video_contactsheet import (
            ContactPreview,
            ContactPreviewPrefetch,
        )

        config = dict(contact_config)
        contact_preview = ContactPreview(dialog)
        contact_prefetch = ContactPreviewPrefetch(
            dialog,
            [(record[0], None) for record in records if record[5] == "Ready"],
        )

        layout.addWidget(QLabel("Planned contact sheet"))
        layout.addWidget(contact_preview, 1)

        def update_contact_preview():
            row = table.currentRow()

            if row >= 0 and records[row][5] == "Ready":
                contact_preview.request(records[row][0], config)
                contact_prefetch.update(records[row][0], config)
            else:
                contact_preview.invalidate(
                    "Select a ready video to preview its contact sheet"
                )
                contact_prefetch.update(None, {})

        # Start preview delivery after approval readiness is connected.


    ready = sum(r[5] == "Ready" for r in records)
    blocked = len(records) - ready

    counts = [
        f"{count:,} {label}"
        for count, label in ((ready, "Ready"), (blocked, "Blocked"))
        if count
    ]
    summary = QLabel(
        "; ".join(counts) + ". Originals remain unchanged."
    )
    summary.setWordWrap(True)
    layout.addWidget(summary)

    if mode == "single":
        note = QLabel(
            "The extracted frame may be slightly after the requested timestamp."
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

    def request_change(kind, directory):
        nonlocal outcome
        outcome = (kind, directory)
        dialog.reject()

    destination_valid = True

    def update_apply(*_):
        apply_button.setEnabled(
            ready > 0
            and preview_ready
            and destination_valid
            and destination_controls.entry.text() == destination
        )

    def invalidate_destination():
        nonlocal destination_valid
        destination_valid = False
        update_apply()

    def restore_destination():
        nonlocal destination_valid
        destination_valid = True
        update_apply()
        return True

    def preview_changed(value):
        nonlocal preview_ready
        preview_ready = value
        update_apply()

    def replan_destination(directory):
        if directory != destination:
            request_change("destination", directory)
            return None
        return restore_destination()

    destination_lifecycle = DestinationReviewLifecycle(
        destination_controls,
        dialog,
        invalidate=invalidate_destination,
        replan=replan_destination,
        unchanged=restore_destination,
    )
    destination_controls.entry.editingFinished.connect(
        destination_lifecycle.submit
    )

    if contact_preview is not None:
        contact_preview.changed.connect(preview_changed)
        table.itemSelectionChanged.connect(update_contact_preview)
        update_contact_preview()

    update_apply()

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
        if contact_prefetch is not None:
            contact_prefetch.shutdown()
        if contact_preview is not None:
            contact_preview.shutdown()



def frame_options(
    mode, initial_at, initial_format, sources, *,
    previous=None, inspected=None,
):
    """Shared video inventory with individual extraction timestamps."""
    from PySide6.QtWidgets import (
        QHBoxLayout,
        QPushButton,
    )

    from kim_video_process import contact_probe

    from kim_video_frames import timestamp_seconds

    from kim_video_workflow import (
        inspect_sources,
        selected_sources,
    )

    from kim_video_workflow_ui import (
        create_video_inventory,
        configure_video_dialog_geometry,
    )

    from kim_dialog_buttons import configure_review_button

    if mode not in ("single", "thumbnail") or not sources:
        raise ValueError("Invalid frame options")

    app = QApplication.instance() or QApplication(sys.argv)
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)

    if inspected is None:
        inspected = inspect_sources(
            selected_sources(sources), contact_probe
        )

    records = {
        record["source"]: record
        for record in inspected
    }

    dialog = QDialog()

    action = (
        "Extract Video Frame"
        if mode == "single"
        else "Extract Video Thumbnail"
    )

    dialog.setWindowTitle(
        f"KIMng - {action} - Settings"
    )

    layout = QVBoxLayout(dialog)

    times = {
        source: (previous or {}).get("times", {}).get(
            source, initial_at or "00:00:01"
        )
        for source in sources
    }

    selected = None
    approved = None

    timestamp_editor = QLineEdit()
    timestamp_editor.setAccessibleName(
        "Selected video's extraction timestamp"
    )
    timestamp_editor.setPlaceholderText(
        "HH:MM:SS[.sss]"
    )

    feedback = QLabel()
    feedback.setWordWrap(True)

    def update_readiness():
        if mode != "single":
            return

        entries = []

        for source, record in records.items():
            error = record.get("error")

            if not error:
                try:
                    value = timestamp_seconds(times[source])

                    if value >= record["info"]["duration"]:
                        raise ValueError(
                            "Timestamp is outside this video."
                        )
                except (ValueError, KeyError) as exc:
                    error = str(exc)

            entries.append({
                "source": source,
                "status": "error" if error else "change",
                "detail": error or times[source],
            })

        update_inventory(entries)

        ready = sum(
            entry["status"] == "change"
            for entry in entries
        )

        feedback.setText(
            f"{ready:,} ready | "
            f"{len(entries)-ready:,} blocked"
        )

        review.setEnabled(ready > 0)

    def select_source(source):
        nonlocal selected
        selected = source

        if source is None:
            timestamp_editor.clear()
            timestamp_editor.setEnabled(False)
            return

        timestamp_editor.setEnabled(mode == "single")

        timestamp_editor.setText(
            times.get(source, initial_at)
        )

    def select_frame(source, timestamp):
        if mode != "single" or source is None:
            return

        times[source] = timestamp

        if source == selected:
            timestamp_editor.setText(timestamp)

        update_readiness()

    inventory, update_inventory = create_video_inventory(
        dialog,
        inspected,
        frame_selected=(
            select_frame if mode == "single" else None
        ),
        source_changed=select_source,
        settings_key="frameInventorySplitter",
    )

    layout.addWidget(inventory, 1)

    if mode == "single":
        row = QHBoxLayout()
        row.addWidget(QLabel("Selected video timestamp:"))
        row.addWidget(timestamp_editor, 1)

        apply_all = QPushButton("Apply to all")
        apply_all.setToolTip(
            "Use this timestamp for every selected video"
        )

        row.addWidget(apply_all)
        layout.addLayout(row)

        def edit_timestamp(value):
            if selected is not None:
                times[selected] = value.strip()
                update_readiness()

        def apply_timestamp_to_all():
            value = timestamp_editor.text().strip()

            try:
                timestamp_seconds(value)
            except ValueError as exc:
                feedback.setText(str(exc))
                return

            for source in times:
                times[source] = value

            update_readiness()

        timestamp_editor.textEdited.connect(edit_timestamp)
        apply_all.clicked.connect(apply_timestamp_to_all)

        hint = QLabel(
            "Select a preview frame to set this video's timestamp, "
            "or enter a timestamp manually."
        )

    else:
        hint = QLabel(
            "Each thumbnail is extracted at the midpoint "
            "of its source video."
        )

    hint.setWordWrap(True)
    layout.addWidget(hint)

    format_row = QHBoxLayout()
    format_row.addWidget(QLabel("Output format:"))

    output_format = QComboBox()
    output_format.addItem("PNG (lossless)", "png")
    output_format.addItem("JPEG", "jpg")

    index = output_format.findData(initial_format)
    output_format.setCurrentIndex(max(0, index))

    format_row.addWidget(output_format, 1)
    layout.addLayout(format_row)

    layout.addWidget(feedback)

    note = QLabel(
        "Original videos are not modified. "
        "Exact outputs are approved in Review Changes."
    )
    note.setWordWrap(True)
    layout.addWidget(note)

    buttons = QDialogButtonBox(
        QDialogButtonBox.Ok | QDialogButtonBox.Cancel
    )

    style_button_box(buttons)

    review = buttons.button(QDialogButtonBox.Ok)
    configure_review_button(review)

    def accept_options():
        nonlocal approved

        approved = {
            "format": output_format.currentData(),
            "at": initial_at,
            "times": dict(times) if mode == "single" else {},
        }

        dialog.accept()

    buttons.accepted.connect(accept_options)
    buttons.rejected.connect(dialog.reject)

    layout.addWidget(buttons)

    if mode == "single":
        update_readiness()
    else:
        ready = sum(
            bool(record.get("info"))
            and not record.get("error")
            for record in inspected
        )

        update_inventory([
            {
                "source": record["source"],
                "status": "change" if record.get("info") else "error",
                "detail": record.get("error", "Automatic midpoint"),
            }
            for record in inspected
        ])

        review.setEnabled(ready > 0)

    available = dialog.screen().availableGeometry()

    dialog.resize(
        min(1040, available.width() * 95 // 100),
        min(720, available.height() * 95 // 100),
    )

    configure_video_dialog_geometry(
        dialog, action, "settings"
    )

    dialog.resize(
        max(
            dialog.width(),
            min(1040, available.width() * 95 // 100),
        ),
        max(
            dialog.height(),
            dialog.minimumSizeHint().height(),
        ),
    )

    if dialog.exec() != QDialog.Accepted:
        return None

    return approved
