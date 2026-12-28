"""Model-backed Rotate, Flip and Flop settings inventory."""
from collections import Counter, OrderedDict
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import (
    QAbstractTableModel, QEvent, QModelIndex, QObject, QRect, QSize, Qt, QTimer,
)
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QTransform
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QMenu, QPushButton, QStyle, QStyledItemDelegate,
    QStyleOptionButton, QTableView, QVBoxLayout,
)


def transform_command(action):
    """Map a canonical dialog action to (operation, argument)."""
    if action in ("flip", "flop"):
        return "-" + action, ""
    if action == "EXIF":
        return "-auto-orient", ""
    return "-rotate", action


class TransformInventoryModel(QAbstractTableModel):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.owner.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 5

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return ("Original", "Filename", "Action", "Planned", "Status")[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self.owner.rows[index.row()]
        if role == Qt.ToolTipRole:
            return "\n".join(filter(None, (
                row["path"], row.get("method_summary"),
                row.get("method_reason"), row.get("error"),
            )))
        if role == Qt.AccessibleTextRole:
            if index.column() == 2:
                return self.owner.action_label(row)
            return None
        if role != Qt.DisplayRole:
            return None
        if index.column() == 1:
            return Path(row["path"]).name
        if index.column() == 4:
            return row["state"].capitalize()
        return None

    def changed(self, first, last=None):
        if not self.owner.rows:
            return
        if last is None:
            last = first
        self.dataChanged.emit(self.index(first, 0), self.index(last, 4))


def inspect_transform_inventory(path, action, dimensions):
    from kim_process import identity, checkpoint
    from kim_jpeg_lossless import plan_lossless_transform

    checkpoint()
    token = tuple(identity(path))
    data = {"stamp": list(token)}
    observation = {}
    data["orig_dims"] = dimensions(path, observation_row=observation)
    data.update(observation)
    checkpoint()

    operation, argument = transform_command(action)
    plan = plan_lossless_transform(path, operation, argument)

    checkpoint()
    if tuple(identity(path)) != token:
        raise ValueError("Image changed during inspection")

    data["loss_plan"] = plan
    data["loss_plan_key"] = (token, action)
    return data


class VirtualTransformSettings:
    """Shared settings UI. Each row contains data, never a QWidget."""

    def _init_virtual_settings(self, files, preset, *, destination,
                               naming, candidates=None):
        from kim_transform import load_transform_affixes
        from kim_settings_file import read_workflow_planning_preferences
        from kim_review_ui import DestinationControls, remember_dialog_size
        from kim_dialog_buttons import style_button_box

        self.preset = preset
        self.candidates = dict(candidates or {})
        self.naming = dict(load_transform_affixes() if naming is None else naming)
        self.collision_policy = read_workflow_planning_preferences()["collision_policy"]
        self.rows = []
        self.counts = Counter()
        self.queue = OrderedDict()
        self.tasks = {}
        self.closing = False
        self.syncing = False
        self.setWindowTitle("KIMng - Rotate, Flip and Flop")
        self.resize(1120, 720)

        for path in files:
            row = {
                "path": str(path), "mode": preset, "custom_angle": 90.0,
                "generation": 0, "state": "pending", "method": "blocked",
                "method_summary": "", "method_reason": "", "error": None,
                "source": None, "output_image": None, "orig_dims": None,
                "stamp": None, "loss_plan": None, "loss_plan_key": None,
            }
            index = len(self.rows)
            self.rows.append(row)
            if self.action(row) == "SKIP":
                row.update(state="skipped", method="reencode")
            else:
                self.queue[index] = 0
            self.counts[row["state"]] += 1

        outer = QVBoxLayout(self)
        outer.addWidget(QLabel(f"{len(self.rows)} selected image(s)"))
        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("Apply to all:"))
        for choice in self.CHOICES:
            caption, mode = choice[:2]
            if mode in ("flip", "SKIP"):
                separator = QFrame(self)
                separator.setFrameShape(QFrame.VLine)
                separator.setFrameShadow(QFrame.Sunken)
                toolbar.addWidget(separator)
            tooltip = choice[2] if len(choice) > 2 else caption
            button = QPushButton(caption)
            button.setToolTip(tooltip)
            button.setAccessibleName(tooltip)
            button.setIcon(transform_choice_icon(mode))
            button.clicked.connect(lambda _checked=False, m=mode: self._apply_all_clicked(m))
            toolbar.addWidget(button)
        toolbar.addStretch()
        outer.addLayout(toolbar)

        self.table = TransformTableView(self)
        self.model = TransformInventoryModel(self)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.table.verticalHeader().setDefaultSectionSize(184)

        self.row_previews = TransformRowPreviews(self)
        self.row_delegate = TransformRowDelegate(self)
        self.table.setItemDelegate(self.row_delegate)

        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        for column in (0, 3):
            header.setSectionResizeMode(column, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        for column in (2, 4):
            header.setSectionResizeMode(column, QHeaderView.Fixed)

        self.table.setColumnWidth(1, 240)
        self.table.setColumnWidth(2, self.row_delegate.action_width() + 4)
        self.table.setColumnWidth(4, 95)
        # Keep each preview beside its action controls.
        header.moveSection(header.visualIndex(1), 0)
        self.setMinimumWidth(860)
        outer.addWidget(self.table, 1)
        self.status = QLabel(self)
        outer.addWidget(self.status)

        initial_folder = str(Path(files[0]).parent) if files else ""
        self.destination_controls = DestinationControls(
            destination, initial_folder, self.destination_chooser_title,
            editable=True, parent=self, preserve_alias=True, allow_beside=True,
        )
        self.destination_entry = self.destination_controls.entry
        self.browse_button = self.destination_controls.choose
        self.beside_button = self.destination_controls.beside
        self.destination_label = self.destination_controls.feedback
        outer.addWidget(self.destination_controls)
        self.destination_error = QLabel(self)
        self.destination_error.setWordWrap(True)
        outer.addWidget(self.destination_error)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.apply = buttons.button(QDialogButtonBox.Ok)
        self.apply.setText("Review Changes…")
        style_button_box(buttons, workflow_colors=True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._pump)
        self.table.selectionModel().currentChanged.connect(self._selected)
        self.destination_entry.textChanged.connect(self.update_output_controls)
        self.finished.connect(self._finished)

        remember_dialog_size(self, "TransformInventoryLayoutV1", QSize(1120, 720))
        self.update_output_controls()
        if self.rows:
            self.table.selectRow(0)
        self.timer.start(0)

    def _apply_all_clicked(self, mode):
        if mode == "custom":
            default_angle = self.rows[0]["custom_angle"] if self.rows else 90.0
            value, ok = QInputDialog.getDouble(
                self, "Custom rotation", "Angle in degrees",
                default_angle, -360, 360, 3,
            )
            if not ok:
                return
            self.set_all(mode, custom=value)
        else:
            self.set_all(mode)

    def action(self, row):
        mode = row["mode"]
        if mode in ("SKIP", "EXIF", "flip", "flop"):
            return mode
        value = f'{row["custom_angle"]:g}' if mode == "custom" else mode
        if float(value) % 360 == 0:
            return "SKIP"
        return value

    def action_label(self, row):
        return self._describe_action(row["mode"], self.action(row))

    def _set_state(self, row, state):
        self.counts[row["state"]] -= 1
        row["state"] = state
        self.counts[state] += 1

    def _change(self, index, mode, custom=None):
        row = self.rows[index]
        if custom is not None:
            row["custom_angle"] = custom
        if row["mode"] == mode and custom is None and row["state"] != "blocked":
            return False

        row["mode"] = mode
        row["generation"] += 1
        row.update(loss_plan=None, loss_plan_key=None, error=None,
                   method_reason="", method_summary="")
        self.queue.pop(index, None)

        if self.action(row) == "SKIP":
            row["method"] = "reencode"
            self._set_state(row, "skipped")
        else:
            row["method"] = "blocked"
            self._set_state(row, "pending")
            self.queue[index] = row["generation"]

        for task, (i, _generation) in tuple(self.tasks.items()):
            if i == index:
                task.requestInterruption()
        return True

    def set_all(self, mode, custom=None):
        for index in range(len(self.rows)):
            self._change(index, mode, custom)
        if self.rows:
            self.model.changed(0, len(self.rows) - 1)
        self._selected()
        self.update_state()
        self.timer.start(0)

    def set_row_action(self, index, mode, custom=None):
        self._change(index, mode, custom)
        self.model.changed(index)
        self.update_state()
        self.timer.start(0)
        self.row_previews.schedule()

    def _selected(self, *_):
        index = self.table.currentIndex().row()
        if index in self.queue:
            self.queue.move_to_end(index, last=False)
        self.row_previews.schedule()

    def _pump(self):
        from kim_review_ui import ReviewPreviewTask

        if self.closing:
            return

        while self.queue and len(self.tasks) < 3:
            index, generation = self.queue.popitem(last=False)
            row = self.rows[index]
            if row["generation"] != generation or row["state"] != "pending":
                continue

            path, action = row["path"], self.action(row)
            dimensions = self._read_image_dimensions
            task = ReviewPreviewTask(
                lambda p=path, a=action, d=dimensions:
                    inspect_transform_inventory(p, a, d),
                self._completed, self,
            )
            self.tasks[task] = (index, generation)
            task.start()

        self.update_state()

    def _completed(self, task, value, error, cancelled):
        from kim_process import identity

        item = self.tasks.pop(task, None)
        if item is None or self.closing:
            return

        index, generation = item
        row = self.rows[index]

        if generation == row["generation"]:
            try:
                if cancelled or error or value is None:
                    raise ValueError(error or "Inspection cancelled")
                if identity(row["path"]) != value["stamp"]:
                    raise ValueError("Image changed during inspection")

                row.update(value)
                plan = row["loss_plan"]
                row.update(method=plan.method, method_summary=plan.summary,
                           method_reason=plan.reason)

                if plan.method == "blocked" or plan.preservation_class == "Blocked":
                    self._set_state(row, "blocked")
                else:
                    self._set_state(row, "ready")
            except Exception as exc:
                row.update(method="blocked", error=str(exc),
                           method_reason=str(exc), loss_plan=None, loss_plan_key=None)
                self._set_state(row, "blocked")

            self.model.changed(index)
            if self.table.currentIndex().row() == index:
                self._selected()

        self.timer.start(0)
        self.update_state()

    def update_state(self):
        if not hasattr(self, "apply"):
            return

        _, error = self.validate_destination()
        pending = self.counts["pending"]
        self.apply.setEnabled(not pending and not self.tasks and
                              self.counts["ready"] > 0 and error is None)
        self.status.setText(
            f'{self.counts["ready"]} Ready · {self.counts["skipped"]} Skipped · '
            f'{self.counts["blocked"]} Blocked · {pending} Inspecting'
        )

    def _validate_inventory_sources(self):
        from kim_process import identity

        changed = False
        for index, row in enumerate(self.rows):
            if row["state"] != "ready":
                continue
            try:
                if identity(row["path"]) != row["stamp"]:
                    raise ValueError("Image changed since inspection")
            except Exception as exc:
                row.update(method="blocked", error=str(exc), method_reason=str(exc),
                           loss_plan=None, loss_plan_key=None)
                self._set_state(row, "blocked")
                self.model.changed(index)
                changed = True

        if changed:
            self._selected()
        self.update_state()
        return not changed and self.apply.isEnabled()

    def _finished(self, result):
        self.timer.stop()
        self.row_previews.shutdown()
        if result != QDialog.DialogCode.Accepted:
            self.closing = True
            for task in tuple(self.tasks):
                task.discard(wait=True)
            self.tasks.clear()
            self.queue.clear()

    def showEvent(self, event):
        super().showEvent(event)
        if hasattr(self, "row_previews"):
            self.row_previews.resume()


def render_transform_row(path, stamp, action, blocked, original=None):
    from kim_photo_selection import read_thumbnail
    from kim_process import identity, checkpoint

    checkpoint()
    expected = tuple(stamp) if stamp else tuple(identity(path))

    if original is None:
        original, token = read_thumbnail(
            path, QSize(184, 168),
            auto_orient=False, allow_upscale=False,
        )
        if tuple(token) != expected or original.isNull():
            raise ValueError("Image changed or preview unavailable")
    elif tuple(identity(path)) != expected:
        raise ValueError("Image changed before reusing preview")

    checkpoint()
    planned = None

    if not blocked:
        if action == "SKIP":
            planned = original
        elif action == "EXIF":
            planned, token = read_thumbnail(
                path, QSize(184, 168),
                auto_orient=True, allow_upscale=False,
            )
            if tuple(token) != expected:
                raise ValueError("Image changed during preview")
        elif action in ("flip", "flop"):
            planned = original.mirrored(
                action == "flop", action == "flip"
            )
        else:
            planned = original.transformed(
                QTransform().rotate(float(action)),
                Qt.SmoothTransformation,
            )

    checkpoint()
    if tuple(identity(path)) != expected:
        raise ValueError("Image changed during preview")

    return original, planned


class TransformRowPreviews(QObject):
    """Bounded previews for visible rows and their immediate neighbors."""

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.table = owner.table
        self.cache = OrderedDict()
        self.tasks = {}
        self.closed = False

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.load)

        self.table.verticalScrollBar().valueChanged.connect(self.schedule)
        self.table.viewport().installEventFilter(self)
        owner.model.dataChanged.connect(self.schedule)

    def key(self, row):
        if row["state"] == "pending":
            return None
        return (
            row["path"],
            tuple(row["stamp"] or ()),
            self.owner.action(row),
            row["state"] == "blocked",
        )

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Resize, QEvent.Show):
            self.schedule()
        return super().eventFilter(watched, event)

    def schedule(self, *_):
        if not self.closed and not self.timer.isActive():
            self.timer.start(30)

    def visible(self):
        if not self.table.isVisible() or not self.owner.rows:
            return range(0)

        first = self.table.rowAt(0)
        if first < 0:
            return range(0)

        height = max(1, self.table.rowHeight(first))
        count = self.table.viewport().height() // height + 3
        return range(
            max(0, first - 1),
            min(len(self.owner.rows), first + count),
        )

    def load(self):
        from kim_review_ui import ReviewPreviewTask

        if self.closed:
            return

        wanted = {}
        for index in self.visible():
            key = self.key(self.owner.rows[index])
            if key is not None:
                wanted[key] = index

        for task, key in tuple(self.tasks.items()):
            if key not in wanted:
                task.requestInterruption()

        running = set(self.tasks.values())

        for key in wanted:
            if len(self.tasks) >= 3:
                break
            if key in self.cache or key in running:
                continue

            path, stamp, action, blocked = key
            original = None
            if stamp:
                # The source thumbnail is independent of the requested
                # action and belongs to the same bounded preview cache.
                for previous in reversed(self.cache):
                    if previous[:2] == key[:2]:
                        original = self.cache[previous][0]
                        if original is not None and not original.isNull():
                            break
                        original = None
            task = ReviewPreviewTask(
                lambda p=path, s=stamp, a=action, b=blocked, o=original:
                    render_transform_row(p, s, a, b, o),
                self.completed,
                self,
            )
            self.tasks[task] = key
            task.start()

    def completed(self, task, value, error, cancelled):
        from kim_image_cache import remember_bounded

        key = self.tasks.pop(task, None)
        if key is None or self.closed:
            return

        if not cancelled:
            pair = value if value is not None and not error else (None, None)
            remember_bounded(
                self.cache, key, pair,
                measure=lambda images: sum(
                    image.sizeInBytes()
                    for image in images if image is not None
                ),
                maximum_bytes=32 * 1024 * 1024,
                maximum_entries=256,
            )
            self.table.viewport().update()

        self.schedule()

    def shutdown(self):
        self.closed = True
        self.timer.stop()
        for task in tuple(self.tasks):
            task.discard(wait=True)
        self.tasks.clear()

    def resume(self):
        self.closed = False
        self.schedule()


