"""Image Health inventory table model and filter/sort proxy.

Extracted from kim_extensions_dialog.run_selection() so presentation,
filtering, and sorting stay independently testable with zero file I/O
in model data() access.
"""

from __future__ import annotations

import os

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
)
from PySide6.QtGui import QIcon

from kim_health_findings import summarize_health_checks
from kim_health_inspection import (
    health_coverage_limited,
    health_result,
    named_health_checks,
)
from kim_health_policy import (
    HEALTH_PROBLEM_STATUSES,
    HEALTH_STATUS_GROUPS,
    classify_health_row,
    visible_health_checks,
)
from kim_translation import tr


def _format_health_size(size):
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


class HealthInventoryModel(QAbstractTableModel):
    """Model-backed presentation of Check Image Health inspection rows."""

    headers = (
        tr("Filename"),
        tr("Format"),
        tr("Status"),
        tr("Dimensions"),
        tr("File size"),
        tr("Current suffix"),
        tr("Suggested suffix"),
        tr("Frames"),
        tr("Warnings"),
        tr("Advisories"),
        tr("Coverage"),
        tr("Decoding"),
    )

    def __init__(
        self,
        parent,
        *,
        labels,
        result_labels,
        icons,
        check_titles,
        custom_checks_provider=None,
        format_size=_format_health_size,
    ):
        super().__init__(parent)
        self._labels = labels
        self._result_labels = result_labels
        self._icons = icons
        self._check_titles = tuple(check_titles.items())
        self._custom_checks_provider = (
            custom_checks_provider if custom_checks_provider is not None else (lambda: ())
        )
        self._format_size = format_size
        self.rows = []
        self.statuses = []
        self.display_statuses = []
        self.paths = []
        self.filenames = []
        self.filenames_fold = []
        self.formats = []
        self.dimensions = []
        self.size_labels = []
        self.size_sort = []
        self.ext_labels = []
        self.sugg_labels = []
        self.frames = []
        self.limited_flags = []
        self.mode = "all"
        self._active_keys = visible_health_checks("all")
        self._unknown_label = tr("Unknown")
        self._failed_suffix = tr(" failed")
        self._warning_suffix = tr(" warning")
        self._limited_label = tr("Limited")
        self._complete_label = tr("Complete")
        self._unchecked_result = health_result("unchecked", "")
        self.diagnostic_cache = {}
        self.check_inventory = []

    def _classify(self, row, mode, checks):
        return classify_health_row(
            row,
            mode,
            custom_checks=self._custom_checks_provider(),
            checks=checks,
        )

    def _display_status(self, status, checks):
        if status in ("diagnostic_failed", "diagnostic_warning"):
            wanted = "failed" if status == "diagnostic_failed" else "warning"
            active = self._active_keys
            affected = [
                title
                for key, title in self._check_titles
                if key in active
                and checks.get(key, {}).get("status") == wanted
            ]
            if len(affected) == 1:
                return affected[0] + (
                    self._failed_suffix if wanted == "failed" else self._warning_suffix
                )
        return self._labels[status]

    def _is_limited(self, checks):
        unchecked = self._unchecked_result
        active = self._active_keys
        return health_coverage_limited({
            key: checks.get(key, unchecked) for key in active
        })

    def active_checks(self, number):
        observed = self.check_inventory[number]
        unchecked = self._unchecked_result
        return {
            key: observed.get(key, unchecked)
            for key in self._active_keys
        }

    def limited(self, number):
        return self.limited_flags[number]

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 12

    def headerData(self, section, orientation, role):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.headers[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None

        r = index.row()
        c = index.column()

        if role == Qt.DisplayRole:
            if c == 0:
                return self.filenames[r]
            if c == 1:
                return self.formats[r]
            if c == 2:
                return self.display_statuses[r]
            if c == 3:
                return self.dimensions[r]
            if c == 4:
                return self.size_labels[r]
            if c == 5:
                return self.ext_labels[r]
            if c == 6:
                return self.sugg_labels[r]
            if c == 7:
                return self.frames[r]
        elif role == Qt.UserRole:
            if c == 4:
                return self.size_sort[r]
            if c == 0:
                return self.filenames[r]
            if c == 1:
                return self.formats[r]
            if c == 2:
                return self.display_statuses[r]
            if c == 3:
                return self.dimensions[r]
            if c == 5:
                return self.ext_labels[r]
            if c == 6:
                return self.sugg_labels[r]
            if c == 7:
                return self.frames[r]
        elif role == Qt.ToolTipRole:
            row = self.rows[r]
            return row["path"] + "\n" + row.get("findings", "")
        elif role == Qt.DecorationRole and c == 2:
            return QIcon.fromTheme(self._icons[self.statuses[r]])
        else:
            return None

        if c >= 8:
            cached = self.diagnostic_cache.get(r)
            if cached is None:
                observed = self.check_inventory[r]
                checks = self.active_checks(r)
                counts = summarize_health_checks(checks)
                limited = self.limited_flags[r]
                decoding = observed.get(
                    "decoding",
                    self._unchecked_result,
                )["status"]
                cached = (
                    counts["warnings"],
                    counts["advisories"],
                    limited,
                    decoding,
                )
                self.diagnostic_cache[r] = cached

            value = cached[c - 8]
            if c in (8, 9):
                return value
            if c == 10:
                if role == Qt.UserRole:
                    return int(value)
                return self._limited_label if value else self._complete_label
            return self._result_labels.get(value, value)

        return None

    def append(self, rows):
        if not rows:
            return

        start = len(self.rows)
        self.beginInsertRows(QModelIndex(), start, start + len(rows) - 1)

        unknown = self._unknown_label
        mode = self.mode
        fmt_size = self._format_size
        new_checks = [named_health_checks(row) for row in rows]
        new_paths = []
        new_names = []
        new_names_fold = []
        new_formats = []
        new_dims = []
        new_size_labels = []
        new_size_sort = []
        new_ext = []
        new_sugg = []
        new_frames = []
        new_statuses = []
        new_disp_statuses = []
        new_limited = []

        for row, checks in zip(rows, new_checks):
            path = row["path"]
            name = os.path.basename(path)
            size = row.get("size", "")
            is_int = isinstance(size, int)
            ext = row["extension"]
            sugg = row["suggested"]
            status = self._classify(row, mode, checks)

            new_paths.append(path.casefold())
            new_names.append(name)
            new_names_fold.append(name.casefold())
            new_formats.append(row.get("format") or unknown)
            new_dims.append(row.get("dimensions", ""))
            new_size_labels.append(fmt_size(size) if is_int else size)
            new_size_sort.append(size if is_int else -1)
            new_ext.append("." + ext if ext else "")
            new_sugg.append("." + sugg if sugg else "")
            new_frames.append(row.get("frames", ""))
            new_statuses.append(status)
            new_disp_statuses.append(self._display_status(status, checks))
            new_limited.append(self._is_limited(checks))

        self.rows.extend(rows)
        self.check_inventory.extend(new_checks)
        self.paths.extend(new_paths)
        self.filenames.extend(new_names)
        self.filenames_fold.extend(new_names_fold)
        self.formats.extend(new_formats)
        self.dimensions.extend(new_dims)
        self.size_labels.extend(new_size_labels)
        self.size_sort.extend(new_size_sort)
        self.ext_labels.extend(new_ext)
        self.sugg_labels.extend(new_sugg)
        self.frames.extend(new_frames)
        self.statuses.extend(new_statuses)
        self.display_statuses.extend(new_disp_statuses)
        self.limited_flags.extend(new_limited)

        self.endInsertRows()

    def project(self, mode):
        self.beginResetModel()
        self.diagnostic_cache.clear()
        self.mode = mode
        self._active_keys = visible_health_checks(
            mode, self._custom_checks_provider()
        )
        new_statuses = []
        new_disp_statuses = []
        new_limited = []
        for row, checks in zip(self.rows, self.check_inventory):
            status = self._classify(row, mode, checks)
            new_statuses.append(status)
            new_disp_statuses.append(self._display_status(status, checks))
            new_limited.append(self._is_limited(checks))
        self.statuses = new_statuses
        self.display_statuses = new_disp_statuses
        self.limited_flags = new_limited
        self.endResetModel()

    def clear(self):
        self.beginResetModel()
        self.diagnostic_cache.clear()
        self.rows.clear()
        self.check_inventory.clear()
        self.paths.clear()
        self.filenames.clear()
        self.filenames_fold.clear()
        self.formats.clear()
        self.dimensions.clear()
        self.size_labels.clear()
        self.size_sort.clear()
        self.ext_labels.clear()
        self.sugg_labels.clear()
        self.frames.clear()
        self.statuses.clear()
        self.display_statuses.clear()
        self.limited_flags.clear()
        self.endResetModel()


class HealthFilterProxy(QSortFilterProxyModel):
    """Compiled status-group filter and cached-column sorter for HealthInventoryModel."""

    def __init__(self, parent):
        super().__init__(parent)
        self.term = ""
        self.status = ""
        self._status_kind = 0  # 0=all, 1=attention, 2=coverage, 3=set, 4=exact
        self._status_set = ()
        self.setSortRole(Qt.UserRole)
        self.setSortCaseSensitivity(Qt.CaseInsensitive)

    def _compile_status(self, status):
        if not status:
            self._status_kind = 0
            self._status_set = ()
        elif status == "attention":
            self._status_kind = 1
            self._status_set = HEALTH_PROBLEM_STATUSES
        elif status == "group:coverage":
            self._status_kind = 2
            self._status_set = ()
        elif status.startswith("group:"):
            self._status_kind = 3
            self._status_set = HEALTH_STATUS_GROUPS.get(
                status.removeprefix("group:"),
                (),
            )
        else:
            self._status_kind = 4
            self._status_set = ()

    def set_collection_paths(self, paths=None):
        """Restrict the inventory to an analytical group."""
        membership = None if paths is None else frozenset(paths)

        if membership == getattr(self, "_collection_paths", None):
            return

        if (
            hasattr(self, "beginFilterChange")
            and hasattr(self, "endFilterChange")
        ):
            self.beginFilterChange()
            self._collection_paths = membership
            self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        else:
            self._collection_paths = membership
            self.invalidateFilter()

    def set_filter(self, term, status):
        """Update filter criteria using the supported Qt 6.9+ API."""
        if term == self.term and status == self.status:
            return
        if (
            hasattr(self, "beginFilterChange")
            and hasattr(self, "endFilterChange")
        ):
            self.beginFilterChange()
            self.term = term
            self.status = status
            self._compile_status(status)
            self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        else:
            self.term = term
            self.status = status
            self._compile_status(status)
            self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        model = self.sourceModel()

        membership = getattr(self, "_collection_paths", None)

        if membership is not None:
            if model.rows[row]["path"] not in membership:
                return False

        term = self.term
        if term and term not in model.paths[row]:
            return False

        kind = self._status_kind
        if kind == 0:
            return True
        if kind == 2:
            return model.limited_flags[row]
        if kind == 4:
            return model.statuses[row] == self.status
        return model.statuses[row] in self._status_set

    def lessThan(self, left, right):
        model = self.sourceModel()
        col = left.column()
        lr = left.row()
        rr = right.row()
        if col == 0:
            return model.filenames_fold[lr] < model.filenames_fold[rr]
        if col == 4:
            return model.size_sort[lr] < model.size_sort[rr]
        if col == 1:
            return model.formats[lr].casefold() < model.formats[rr].casefold()
        if col == 2:
            return model.display_statuses[lr].casefold() < model.display_statuses[rr].casefold()
        if col == 3:
            return model.dimensions[lr] < model.dimensions[rr]
        if col == 5:
            return model.ext_labels[lr].casefold() < model.ext_labels[rr].casefold()
        if col == 6:
            return model.sugg_labels[lr].casefold() < model.sugg_labels[rr].casefold()
        if col == 7:
            return model.frames[lr] < model.frames[rr]
        return super().lessThan(left, right)
