"""Shared native settings and review for video derivatives."""

from pathlib import Path

from kim_destination import validate_shared_directory

def video_settings(
    sources, config, destination, *,
    action_name, plan, populate_source, populate_operation,
):
    """Common source, operation, naming and destination settings."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QDialog,
        QDialogButtonBox,
        QFormLayout,
        QGroupBox,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QPushButton,
        QVBoxLayout,
    )

    from kim_dialog_buttons import (
        style_button_box,
        configure_review_button,
    )

    from kim_review_ui import DestinationControls

    dialog = QDialog()

    dialog.setWindowTitle(
        f"KIMng - {action_name} - Settings"
    )

    layout = QVBoxLayout(dialog)

    state = dict(
        config,
        destination=destination,
        filenames=dict(config.get("filenames", {})),
    )

    single = len(sources) == 1

    source_group = QGroupBox(
        "Source video" if single else "Selected videos"
    )

    source_layout = QFormLayout(source_group)

    populate_source(source_layout, sources)

    layout.addWidget(source_group)

    operation_group = QGroupBox("Operation")
    operation_layout = QFormLayout(operation_group)

    read_operation, connect_operation = populate_operation(
        operation_layout, state
    )

    layout.addWidget(operation_group)

    output_group = QGroupBox("Output")
    output_layout = QVBoxLayout(output_group)

    editor = None
    automatic = None
    feedback = QLabel()
    feedback.setWordWrap(True)

    if single:
        filename_row = QHBoxLayout()

        filename_row.addWidget(QLabel("Filename:"))

        editor = QLineEdit()
        editor.setClearButtonEnabled(True)
        editor.setText(
            state["filenames"].get(sources[0]["source"], "")
        )
        filename_row.addWidget(editor, 1)

        automatic = QPushButton("Reset")

        automatic.setToolTip(
            "Restore the automatically generated filename"
        )

        filename_row.addWidget(automatic)

        output_layout.addLayout(filename_row)

    else:
        naming = QLabel(
            'Filenames are generated from the source names and your naming preferences. Individual filenames can be edited in Review Changes.'
        )

        naming.setWordWrap(True)
        output_layout.addWidget(naming)

    initial = (
        destination
        or str(Path(sources[0]["source"]).parent)
    )

    controls = DestinationControls(
        destination,
        initial,
        "Choose output directory",
        editable=True,
        parent=dialog,
        preserve_alias=True,
    )

    output_layout.addWidget(controls)
    output_layout.addWidget(feedback)

    layout.addWidget(output_group)

    notice = QLabel(
        "Original videos are not modified."
    )

    layout.addWidget(notice)

    buttons = QDialogButtonBox(
        QDialogButtonBox.Ok
        | QDialogButtonBox.Cancel
    )

    style_button_box(buttons)

    review = buttons.button(QDialogButtonBox.Ok)

    configure_review_button(review)

    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)

    layout.addWidget(buttons)

    def candidate_config():
        return dict(
            config,
            **read_operation(),
            filenames=dict(state["filenames"]),
        )

    def refresh(*_):
        try:
            current = validate_shared_directory(
                controls.entry.text(),
                preserve_alias=True,
            )

            if current != state["destination"]:
                raise ValueError(
                    "Confirm the destination directory."
                )

            planned = plan(
                sources,
                candidate_config(),
                current,
            )

        except (OSError, ValueError) as exc:
            feedback.setText(str(exc))
            review.setEnabled(False)
            return

        ready = sum(
            entry["status"] == "change"
            for entry in planned
        )

        skipped = sum(
            entry["status"] == "skip"
            for entry in planned
        )

        blocked = len(planned) - ready - skipped

        if single:
            entry = planned[0]
            source_name = entry["source"]

            if source_name not in state["filenames"]:
                value = (
                    Path(entry["target"]).name
                    if entry.get("target") else ""
                )

                editor.blockSignals(True)
                editor.setText(value)
                editor.blockSignals(False)

            editor.setEnabled(
                entry["status"] != "skip"
                and bool(entry.get("info"))
            )

            automatic.setEnabled(
                source_name in state["filenames"]
            )

            if (
                entry["status"] == "change"
                and config.get("mode") == "mute"
            ):
                feedback.clear()
            else:
                feedback.setText(entry.get("detail", ""))

        else:
            feedback.setText(
                f"{ready:,} ready | "
                f"{skipped:,} skipped | "
                f"{blocked:,} blocked"
            )

        review.setEnabled(
            ready > 0
            or (skipped > 0 and blocked == 0)
        )

    def change_destination(directory):
        state["destination"] = directory
        refresh()

    controls.submitted.connect(change_destination)
    controls.entry.textChanged.connect(refresh)

    if single:
        source_name = sources[0]["source"]

        def edit_filename(value):
            state["filenames"][source_name] = value
            refresh()

        def reset_filename():
            state["filenames"].pop(
                source_name, None
            )
            refresh()

        editor.textEdited.connect(edit_filename)
        automatic.clicked.connect(reset_filename)

    def operation_changed(*_):
        previous = state.get("format")
        current = read_operation().get("format")

        if previous and current and previous != current:
            for name, filename in list(state["filenames"].items()):
                if Path(filename).suffix.lower() == "." + previous:
                    state["filenames"][name] = str(
                        Path(filename).with_suffix("." + current)
                    )

            state["format"] = current

            if single and source_name in state["filenames"]:
                editor.blockSignals(True)
                editor.setText(state["filenames"][source_name])
                editor.blockSignals(False)

        refresh()

    connect_operation(operation_changed)

    refresh()

    dialog.resize(
        680, dialog.sizeHint().height()
    )

    configure_video_dialog_geometry(
        dialog, action_name, "settings"
    )

    if dialog.exec() != QDialog.Accepted:
        return None

    return candidate_config(), state["destination"]


def video_review(
    entries, config, destination, sources, *,
    action_name, columns, widths, describe, plan,
):
    """Review exact approved video derivative targets."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QAbstractItemView,
        QDialog,
        QHBoxLayout,
        QHeaderView,
        QLabel,
        QInputDialog,
        QLineEdit,
        QMessageBox,
        QPushButton,
        QTableWidget,
        QTableWidgetItem,
        QVBoxLayout,
    )
    from kim_review_ui import (
        DestinationControls,
        review_buttons,
    )

    dialog = QDialog()
    dialog.setWindowTitle(
        f"KIMng - {action_name} "
        "- Review Changes"
    )

    layout = QVBoxLayout(dialog)

    ready = sum(
        entry["status"] == "change"
        for entry in entries
    )

    blocked = sum(
        entry["status"] == "error"
        for entry in entries
    )

    skipped = sum(
        entry["status"] == "skip"
        for entry in entries
    )

    counts = [f"{ready:,} ready"]

    if blocked:
        counts.append(f"{blocked:,} blocked")

    if skipped:
        counts.append(f"{skipped:,} skipped")

    layout.addWidget(QLabel(
        (
            f"{len(entries):,} selected video"
            + ("s" if len(entries) != 1 else "")
            + " | "
        )
        + action_name
        + " | "
        + " | ".join(counts)
    ))

    table = QTableWidget(len(entries), len(columns))

    table.setHorizontalHeaderLabels(list(columns))

    table.setSelectionBehavior(
        QAbstractItemView.SelectRows
    )

    table.setSelectionMode(
        QAbstractItemView.SingleSelection
    )

    table.setEditTriggers(
        QAbstractItemView.NoEditTriggers
    )

    table.verticalHeader().setVisible(False)

    header = table.horizontalHeader()

    header.setSectionResizeMode(
        QHeaderView.Interactive
    )

    header.setStretchLastSection(True)

    for column, width in enumerate(widths):
        table.setColumnWidth(
            column,
            max(
                width,
                header.fontMetrics().horizontalAdvance(
                    columns[column]
                ) + 32,
            ),
        )

    table.setUpdatesEnabled(False)

    first_ready = None

    for row, entry in enumerate(entries):
        target = entry.get("target")
        status = entry["status"]

        if status == "change" and first_ready is None:
            first_ready = row

        values = describe(entry, config)

        assert len(values) == len(columns)

        for column, value in enumerate(values):
            item = QTableWidgetItem(value)

            item.setToolTip(
                entry["source"]
                if column == 0
                else target
                if columns[column] in (
                    "Output filename", "Destination"
                ) and target
                else entry.get("detail", "")
            )

            if columns[column] in (
                "Audio streams", "Status",
                "Frame rate", "Output size",
            ):
                item.setTextAlignment(Qt.AlignCenter)

            table.setItem(row, column, item)

    table.setUpdatesEnabled(True)

    layout.addWidget(table, 1)

    details = QLabel()
    details.setWordWrap(True)
    details.setTextInteractionFlags(
        Qt.TextSelectableByMouse
    )

    def update_details():
        row = table.currentRow()

        if row < 0:
            details.clear()
            return

        entry = entries[row]

        details.setText(
            entry["source"] + "\n"
            + entry.get("detail", "")
        )

    table.itemSelectionChanged.connect(update_details)

    detail_button = QPushButton("Details")
    detail_button.setCheckable(True)
    detail_button.setChecked(False)

    details.setVisible(False)

    detail_button.toggled.connect(details.setVisible)

    detail_row = QHBoxLayout()

    edit_button = QPushButton("Edit filename…")
    reset_button = QPushButton("Reset filename")

    detail_row.addWidget(edit_button)
    detail_row.addWidget(reset_button)
    detail_row.addWidget(detail_button)
    detail_row.addStretch(1)

    custom_names = config.get("filenames", {})

    def selected_entry():
        row = table.currentRow()

        if 0 <= row < len(entries):
            return entries[row]

        return None

    def update_filename_buttons():
        entry = selected_entry()

        custom = (
            entry is not None
            and entry["source"] in custom_names
        )

        editable = (
            entry is not None
            and (
                entry["status"] == "change"
                or (
                    entry["status"] == "error"
                    and custom
                    and bool(entry.get("info"))
                )
            )
        )

        edit_button.setEnabled(editable)
        reset_button.setEnabled(custom)

    table.itemSelectionChanged.connect(
        update_filename_buttons
    )

    update_filename_buttons()

    layout.addLayout(detail_row)
    layout.addWidget(details)

    if entries:
        selected_row = next(
            (
                index
                for index, entry in enumerate(entries)
                if entry["source"] == config.get("selected_source")
            ),
            first_ready if first_ready is not None else 0,
        )

        table.selectRow(selected_row)
        table.scrollToItem(table.item(selected_row, 0))
        update_details()
        update_filename_buttons()

    initial = (
        destination
        or str(Path(entries[0]["source"]).parent)
    )

    destination_controls = DestinationControls(
        destination,
        initial,
        "Choose output directory",
        editable=True,
        parent=dialog,
        preserve_alias=True,
    )

    layout.addWidget(destination_controls)

    layout.addWidget(QLabel(
        "Original videos are not modified. "
        "Approved output filenames will not change."
    ))

    result = {"value": None}

    def submit_filename(candidate):
        entry = selected_entry()

        if entry is None:
            return False

        source_name = entry["source"]
        filenames = dict(custom_names)

        if candidate is None:
            filenames.pop(source_name, None)
        else:
            filenames[source_name] = candidate

        try:
            proposed = plan(
                sources,
                dict(config, filenames=filenames),
                destination,
            )
        except (OSError, ValueError) as exc:
            QMessageBox.warning(
                dialog, "Invalid output filename", str(exc)
            )
            return False

        revised = {
            row["source"]: row for row in proposed
        }

        selected = revised[source_name]

        if selected["status"] != "change":
            QMessageBox.warning(
                dialog,
                "Invalid output filename",
                selected.get("detail", "Filename unavailable."),
            )
            return False

        for existing in entries:
            other = revised[existing["source"]]

            if (
                existing["status"] == "change"
                and other["status"] != "change"
            ):
                QMessageBox.warning(
                    dialog,
                    "Filename conflict",
                    "This filename conflicts with the output for "
                    + Path(existing["source"]).name,
                )
                return False

        config["selected_source"] = source_name
        result["value"] = ("filenames", filenames)
        dialog.reject()
        return True

    def edit_filename():
        entry = selected_entry()

        if entry is None:
            return

        initial = custom_names.get(
            entry["source"],
            Path(entry["target"]).name
                if entry.get("target") else "",
        )

        while True:
            value, accepted = QInputDialog.getText(
                dialog,
                "Edit output filename",
                "Filename for "
                + Path(entry["source"]).name + ":",
                QLineEdit.Normal,
                initial,
            )

            if not accepted:
                return

            if submit_filename(value):
                return

            initial = value

    def reset_filename():
        submit_filename(None)

    edit_button.clicked.connect(edit_filename)
    reset_button.clicked.connect(reset_filename)

    def request_change(directory):
        if directory == destination:
            return

        entry = selected_entry()

        if entry is not None:
            config["selected_source"] = entry["source"]

        result["value"] = (
            "destination", directory
        )

        dialog.reject()

    destination_controls.submitted.connect(
        request_change
    )

    row = QHBoxLayout()

    def approve():
        result["value"] = ("apply", None)
        dialog.accept()

    def go_back():
        result["value"] = ("back", None)
        dialog.reject()

    apply, _, _ = review_buttons(
        row,
        approve,
        dialog.reject,
        back=go_back,
    )

    # Deliberate no-op selections can be acknowledged
    # without creating an output.
    noop = ready == 0 and skipped > 0 and blocked == 0

    if noop:
        apply.setText("Close")

    def update_apply(*_):
        try:
            valid = (
                validate_shared_directory(
                    destination_controls.entry.text(),
                    preserve_alias=True,
                ) == destination
            )
        except (OSError, ValueError):
            valid = False

        apply.setEnabled(
            (ready > 0 or noop) and valid
        )

    destination_controls.entry.textChanged.connect(
        update_apply
    )

    update_apply()

    layout.addLayout(row)

    dialog.resize(
        1180,
        min(720, 310 + 31 * min(len(entries), 12)),
    )

    fit_video_review_columns(table, widths)

    configure_video_dialog_geometry(
        dialog, action_name, "review"
    )

    dialog.exec()

    return result["value"]

