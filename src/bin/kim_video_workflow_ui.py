"""Shared native settings and review for video derivatives."""

from pathlib import Path

from kim_destination import validate_shared_directory
from kim_translation import tr, trn


def sample_video_preview(record, columns=3, rows=2, edge=480):
    """Reuse protected contact sheet extraction without re-probing."""
    from fractions import Fraction

    from kim_video_contactsheet import contact_extract
    from kim_video_workflow import check_source

    check_source(record)

    info = dict(record["info"])

    if "video" in info:
        stream = info["video"][0]
        fps = 1.0

        for key in ("avg_frame_rate", "r_frame_rate"):
            try:
                candidate = float(
                    Fraction(stream.get(key, "0/1"))
                )
                if candidate > 0:
                    fps = candidate
                    break
            except (
                TypeError, ValueError, ZeroDivisionError
            ):
                continue

        info["fps"] = fps

    info["identity"] = list(info["identity"])

    config = {
        "range": "entire",
        "columns": columns,
        "rows": rows,
    }

    frames = contact_extract(
        record["source"],
        config,
        info,
        edge,
    )

    check_source(record)

    return frames


def create_video_inventory(
    dialog, sources, *,
    show_contact_sheet=True,
    frame_selected=None,
    source_changed=None,
    settings_key="inventorySplitter",
):
    """Shared source inventory and demand-driven contact sheet."""
    from collections import OrderedDict
    from fractions import Fraction

    from PySide6.QtCore import Qt, QTimer, QSize, QSettings
    from PySide6.QtGui import QIcon, QPixmap
    from PySide6.QtWidgets import (
        QWidget,
        QVBoxLayout,
        QHBoxLayout,
        QGridLayout,
        QSplitter,
        QLabel,
        QLineEdit,
        QTableWidget,
        QTableWidgetItem,
        QHeaderView,
        QAbstractItemView,
        QSizePolicy,
        QPushButton,
        QDialog,
        QDialogButtonBox,
    )

    from kim_review_ui import (
        InventoryThumbnailScheduler,
        ReviewPreviewTask,
    )

    from kim_video_contactsheet import contact_time_label

    records = {
        record["source"]: record
        for record in sources
    }

    settings = QSettings("KIMng", "VideoWorkflow")

    host = QWidget(dialog)
    host_layout = QVBoxLayout(host)
    host_layout.setContentsMargins(0, 0, 0, 0)

    splitter = QSplitter(Qt.Horizontal)
    splitter.setChildrenCollapsible(False)

    # Source inventory.

    inventory = QWidget()
    inventory_layout = QVBoxLayout(inventory)
    inventory_layout.setContentsMargins(0, 0, 0, 0)

    search = QLineEdit()
    search.setPlaceholderText(tr("Find a video…"))
    search.setClearButtonEnabled(True)
    search.setAccessibleName(tr("Find a video by filename"))

    inventory_layout.addWidget(search)

    table = QTableWidget(len(sources), 2)
    table.setHorizontalHeaderLabels([tr("Filename"), tr("State")])
    table.setAccessibleName(tr("Selected videos and readiness"))
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setTextElideMode(Qt.ElideMiddle)
    table.setWordWrap(False)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.setIconSize(QSize(64, 40))

    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(48)

    header = table.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.Stretch)
    header.setSectionResizeMode(1, QHeaderView.Fixed)
    header.setMinimumSectionSize(76)
    table.setColumnWidth(1, 88)

    table.setMinimumWidth(300)

    placeholder = QIcon.fromTheme("video-x-generic")
    items = {}
    statuses = {}
    searchable_names = {}

    table.setUpdatesEnabled(False)

    try:
        for row, record in enumerate(sources):
            source = record["source"]

            item = QTableWidgetItem(Path(source).name)
            item.setData(Qt.UserRole, source)
            item.setToolTip(source)
            item.setIcon(placeholder)

            state = QTableWidgetItem(
                tr("Blocked") if record.get("error") else tr("Inspected")
            )

            if record.get("error"):
                state.setToolTip(str(record["error"]))

            table.setItem(row, 0, item)
            table.setItem(row, 1, state)

            items[source] = item
            statuses[source] = state
            searchable_names[source] = Path(source).name.casefold()

    finally:
        table.setUpdatesEnabled(True)

    inventory_layout.addWidget(table, 1)

    count = QLabel(
        trn(
            "{count:,} video",
            "{count:,} videos",
            len(sources),
        ).format(count=len(sources))
    )
    inventory_layout.addWidget(count)

    splitter.addWidget(inventory)

    # Selected-video preview.

    preview = QWidget()
    preview_layout = QVBoxLayout(preview)
    preview_layout.setContentsMargins(0, 0, 0, 0)

    title = QLabel(tr("Selected video"))
    title.setTextFormat(Qt.PlainText)
    title.setWordWrap(True)

    font = title.font()
    font.setBold(True)
    title.setFont(font)

    preview_layout.addWidget(title)

    summary = QLabel()
    summary.setTextFormat(Qt.PlainText)
    summary.setWordWrap(True)
    summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
    preview_layout.addWidget(summary)

    grid = QGridLayout()
    grid.setSpacing(6)

    frame_buttons = []
    frame_labels = []

    for index in range(6):
        cell = QWidget()
        cell_layout = QVBoxLayout(cell)
        cell_layout.setContentsMargins(0, 0, 0, 0)
        cell_layout.setSpacing(2)

        button = QPushButton()
        button.setEnabled(False)
        button.setFlat(True)
        button.setMinimumSize(80, 60)
        button.setSizePolicy(
            QSizePolicy.Expanding,
            QSizePolicy.Expanding,
        )
        button.setAccessibleName(
            tr("Select preview frame {index}").format(index=index + 1)
            if frame_selected is not None
            else tr("Enlarge preview frame {index}").format(index=index + 1)
        )

        if frame_selected is not None:
            button.setToolTip(
                tr("Use this frame's timestamp for extraction")
            )

        timestamp = QLabel("")
        timestamp.setAlignment(Qt.AlignCenter)

        cell_layout.addWidget(button, 1)
        cell_layout.addWidget(timestamp)

        grid.addWidget(cell, index // 3, index % 3)

        frame_buttons.append(button)
        frame_labels.append(timestamp)

    for column in range(3):
        grid.setColumnStretch(column, 1)

    for row in range(2):
        grid.setRowStretch(row, 1)

    preview_layout.addLayout(grid, 1)

    technical = QLabel("")
    technical.setWordWrap(True)
    technical.setTextFormat(Qt.PlainText)
    technical.setTextInteractionFlags(Qt.TextSelectableByMouse)
    details_button = QPushButton(tr("Details"))
    details_button.setCheckable(True)
    details_button.setMaximumWidth(110)
    details_button.setToolTip(
        tr("Show complete video technical information")
    )

    details_row = QHBoxLayout()
    details_row.addWidget(details_button)
    details_row.addStretch(1)

    preview_layout.addLayout(details_row)
    preview_layout.addWidget(technical)

    technical.hide()

    details_button.toggled.connect(technical.setVisible)

    message = QLabel("")
    message.setWordWrap(True)
    message.setTextFormat(Qt.PlainText)
    preview_layout.addWidget(message)

    preview.setMinimumWidth(300)
    splitter.addWidget(preview)

    splitter.setStretchFactor(0, 2)
    splitter.setStretchFactor(1, 3)
    splitter.setSizes([370, 570])

    saved = settings.value(settings_key)

    if saved is not None:
        splitter.restoreState(saved)

    host_layout.addWidget(splitter, 1)

    if show_contact_sheet:
        host.setMinimumHeight(340)
    else:
        preview.hide()
        host.setMinimumHeight(180)

    # Keep only a bounded number of decoded preview frames.
    # Cache identity is bound to the existing inspected record.

    cache = OrderedDict()
    max_sheets = 4

    icons = OrderedDict()
    max_icons = 192

    state = {
        "task": None,
        "generation": 0,
        "closed": False,
        "frames": [],
        "source": None,
    }

    timer = QTimer(dialog)
    timer.setSingleShot(True)
    timer.setInterval(150)

    def selected_source():
        item = table.item(table.currentRow(), 0)

        if item is None or table.isRowHidden(item.row()):
            return None

        return item.data(Qt.UserRole)

    def update_icons():
        for index, button in enumerate(frame_buttons):
            if index >= len(state["frames"]):
                button.setIcon(QIcon())
                button.setEnabled(False)
                frame_labels[index].clear()
                continue

            timestamp, image = state["frames"][index]

            width = min(480, max(32, button.width() - 12))
            height = min(480, max(24, button.height() - 12))

            pixmap = QPixmap.fromImage(image).scaled(
                width,
                height,
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )

            button.setIcon(QIcon(pixmap))
            button.setIconSize(pixmap.size())
            button.setEnabled(True)

            frame_labels[index].setText(
                contact_time_label(timestamp)
            )

    def show_frames(frames):
        state["frames"] = frames
        update_icons()

        message.clear()
        message.hide()

        preview.setToolTip(
            tr("{technical}\n\nPreview colors are approximate.").format(
                technical=technical.text()
            )
        )

    def enlarge(index):
        if index >= len(state["frames"]):
            return

        timestamp, image = state["frames"][index]

        if frame_selected is not None:
            frame_selected(
                state["source"],
                contact_time_label(timestamp),
            )
            return

        popup = QDialog(dialog)
        popup.setWindowTitle(
            tr("KIMng - Video preview - {time}").format(
                time=contact_time_label(timestamp)
            )
        )

        layout = QVBoxLayout(popup)

        label = QLabel()
        label.setAlignment(Qt.AlignCenter)
        label.setPixmap(QPixmap.fromImage(image))
        layout.addWidget(label, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(popup.reject)
        layout.addWidget(buttons)

        popup.exec()

    for index, button in enumerate(frame_buttons):
        button.clicked.connect(
            lambda checked=False, i=index: enlarge(i)
        )

    def compact_technical_text(record):
        import re

        info = record.get("info")

        if not info:
            return tr("Inspection unavailable")

        if "video" in info:
            stream = info["video"][0]

            width = stream.get("width", "?")
            height = stream.get("height", "?")
            codec = stream.get("codec_name", tr("Unknown")).upper()

            pixel_format = stream.get("pix_fmt", "")

            match = re.fullmatch(
                r"yuvj?(420|422|444|440|411|410)p"
                r"(?:(9|10|12|14|16)(?:le|be))?",
                pixel_format,
            )

            if match:
                chroma, depth = match.groups()
                representation = tr("{depth}-bit {chroma}").format(
                    depth=depth or "8",
                    chroma=":".join(chroma),
                )
            else:
                representation = pixel_format

            try:
                fps = float(Fraction(
                    stream.get("avg_frame_rate", "0/1")
                ))
            except (
                TypeError, ValueError, ZeroDivisionError
            ):
                fps = 0

        else:
            width = info.get("display_width") or "?"
            height = info.get("display_height") or "?"
            codec = info.get("codec", tr("Unknown")).upper()
            representation = ""
            fps = info.get("fps", 0)

        parts = [
            f"{width} × {height}",
            codec,
        ]

        if representation:
            parts.append(representation)

        if fps > 0:
            parts.append(tr("{fps:.3g} fps").format(fps=fps))

        parts.append(
            format_video_duration(info["duration"])
        )

        return " · ".join(parts)

    def technical_text(record):
        info = record.get("info")

        if not info:
            return str(record.get("error", tr("Inspection unavailable.")))

        if "video" not in info:
            return tr(
                "{width} × {height} · {codec} · {fps:.2f} fps\\n"
                "Duration: {duration}"
            ).format(
                width=info.get("display_width") or "?",
                height=info.get("display_height") or "?",
                codec=info.get("codec", tr("Unknown")).upper(),
                fps=info.get("fps", 0),
                duration=format_video_duration(info["duration"]),
            )

        video = info["video"][0]

        values = [
            f"{video.get('width', '?')} × {video.get('height', '?')}",
            str(video.get("codec_name", tr("Unknown"))).upper(),
            str(video.get("pix_fmt", tr("Unknown pixel format"))),
        ]

        try:
            fps = float(Fraction(
                video.get("avg_frame_rate", "0/1")
            ))

            if fps > 0:
                values.append(tr("{fps:.2f} fps").format(fps=fps))

        except (TypeError, ValueError, ZeroDivisionError):
            pass

        duration = format_video_duration(info["duration"])
        audio_count = len(info["audio"])

        lines = [
            " · ".join(values),
            trn(
                "Duration: {duration} · {count} audio stream",
                "Duration: {duration} · {count} audio streams",
                audio_count,
            ).format(duration=duration, count=audio_count),
        ]

        color_labels = (
            ("color_primaries", tr("Color primaries")),
            ("color_transfer", tr("Transfer characteristics")),
            ("color_space", tr("Color matrix")),
            ("color_range", tr("Color range")),
            ("chroma_location", tr("Chroma location")),
        )

        for key, label in color_labels:
            value = video.get(key)

            lines.append(
                tr("{label}: {value}").format(
                    label=label,
                    value=value or tr("Unspecified"),
                )
            )

        lines.append(
            tr("Preview colors are approximate.")
        )

        return "\n".join(lines)

    def apply_thumbnail(source, item, value, error):
        if state["closed"] or error or not value:
            return True

        _, image = value[0]

        thumbnail = image.scaled(
            96, 96,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )

        icon = QIcon(QPixmap.fromImage(thumbnail))

        item.setIcon(icon)

        icons[source] = icon
        icons.move_to_end(source)

        while len(icons) > max_icons:
            old, _ = icons.popitem(last=False)
            old_item = items.get(old)

            if old_item is not None:
                old_item.setIcon(placeholder)

            scheduler.invalidate([old])

        return True

    def cached_frames(record):
        key = (record["source"], tuple(record["identity"]))
        frames = cache.get(key)
        if frames is not None:
            cache.move_to_end(key)
        return frames

    def prepare_thumbnail(source, item):
        record = records[source]
        if not record.get("info"):
            return None
        return record, cached_frames(record)

    def render_thumbnail(source, payload):
        from kim_video_workflow import check_source

        record, frames = payload
        if frames:
            check_source(record)
            return frames[:1]
        return sample_video_preview(
            record, columns=1, rows=1, edge=96
        )

    scheduler = InventoryThumbnailScheduler(
        table,
        dialog,
        render_fn=render_thumbnail,
        apply_fn=apply_thumbnail,
        prepare_fn=prepare_thumbnail,
        is_eligible_fn=lambda: (
            show_contact_sheet
            and host.isVisible()
            and not state["closed"]
            and state["task"] is None
            and not timer.isActive()
        ),
    )

    for source, item in items.items():
        scheduler.bind_item(source, item)

    def start_preview():
        if state["closed"] or state["task"] is not None:
            return

        if not scheduler.is_idle():
            timer.start(30)
            return

        source = state["source"]

        if not source:
            scheduler.resume()
            return

        record = records[source]

        if not record.get("info"):
            scheduler.resume()
            return

        generation = state["generation"]

        key = (
            source,
            tuple(record["identity"]),
        )

        if key in cache:
            from kim_video_workflow import check_source

            try:
                check_source(record)
            except (OSError, ValueError) as exc:
                cache.pop(key)
                message.show()
                message.setText(tr("Preview unavailable: {error}").format(error=exc))
            else:
                frames = cached_frames(record)
                show_frames(frames)
                if source not in icons:
                    apply_thumbnail(source, items[source], frames, None)
                    scheduler.mark_loaded(source)
            scheduler.resume()
            return

        def completed(task, frames, error, cancelled):
            if state["task"] is not task:
                return

            state["task"] = None

            if state["closed"]:
                return

            if generation != state["generation"]:
                timer.start()
                return

            if cancelled:
                scheduler.resume()
                return

            if error or not frames:
                message.show()
                message.setText(
                    tr("Preview unavailable: {error}").format(
                        error=error or tr("No decoded frames")
                    )
                )
            else:
                cache[key] = frames
                cache.move_to_end(key)

                while len(cache) > max_sheets:
                    cache.popitem(last=False)

                show_frames(frames)

                if source not in icons:
                    apply_thumbnail(
                        source,
                        items[source],
                        frames,
                        None,
                    )

                    scheduler.mark_loaded(source)

            scheduler.resume()

        task = ReviewPreviewTask(
            lambda: sample_video_preview(record),
            completed,
            dialog,
        )

        state["task"] = task
        task.start()

    timer.timeout.connect(start_preview)

    def selection_changed(*_):
        if state["closed"]:
            return

        source = selected_source()

        if source == state["source"]:
            return

        state["generation"] += 1
        state["source"] = source
        state["frames"] = []

        timer.stop()

        if not show_contact_sheet:
            if source_changed is not None:
                source_changed(source)
            return

        scheduler.suspend()

        if state["task"] is not None:
            state["task"].requestInterruption()

        update_icons()

        if not source:
            title.setText(tr("Selected video"))
            summary.clear()
            technical.clear()
            details_button.setEnabled(False)
            message.clear()
            message.hide()
        else:
            record = records[source]

            title.setText(Path(source).name)

            summary.setText(
                compact_technical_text(record)
            )

            technical.setText(technical_text(record))
            details_button.setEnabled(
                bool(record.get("info"))
            )

            title.setToolTip(
                source + "\n\n" + technical.text()
            )

            preview.setToolTip(technical.text())

            message.show()

            if record.get("info"):
                message.setText(tr("Loading…"))
            else:
                message.setText(tr("Video preview unavailable."))

        if source_changed is not None:
            source_changed(source)

        timer.start(150)

    table.currentItemChanged.connect(selection_changed)

    def filter_inventory(value):
        query = value.strip().casefold()
        visible = 0
        first = None

        for source, item in items.items():
            match = query in searchable_names[source]

            if table.isRowHidden(item.row()) == match:
                table.setRowHidden(item.row(), not match)

            if match:
                visible += 1
                if first is None:
                    first = item

        count.setText(
            trn(
                "{visible:,} of {total:,} video",
                "{visible:,} of {total:,} videos",
                len(items),
            ).format(visible=visible, total=len(items))
        )

        if selected_source() is None and first is not None:
            table.setCurrentItem(first)
            table.selectRow(first.row())

        selection_changed()
        scheduler.schedule()

    search.textChanged.connect(filter_inventory)

    def update_readiness(entries):
        for entry in entries:
            item = statuses.get(entry["source"])

            if item is None:
                continue

            status = {
                "change": tr("Ready"),
                "skip": tr("Skipped"),
                "error": tr("Blocked"),
            }.get(entry["status"], entry["status"])

            item.setText(status)
            item.setToolTip(entry.get("detail", ""))

    def shutdown(*_):
        state["closed"] = True
        timer.stop()

        if state["task"] is not None:
            state["task"].discard(wait=True)
            state["task"] = None

        scheduler.shutdown()

        settings.setValue(
            settings_key, splitter.saveState()
        )

        cache.clear()
        icons.clear()
        state["frames"] = []

    dialog.finished.connect(shutdown)

    splitter.splitterMoved.connect(
        lambda *_: (
            update_icons(),
            scheduler.schedule(),
        )
    )

    if sources:
        table.setCurrentCell(0, 0)
        table.selectRow(0)

    QTimer.singleShot(0, scheduler.schedule)

    return host, update_readiness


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
        tr("KIMng - {action} - Settings").format(action=action_name)
    )

    layout = QVBoxLayout(dialog)

    state = dict(
        config,
        destination=destination,
        filenames=dict(config.get("filenames", {})),
    )

    single = len(sources) == 1

    source_group = QGroupBox(
        tr("Source video") if single else tr("Selected videos")
    )

    source_layout = QVBoxLayout(source_group)

    inventory, update_inventory = create_video_inventory(
        dialog, sources
    )

    source_layout.addWidget(inventory, 1)
    layout.addWidget(source_group, 1)

    operation_group = QGroupBox(tr("Operation"))
    operation_layout = QFormLayout(operation_group)

    read_operation, connect_operation = populate_operation(
        operation_layout, state
    )

    layout.addWidget(operation_group)

    output_group = QGroupBox(tr("Output"))
    output_layout = QVBoxLayout(output_group)

    editor = None
    automatic = None
    feedback = QLabel()
    feedback.setWordWrap(True)

    if single:
        filename_row = QHBoxLayout()

        filename_row.addWidget(QLabel(tr("Filename:")))

        editor = QLineEdit()
        editor.setClearButtonEnabled(True)
        editor.setText(
            state["filenames"].get(sources[0]["source"], "")
        )
        filename_row.addWidget(editor, 1)

        automatic = QPushButton(tr("Reset"))

        automatic.setToolTip(
            tr("Restore the automatically generated filename")
        )

        filename_row.addWidget(automatic)

        output_layout.addLayout(filename_row)

    initial = (
        destination
        or str(Path(sources[0]["source"]).parent)
    )

    controls = DestinationControls(
        destination,
        initial,
        tr("Choose output directory"),
        editable=True,
        parent=dialog,
        preserve_alias=True,
    )

    output_layout.addWidget(controls)
    output_layout.addWidget(feedback)

    layout.addWidget(output_group)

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
                    tr("Confirm the destination directory.")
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

        update_inventory(planned)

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

            detail = entry.get("detail", "")
            feedback.setToolTip(detail)

            if entry["status"] == "change":
                if entry.get("warning"):
                    feedback.setText(entry["warning"])
                else:
                    warning = detail.find("Warning:")

                    feedback.setText(
                        detail[warning:] if warning >= 0 else ""
                    )
            else:
                feedback.setText(detail)

        else:
            counts = [tr("{count:,} ready").format(count=ready)]

            if skipped:
                counts.append(tr("{count:,} skipped").format(count=skipped))

            if blocked:
                counts.append(tr("{count:,} blocked").format(count=blocked))

            summary = " | ".join(counts)
            from kim_video_process import video_omission_warning

            omission_note = video_omission_warning(planned)
            if omission_note:
                summary += "\n" + omission_note
            feedback.setText(summary)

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

    available = dialog.screen().availableGeometry()

    preferred_width = min(
        1040, available.width() * 95 // 100
    )

    dialog.resize(
        preferred_width,
        min(
            available.height() * 95 // 100,
            max(760, dialog.sizeHint().height()),
        ),
    )

    configure_video_dialog_geometry(
        dialog, action_name, "settings"
    )

    dialog.resize(
        max(dialog.width(), preferred_width),
        max(dialog.height(), dialog.minimumSizeHint().height()),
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
        tr("KIMng - {action} - Review Changes").format(action=action_name)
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

    counts = [tr("{count:,} ready").format(count=ready)]

    if blocked:
        counts.append(tr("{count:,} blocked").format(count=blocked))

    if skipped:
        counts.append(tr("{count:,} skipped").format(count=skipped))

    layout.addWidget(QLabel(
        trn(
            "{count:,} selected video | {action} | {counts}",
            "{count:,} selected videos | {action} | {counts}",
            len(entries),
        ).format(
            count=len(entries),
            action=action_name,
            counts=" | ".join(counts),
        )
    ))

    table = QTableWidget(len(entries), len(columns))

    table.setHorizontalHeaderLabels(list(columns))
    table.setAccessibleName(tr("Reviewed video outputs"))

    table.setSelectionBehavior(
        QAbstractItemView.SelectRows
    )

    table.setSelectionMode(
        QAbstractItemView.SingleSelection
    )

    table.setEditTriggers(
        QAbstractItemView.NoEditTriggers
    )

    table.setTextElideMode(Qt.ElideMiddle)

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

    from kim_video_process import video_omission_warning

    omission_warning_text = "\\n".join(
        dict.fromkeys(
            warning
            for warning in (
                video_omission_warning(entries),
                *(
                    entry.get("warning", "")
                    for entry in entries
                    if entry.get("status") == "change"
                ),
            )
            if warning
        )
    )
    warning_banner = QLabel(omission_warning_text)
    warning_banner.setWordWrap(True)
    warning_banner.setTextFormat(Qt.PlainText)
    warning_banner.setVisible(bool(omission_warning_text))
    warning_banner.setObjectName("video_omission_warning")
    layout.addWidget(warning_banner)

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

    detail_button = QPushButton(tr("Details"))
    detail_button.setCheckable(True)
    detail_button.setChecked(False)

    details.setVisible(False)

    detail_button.toggled.connect(details.setVisible)

    detail_row = QHBoxLayout()

    edit_button = QPushButton(tr("Edit filename…"))
    reset_button = QPushButton(tr("Reset filename"))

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
        tr("Choose output directory"),
        editable=True,
        parent=dialog,
        preserve_alias=True,
    )

    layout.addWidget(destination_controls)

    layout.addWidget(QLabel(
        tr(
            "Original videos are not modified. "
            "Approved output filenames will not change."
        )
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
                dialog, tr("Invalid output filename"), str(exc)
            )
            return False

        revised = {
            row["source"]: row for row in proposed
        }

        selected = revised[source_name]

        if selected["status"] != "change":
            QMessageBox.warning(
                dialog,
                tr("Invalid output filename"),
                selected.get("detail", tr("Filename unavailable.")),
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
                    tr("Filename conflict"),
                    tr("This filename conflicts with the output for {name}").format(
                        name=Path(existing["source"]).name
                    ),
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
                tr("Edit output filename"),
                tr("Filename for {name}:").format(name=Path(entry["source"]).name),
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
            return restore_destination()

        entry = selected_entry()

        if entry is not None:
            config["selected_source"] = entry["source"]

        result["value"] = (
            "destination", directory
        )

        dialog.reject()
        return None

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
        apply.setText(tr("Close"))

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
        return valid

    def restore_destination():
        if not update_apply():
            return False
        if plan is not None:
            try:
                revised = plan(sources, config, destination)
            except (OSError, ValueError) as exc:
                destination_controls.feedback.setText(str(exc))
                apply.setEnabled(False)
                return False
            if revised is not None:
                def _key(items):
                    return [
                        (
                            item.get("source"),
                            item.get("target"),
                            item.get("status"),
                            item.get("detail"),
                        )
                        for item in items
                    ]
                if _key(revised) != _key(entries):
                    entry = selected_entry()
                    if entry is not None:
                        config["selected_source"] = entry["source"]
                    result["value"] = ("destination", destination)
                    dialog.reject()
                    return None
        return True

    from kim_review_ui import DestinationReviewLifecycle

    destination_lifecycle = DestinationReviewLifecycle(
        destination_controls,
        dialog,
        invalidate=lambda: apply.setEnabled(False),
        replan=request_change,
        unchanged=restore_destination,
    )

    destination_controls.entry.editingFinished.connect(
        destination_lifecycle.submit
    )

    update_apply()

    layout.addLayout(row)

    fit_video_review_columns(table, widths)

    available = dialog.screen().availableGeometry()

    visible_rows = min(max(len(entries), 1), 12)
    table_height = (
        header.sizeHint().height()
        + visible_rows * table.verticalHeader().defaultSectionSize()
        + table.horizontalScrollBar().sizeHint().height()
        + table.frameWidth() * 2
        + 8
    )

    table.setMinimumHeight(
        min(table_height, available.height() // 2)
    )

    preferred_width = min(
        sum(widths)
        + table.verticalScrollBar().sizeHint().width()
        + 40,
        available.width() * 95 // 100,
    )

    dialog.resize(
        preferred_width,
        min(
            available.height() * 90 // 100,
            max(
                400,
                table_height + 210,
                dialog.minimumSizeHint().height(),
            ),
        ),
    )

    configure_video_dialog_geometry(
        dialog, action_name, "reviewCompact"
    )

    dialog.resize(
        max(dialog.width(), preferred_width),
        max(dialog.height(), dialog.minimumSizeHint().height()),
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
    """Preserve readable columns and allow horizontal scrolling."""
    from PySide6.QtWidgets import QHeaderView

    header = table.horizontalHeader()

    header.setStretchLastSection(False)
    header.setSectionResizeMode(QHeaderView.Interactive)

    for column, width in enumerate(widths):
        label = table.horizontalHeaderItem(column).text()

        minimum = (
            header.fontMetrics().horizontalAdvance(label)
            + 26
        )

        table.setColumnWidth(
            column, max(minimum, width)
        )

    # Allocate surplus viewport width to path columns, not Status.
    # Operational columns retain their compact, interactive widths.
    flexible_labels = {
        "Source video",
        "Output filename",
        "Destination",
    }

    for column in range(table.columnCount()):
        item = table.horizontalHeaderItem(column)
        if item is not None and item.text() in flexible_labels:
            header.setSectionResizeMode(
                column, QHeaderView.Stretch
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

            raise ValueError(tr("Unknown review outcome."))
