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
                 allow_back=False, rename_filename=None, revalidate=None):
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
    table.setAccessibleName("Reviewed video frame outputs")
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
        # Check live collisions for Ready outputs even when returning
        # to the unchanged directory.
        for record in records:
            target = record[4]
            if record[5] == "Ready" and target and os.path.lexists(target):
                destination_valid = False
                destination_controls.feedback.setText(
                    "Output path already exists. Re-review required."
                )
                update_apply()
                return False
        if revalidate is not None:
            if not revalidate():
                request_change("destination", destination)
                return None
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
    import math

    from PySide6.QtCore import QSignalBlocker
    from PySide6.QtWidgets import (
        QDoubleSpinBox,
        QHBoxLayout,
        QPushButton,
    )
    from kim_video_contactsheet import contact_time_label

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

    def _initial_timestamp(source):
        inherited = (previous or {}).get("times", {}).get(source)
        if inherited is not None:
            return inherited
        candidate = initial_at or "00:00:01"
        duration = (records.get(source, {}).get("info") or {}).get("duration")
        if duration is not None:
            try:
                if timestamp_seconds(candidate) >= float(duration):
                    # Incompatible inherited default: choose a valid initial
                    # frame without clamping explicitly entered values.
                    return "00:00:00" if float(duration) <= 1.0 else "00:00:01"
            except ValueError:
                pass
        return candidate

    times = {
        source: _initial_timestamp(source)
        for source in sources
    }

    selected = None
    approved = None

    from PySide6.QtGui import QValidator

    class TimestampSpinBox(QDoubleSpinBox):
        def textFromValue(self, value):
            timestamp = contact_time_label(value)
            if timestamp.endswith(".000"):
                return timestamp[:-4]
            return timestamp

        def valueFromText(self, text):
            try:
                return timestamp_seconds(text.strip())
            except ValueError:
                return self.value()

        def validate(self, text, pos):
            import re

            candidate = text.strip()

            try:
                value = timestamp_seconds(candidate)
            except ValueError:
                if re.fullmatch(
                    r"[0-9]*(?::[0-9]{0,2}){0,2}"
                    r"(?:\.[0-9]{0,3})?",
                    candidate,
                ):
                    return QValidator.Intermediate, text, pos

                return QValidator.Invalid, text, pos

            if self.minimum() <= value <= self.maximum():
                return QValidator.Acceptable, text, pos

            return QValidator.Intermediate, text, pos

        def fixup(self, text):
            try:
                value = timestamp_seconds(text.strip())
            except ValueError:
                value = self.value()

            value = min(
                self.maximum(),
                max(self.minimum(), value),
            )
            return self.textFromValue(value)

    timestamp_editor = TimestampSpinBox()
    timestamp_editor.setObjectName("frameTimestampEditor")
    timestamp_editor.setAccessibleName(
        "Selected video's extraction timestamp"
    )
    timestamp_editor.setDecimals(3)
    timestamp_editor.setRange(0.0, 0.0)
    timestamp_editor.setSingleStep(0.1)
    timestamp_editor.setKeyboardTracking(False)

    apply_all = None

    def maximum_timestamp(source):
        info = records.get(source, {}).get("info") or {}
        try:
            duration = float(info["duration"])
        except (KeyError, TypeError, ValueError):
            return None

        if not math.isfinite(duration) or duration <= 0:
            return None

        # The planner requires timestamp < duration.
        # Round down to the greatest permitted millisecond.
        milliseconds = math.ceil(duration * 1000) - 1
        return max(0, milliseconds) / 1000

    def sync_timestamp_editor(source):
        maximum = maximum_timestamp(source)
        blocker = QSignalBlocker(timestamp_editor)

        try:
            timestamp_editor.setEnabled(
                mode == "single"
                and maximum is not None
                and not records.get(source, {}).get("error")
            )
            timestamp_editor.setRange(0.0, maximum or 0.0)

            try:
                value = timestamp_seconds(times[source])
            except (KeyError, ValueError):
                value = 0.0

            timestamp_editor.setValue(value)

            if maximum is not None:
                times[source] = contact_time_label(
                    timestamp_editor.value()
                )
        finally:
            del blocker

    feedback = QLabel()
    feedback.setWordWrap(True)

    def _format_duration(seconds):
        total = max(0.0, float(seconds))
        hours = int(total // 3600)
        minutes = int((total % 3600) // 60)
        secs = total - hours * 3600 - minutes * 60
        return f"{hours:02d}:{minutes:02d}:{secs:06.3f}"

    def _video_timestamp_error(source, raw_ts):
        record = records.get(source, {})
        error = record.get("error")
        if error:
            return error
        try:
            value = timestamp_seconds(raw_ts)
            duration = float(record["info"]["duration"])
            if value >= duration:
                formatted = _format_duration(duration)
                return (
                    f"Timestamp {raw_ts} exceeds video duration ({formatted}). "
                    f"Valid range: 00:00:00 to less than {formatted}."
                )
        except (ValueError, KeyError, TypeError) as exc:
            return str(exc)
        return None

    selected_validation = QLabel()
    selected_validation.setWordWrap(True)

    def update_selected_validation():
        if mode != "single" or selected is None:
            selected_validation.clear()
            return
        err = _video_timestamp_error(selected, times.get(selected, ""))
        if err:
            selected_validation.setText(err)
        else:
            duration = records.get(selected, {}).get("info", {}).get("duration")
            if duration is not None:
                selected_validation.setText(
                    f"Valid range: 00:00:00 to less than {_format_duration(duration)}."
                )
            else:
                selected_validation.clear()

    def update_apply_all():
        if apply_all is None:
            return

        valid = (
            selected is not None
            and len(sources) > 1
            and timestamp_editor.isEnabled()
        )

        if valid:
            value = times[selected]
            valid = all(
                _video_timestamp_error(source, value) is None
                for source in sources
            )

        apply_all.setEnabled(valid)

        if valid:
            apply_all.setToolTip(
                "Use this timestamp for every selected video"
            )
        else:
            apply_all.setToolTip(
                "The timestamp must be valid for every selected video."
            )

    def update_readiness():
        if mode != "single":
            return

        entries = []

        for source in records:
            error = _video_timestamp_error(source, times[source])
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
        update_selected_validation()
        update_apply_all()

        review.setEnabled(ready > 0)

    def select_source(source):
        nonlocal selected
        selected = source

        if source is None:
            blocker = QSignalBlocker(timestamp_editor)
            timestamp_editor.setValue(0.0)
            timestamp_editor.setEnabled(False)
            del blocker
            update_selected_validation()
            update_apply_all()
            return

        if source not in times:
            times[source] = _initial_timestamp(source)

        sync_timestamp_editor(source)
        update_selected_validation()
        update_apply_all()

    def select_frame(source, timestamp):
        if mode != "single" or source not in records:
            return

        if _video_timestamp_error(source, timestamp):
            return

        times[source] = timestamp

        if source == selected:
            sync_timestamp_editor(source)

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
        apply_all.setVisible(len(sources) > 1)

        row.addWidget(apply_all)
        layout.addLayout(row)
        selected_validation.setObjectName("frameTimestampValidation")
        layout.addWidget(selected_validation)

        def edit_timestamp(value):
            if selected is not None:
                times[selected] = contact_time_label(value)
                update_readiness()

        def apply_timestamp_to_all():
            if selected is None:
                return

            timestamp_editor.interpretText()
            value = contact_time_label(timestamp_editor.value())

            # Validate the complete selection before changing any item.
            if any(
                _video_timestamp_error(source, value) is not None
                for source in sources
            ):
                update_apply_all()
                return

            for source in times:
                times[source] = value

            update_readiness()

        timestamp_editor.valueChanged.connect(edit_timestamp)
        apply_all.clicked.connect(apply_timestamp_to_all)

        hint = QLabel(
            "Select a preview frame to set this video's timestamp, "
            "or enter a timestamp manually (HH:MM:SS)."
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

        if mode == "single":
            timestamp_editor.interpretText()
            update_readiness()
            if not review.isEnabled():
                return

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