def format_video_duration(seconds):
    """Format media duration consistently, including long recordings."""
    total = max(0, int(round(float(seconds))))
    hours, remainder = divmod(total, 3600)
    minutes, seconds = divmod(remainder, 60)

    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def configure_video_dialog_geometry(dialog, action, role):
    """Persist dialog sizes using the established Qt settings store."""
    from PySide6.QtCore import QSettings, QSize
    from PySide6.QtWidgets import QApplication

    settings = QSettings("KIMng", "VideoWorkflow")

    key = f"geometry/{action}/{role}"

    saved = settings.value(key)

    if isinstance(saved, QSize) and saved.isValid():
        screen = dialog.screen() or QApplication.primaryScreen()

        if screen is not None:
            available = screen.availableGeometry().size()

            saved = QSize(
                min(saved.width(), available.width()),
                min(saved.height(), available.height()),
            )

        dialog.resize(saved)

    dialog.finished.connect(
        lambda _: settings.setValue(key, dialog.size())
    )


def fit_video_review_columns(table, widths):
    """Keep narrow status columns visible without hiding filenames."""
    from PySide6.QtWidgets import QHeaderView

    header = table.horizontalHeader()

    header.setStretchLastSection(False)

    columns = table.columnCount()

    flexible = {
        column
        for column in range(columns)
        if table.horizontalHeaderItem(column).text() in (
            "Source video",
            "Output filename",
            "Destination",
        )
    }

    for column in range(columns):
        label = table.horizontalHeaderItem(column).text()

        minimum = (
            header.fontMetrics().horizontalAdvance(label)
            + 26
        )

        if column in flexible:
            header.setSectionResizeMode(
                column, QHeaderView.Stretch
            )
        else:
            header.setSectionResizeMode(
                column, QHeaderView.Interactive
            )

            table.setColumnWidth(
                column, max(minimum, widths[column])
            )


def run_video_settings_review(
    inspected, config, destination, graphical, *,
    action_name, plan, populate_source,
    populate_operation, columns, widths,
    describe, render,
):
    """Run the common reviewed video derivative lifecycle."""
    from kim_video_workflow import run_batch

    while True:
        if graphical:
            settings = video_settings(
                inspected, config, destination,
                action_name=action_name,
                plan=plan,
                populate_source=populate_source,
                populate_operation=populate_operation,
            )

            if settings is None:
                return 130

            config, destination = settings

        while True:
            entries = plan(
                inspected,
                config,
                destination,
            )

            if not graphical:
                return run_batch(
                    entries, config, False,
                    action=action_name,
                    render=render,
                )

            decision = video_review(
                entries, config, destination, inspected,
                action_name=action_name,
                columns=columns,
                widths=widths,
                describe=describe,
                plan=plan,
            )

            if decision is None:
                return 130

            action, value = decision

            if action == "destination":
                destination = value
                continue

            if action == "filenames":
                config["filenames"] = value
                continue

            if action == "back":
                break

            if action == "apply":
                return run_batch(
                    entries, config, True,
                    action=action_name,
                    render=render,
                )

            raise ValueError("Unknown review outcome.")