@lru_cache(maxsize=16)
def transform_choice_icon(mode):
    if mode == "SKIP":
        pixmap = QPixmap(18, 18)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#da4453"))
        painter.drawEllipse(1, 1, 16, 16)
        painter.setPen(QPen(QColor("white"), 2))
        painter.drawLine(6, 6, 12, 12)
        painter.drawLine(12, 6, 6, 12)
        painter.end()
        return QIcon(pixmap)

    names = {
        "270": "object-rotate-left",
        "90": "object-rotate-right",
        "180": "object-rotate-right",
        "custom": "document-edit",
        "EXIF": "document-properties",
        "flip": "object-flip-vertical",
        "flop": "object-flip-horizontal",
    }
    return QIcon.fromTheme(
        names.get(mode, "document-properties"),
        QIcon.fromTheme("view-refresh"),
    )


class TransformRowDelegate(QStyledItemDelegate):
    """Native-style controls painted only for visible inventory rows."""

    def __init__(self, owner):
        super().__init__(owner.table)
        self.owner = owner
        self.pressed = None
        metrics = owner.table.fontMetrics()

        self.button_width = max(
            68,
            metrics.horizontalAdvance("-360.000°") + 20,
            max(metrics.horizontalAdvance(c[0]) for c in owner.CHOICES) + 34,
        )
        self.button_height = max(27, metrics.height() + 10)
        self.gap = 4
        self.columns = 2

    def action_width(self):
        return self.columns * self.button_width + (self.columns + 1) * self.gap

    def buttons(self, rect):
        by_mode = {choice[1]: choice for choice in self.owner.CHOICES}
        choices = [
            by_mode[mode] for mode in
            ("270", "90", "180", "custom", "flip", "flop", "EXIF", "SKIP")
        ]
        columns = self.columns
        lines = (len(choices) + columns - 1) // columns
        group_gap = min(6, max(
            0, (rect.height() - lines * self.button_height
                - (lines - 1) * self.gap) // 2,
        ))
        total = (
            lines * self.button_height + (lines - 1) * self.gap
            + 2 * group_gap
        )
        top = rect.y() + max(0, (rect.height() - total) // 2)
        left = rect.x() + max(0, (rect.width() - self.action_width()) // 2)

        for i, (caption, mode, *_) in enumerate(choices):
            yield caption, mode, QRect(
                left + self.gap + (i % columns) * (self.button_width + self.gap),
                top + (i // columns) * (self.button_height + self.gap)
                + max(0, i // columns - 1) * group_gap,
                self.button_width,
                self.button_height,
            )

    def paint(self, painter, option, index):
        column = index.column()
        if column not in (0, 2, 3):
            return super().paint(painter, option, index)

        super().paint(painter, option, index)
        row = self.owner.rows[index.row()]

        painter.save()
        try:
            painter.setClipRect(option.rect)

            if column == 2:
                style = self.owner.table.style()

                for caption, mode, rect in self.buttons(option.rect):
                    button = QStyleOptionButton()
                    button.rect = rect
                    button.text = caption
                    button.icon = transform_choice_icon(mode)
                    button.iconSize = QSize(18, 18)
                    button.state = QStyle.State_Enabled

                    if row["mode"] == mode:
                        button.state |= QStyle.State_On | QStyle.State_Sunken
                        if mode == "custom":
                            button.text = f'{row["custom_angle"]:g}°'
                    else:
                        button.state |= QStyle.State_Raised

                    style.drawControl(
                        QStyle.CE_PushButton, button, painter,
                        self.owner.table,
                    )
                return

            key = self.owner.row_previews.key(row)
            pair = self.owner.row_previews.cache.get(key) if key else None
            image = pair[0 if column == 0 else 1] if pair is not None else None
            area = option.rect.adjusted(5, 5, -5, -5)

            if image is not None and not image.isNull():
                size = image.size().scaled(area.size(), Qt.KeepAspectRatio)
                target = QRect(0, 0, size.width(), size.height())
                target.moveCenter(area.center())
                painter.drawImage(target, image)
            else:
                message = (
                    "Inspecting…" if row["state"] == "pending"
                    else "Unavailable" if pair is not None
                    else "Loading…"
                )
                painter.drawText(area, Qt.AlignCenter, message)
        finally:
            painter.restore()

    def choose(self, index, mode):
        row = self.owner.rows[index]

        if mode == "custom":
            value, ok = QInputDialog.getDouble(
                self.owner, "Custom rotation", "Angle in degrees",
                row["custom_angle"], -360, 360, 3,
            )
            if ok:
                self.owner.set_row_action(index, mode, value)
        else:
            self.owner.set_row_action(index, mode)

    def editorEvent(self, event, model, option, index):
        if index.column() != 2:
            return super().editorEvent(event, model, option, index)

        if event.type() not in (
            QEvent.MouseButtonPress, QEvent.MouseButtonRelease
        ):
            return False

        if event.button() != Qt.LeftButton:
            return False

        hit = next(
            (mode for _, mode, rect in self.buttons(option.rect)
             if rect.contains(event.position().toPoint())),
            None,
        )

        if event.type() == QEvent.MouseButtonPress:
            self.pressed = (index.row(), hit) if hit else None
            if hit:
                self.owner.table.selectRow(index.row())
                return True
        else:
            pressed, self.pressed = self.pressed, None
            if hit and pressed == (index.row(), hit):
                self.choose(index.row(), hit)
                return True

        return False

    def show_menu(self, row, position):
        menu = QMenu(self.owner)
        actions = {}

        for caption, mode, *_ in self.owner.CHOICES:
            action = menu.addAction(caption)
            action.setCheckable(True)
            action.setChecked(self.owner.rows[row]["mode"] == mode)
            actions[action] = mode

        selected = menu.exec(position)
        if selected in actions:
            self.choose(row, actions[selected])


class TransformTableView(QTableView):
    def keyPressEvent(self, event):
        index = self.currentIndex()

        if index.isValid() and event.key() in (
            Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter
        ):
            self.itemDelegate().show_menu(
                index.row(),
                self.viewport().mapToGlobal(self.visualRect(index).bottomLeft()),
            )
            event.accept()
            return

        super().keyPressEvent(event)
