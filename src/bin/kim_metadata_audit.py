"""Native read-only compliance auditing from Metadata Browser."""

import csv
import os
import tempfile

from collections import Counter
from pathlib import Path

from PySide6.QtCore import (
    QAbstractTableModel, QModelIndex, Qt, QThread, Signal,
    QSortFilterProxyModel, QTimer,
)
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QProgressBar, QTableView, QHeaderView,
    QDialogButtonBox, QFileDialog, QMessageBox, QSplitter,
    QPlainTextEdit, QAbstractItemView,
)

from kim_dialog_buttons import style_button_box
from kim_metadata_reader import (
    MetadataRecord, read_metadata, spreadsheet_safe,
)
from kim_metadata_profiles import (
    available_metadata_profiles, metadata_profile_audit,
    CompiledProfile, qualified_file_size,
    PASS, FAIL, MISSING, CONFLICT, UNKNOWN,
)
from kim_settings_file import read_metadata_profile_document
from kim_process import inspection_context, ProcessCancelled
from kim_ui import MetricTile


def show_metadata_profile_details(profile, parent=None):
    """Describe the saved field collection independently of image contents."""
    from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem
    from kim_metadata_profiles import (
        profile_field_label, validate_metadata_profile,
    )

    profile = validate_metadata_profile(profile)

    dialog = QDialog(parent)
    dialog.setWindowTitle("KIMng - Metadata profile details")
    dialog.resize(760, 520)
    dialog.setMinimumSize(520, 340)

    layout = QVBoxLayout(dialog)

    heading = QLabel(profile["name"])
    heading.setTextFormat(Qt.PlainText)
    font = heading.font()
    font.setBold(True)
    if font.pointSizeF() > 0:
        font.setPointSizeF(font.pointSizeF() * 1.25)
    heading.setFont(font)
    layout.addWidget(heading)

    fields = profile["fields"]
    count = sum(field["value"] is not None for field in fields)

    description = QLabel(
        "\n".join(filter(None, (
            profile["description"],
            f"{len(fields)} fields · {count} specified values",
        )))
    )

    description.setTextFormat(Qt.PlainText)
    description.setWordWrap(True)
    from kim_ui import information_summary
    information_summary(description, increase=0)
    layout.addWidget(description)

    table = QTreeWidget()
    table.setRootIsDecorated(False)
    table.setAlternatingRowColors(True)
    table.setHeaderLabels([
        "Metadata field", "Selector", "Profile value",
    ])

    table.header().setSectionResizeMode(0, QHeaderView.Stretch)
    table.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
    table.header().setSectionResizeMode(2, QHeaderView.Stretch)

    for field in fields:
        value = field["value"]

        if isinstance(value, list):
            value = "\n".join(value)

        item = QTreeWidgetItem([
            profile_field_label(field["selector"]),
            field["selector"],
            "Not specified" if value is None else value,
        ])

        table.addTopLevelItem(item)

    layout.addWidget(table, 1)

    buttons = QDialogButtonBox(QDialogButtonBox.Close)
    style_button_box(buttons)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    dialog.exec()


def evaluate_profile_batch(paths, compiled):
    """Evaluate one bounded batch using the shared protected reader."""
    from kim_process import checkpoint

    checkpoint()
    records = read_metadata(paths, numeric=True, timeout=180)

    for path in paths:
        checkpoint()
        record = records.get(path)

        if record is None:
            record = MetadataRecord(
                path, error="Metadata inspection unavailable"
            )

        yield compiled.evaluate(
            record, file_size=qualified_file_size(record)
        )


class AuditWorker(QThread):
    result = Signal(object)
    failed = Signal(str)

    def __init__(self, paths, profile, parent):
        super().__init__(parent)
        self.paths = tuple(paths)
        self.compiled = CompiledProfile(profile)

    def run(self):
        try:
            with inspection_context(
                cancelled=self.isInterruptionRequested
            ):
                for start in range(0, len(self.paths), 16):
                    if self.isInterruptionRequested():
                        return

                    paths = self.paths[start:start + 16]

                    for finding in evaluate_profile_batch(
                        paths, self.compiled
                    ):
                        if self.isInterruptionRequested():
                            return
                        self.result.emit(finding)

        except ProcessCancelled:
            return
        except Exception as exc:
            self.failed.emit(str(exc))


class AuditModel(QAbstractTableModel):
    headers = ("Image", "Rules passed", "Findings", "Status")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.results = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.results)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.headers[section]

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None

        result = self.results[index.row()]

        if role == Qt.ToolTipRole:
            return result.path

        if role == Qt.DisplayRole:
            passed = sum(
                finding.status == PASS
                for finding in result.findings
            )
            return (
                Path(result.path).name,
                f"{passed} of {len(result.findings)}",
                len(result.findings) - passed,
                result.status,
            )[index.column()]

    def append(self, result):
        row = len(self.results)
        self.beginInsertRows(QModelIndex(), row, row)
        self.results.append(result)
        self.endInsertRows()

    def clear(self):
        self.beginResetModel()
        self.results.clear()
        self.endResetModel()


class AuditFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.status = "All images"

    def filterAcceptsRow(self, row, parent):
        result = self.sourceModel().results[row]

        if self.status == "All images":
            return True
        if self.status == "Issues only":
            return result.status not in (PASS, UNKNOWN)
        return result.status == self.status

    def set_status(self, status):
        self.status = status
        self.invalidateFilter()


from PySide6.QtWidgets import QWidget, QTreeWidget, QTreeWidgetItem
from kim_metadata_profiles import profile_field_label


class MetadataAuditDialog(QDialog):
    """Profile results only. No metadata write or correction controls."""

    def __init__(self, paths, parent=None):
        super().__init__(parent)

        self.paths = tuple(dict.fromkeys(
            os.path.abspath(path) for path in paths
        ))
        self.worker = None
        self.closing = False
        self.complete = False
        self.counts = Counter()
        self.run_profile = None
        self.run_error = ""

        self.progress_reset = QTimer(self)
        self.progress_reset.setSingleShot(True)
        self.progress_reset.timeout.connect(
            self.reset_progress
        )

        self.setWindowTitle("KIMng - Metadata compliance")
        self.resize(1060, 700)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("Profile:"))

        self.profile = QComboBox()
        document = read_metadata_profile_document()

        for profile in available_metadata_profiles(document):
            self.profile.addItem(profile["name"], profile)

        self.profile.setMaximumWidth(
            self.fontMetrics().horizontalAdvance('M' * 34)
        )
        controls.addWidget(self.profile, 1)

        self.profile_details_button = QPushButton(
            QIcon.fromTheme("dialog-information"),
            "Profile details…",
        )
        self.profile_details_button.clicked.connect(
            lambda: show_metadata_profile_details(
                self.profile.currentData(), self
            )
        )

        controls.addWidget(self.profile_details_button)

        controls.addWidget(QLabel("Operation:"))

        self.operation = QComboBox()
        self.operation.addItems([
            "Check fields and values",
            "Check populated",
            "Check absence",
        ])
        controls.addWidget(self.operation)

        self.run_button = QPushButton(
            QIcon.fromTheme("system-run"), "Run audit"
        )
        self.run_button.clicked.connect(self.start)
        controls.addStretch(1)
        controls.addWidget(self.run_button)

        layout.addLayout(controls)

        self.description = QLabel()
        self.description.setWordWrap(True)
        self.description.setTextFormat(Qt.PlainText)
        from kim_ui import information_summary
        information_summary(self.description, increase=0)
        layout.addWidget(self.description)

        self.profile.currentIndexChanged.connect(
            self.update_description
        )
        self.operation.currentIndexChanged.connect(
            self.update_description
        )
        self.update_description()

        metrics = QHBoxLayout()
        self.tiles = {}

        for key, label, icon in (
            ("total", "Images", "view-list-images"),
            ("passed", "Passed", "dialog-ok"),
            ("findings", "Issues", "dialog-warning"),
            ("unknown", "Incomplete inspection", "dialog-question"),
        ):
            tile = MetricTile(label, icon)
            self.tiles[key] = tile
            metrics.addWidget(tile, 1)

        layout.addLayout(metrics)
        self.update_metrics()

        filters = QHBoxLayout()
        filter_label = QLabel("Show:")
        filters.addWidget(filter_label)
        filter_label.setVisible(len(self.paths) > 1)

        self.filter = QComboBox()
        self.filter.addItems([
            "All images", "Issues only",
            PASS, FAIL, MISSING, CONFLICT, UNKNOWN,
        ])
        self.filter.setVisible(len(self.paths) > 1)
        filters.addWidget(self.filter)
        filters.addStretch(1)
        layout.addLayout(filters)

        self.model = AuditModel(self)
        self.proxy = AuditFilter(self)
        self.proxy.setSourceModel(self.model)

        self.filter.currentTextChanged.connect(
            self.proxy.set_status
        )

        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectRows
        )
        self.table.setSelectionMode(
            QAbstractItemView.SingleSelection
        )
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Stretch
        )

        for column in (1, 2, 3):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeToContents
            )
        self.table.horizontalHeader().setResizeContentsPrecision(100)

        panel = QWidget()
        right = QVBoxLayout(panel)
        right.setContentsMargins(0, 0, 0, 0)

        self.result_title = QLabel()
        self.result_title.setWordWrap(True)
        self.result_title.setTextFormat(Qt.PlainText)
        self.result_title.setTextInteractionFlags(
            Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard
        )
        from kim_ui import information_value
        information_value(self.result_title, increase=1)
        right.addWidget(self.result_title)

        self.details = QTreeWidget()
        self.details.setRootIsDecorated(False)
        self.details.setAlternatingRowColors(True)
        self.details.setWordWrap(True)
        self.details.setHeaderLabels(["Field", "Details", "Status"])
        self.details.setAccessibleName("Metadata field results")
        header = self.details.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        right.addWidget(self.details, 1)

        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(Qt.PlainText)
        self.notice.setTextInteractionFlags(
            Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard
        )
        self.notice.hide()
        right.addWidget(self.notice)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(self.table)
        split.addWidget(panel)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        split.setSizes([440, 620])
        self.table.setVisible(len(self.paths) > 1)
        layout.addWidget(split, 1)

        self.table.selectionModel().currentRowChanged.connect(
            self.show_result
        )

        self.status = QLabel(
            f"{len(self.paths):,} images selected. "
            "Auditing does not modify images or sidecars."
        )
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)

        self.progress = QProgressBar()
        self.progress.setRange(0, max(1, len(self.paths)))
        self.progress.hide()
        layout.addWidget(self.progress)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        style_button_box(buttons)

        self.export_button = buttons.addButton(
            "Export CSV…", QDialogButtonBox.ActionRole
        )
        self.export_button.setIcon(
            QIcon.fromTheme("document-export")
        )
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self.export_csv)

        self.cancel_button = buttons.addButton(
            "Cancel audit", QDialogButtonBox.ActionRole
        )
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.hide()
        self.export_button.hide()

        self.filter.currentTextChanged.connect(self.select_first)
        self.profile.currentIndexChanged.connect(self.reset_results)
        self.operation.currentIndexChanged.connect(self.reset_results)
        self.reset_results()

        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)

    def update_description(self, *_):
        profile = self.profile.currentData()

        if profile is None:
            self.description.clear()
            return

        fields = profile["fields"]
        values = sum(field["value"] is not None for field in fields)

        explanations = {
            "Check fields and values":
                "Require populated fields and compare specified values.",
            "Check populated":
                "Require populated fields, regardless of specified values.",
            "Check absence":
                "Check that the listed metadata is absent.",
        }

        summary = (
            f"{len(fields)} fields · {values} specified values. "
            + explanations[self.operation.currentText()]
        )

        self.description.setText(
            profile["description"] + "\n" + summary
            if profile["description"] else summary
        )

        if self.worker is None:
            try:
                metadata_profile_audit(
                    profile, self.operation.currentText()
                )
            except ValueError as error:
                self.run_button.setEnabled(False)
                self.description.setText(summary + "\n" + str(error))
            else:
                self.run_button.setEnabled(bool(self.paths))

    def update_metrics(self):
        self.tiles["total"].set_value(
            f"{len(self.paths):,}"
        )
        self.tiles["passed"].set_value(
            f"{self.counts[PASS]:,}"
        )
        self.tiles["findings"].set_value(
            f"{sum(self.counts.values()) - self.counts[PASS] - self.counts[UNKNOWN]:,}"
        )
        self.tiles["unknown"].set_value(
            f"{self.counts[UNKNOWN]:,}"
        )

    def start(self):
        if self.worker or not self.paths:
            return

        try:
            compiled_profile = metadata_profile_audit(
                self.profile.currentData(),
                self.operation.currentText(),
            )
        except ValueError as error:
            QMessageBox.warning(
                self, "Unable to run metadata audit", str(error)
            )
            return

        self.run_operation = self.operation.currentText()

        self.model.clear()
        self.details.clear()
        self.counts.clear()
        self.complete = False
        self.run_error = ""
        self.run_profile = compiled_profile

        self.update_metrics()
        self.progress_reset.stop()
        self.progress.setValue(0)
        self.progress.show()

        self.run_button.setEnabled(False)
        self.profile.setEnabled(False)
        self.operation.setEnabled(False)
        self.export_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.cancel_button.show()
        self.export_button.hide()
        self.notice.hide()
        self.result_title.setText("Inspecting metadata…")

        self.worker = AuditWorker(
            self.paths, self.run_profile, self
        )
        self.worker.result.connect(self.receive)
        self.worker.failed.connect(self.failed)
        self.worker.finished.connect(self.finished_audit)

        self.status.setText("Inspecting image metadata…")
        self.worker.start()

    def receive(self, result):
        self.model.append(result)
        if not self.table.currentIndex().isValid():
            self.select_first()
        self.counts[result.status] += 1
        self.progress.setValue(len(self.model.results))
        self.update_metrics()

    def failed(self, message):
        self.run_error = message

    def cancel(self):
        if self.worker:
            self.worker.requestInterruption()
            self.cancel_button.setEnabled(False)
            self.status.setText("Cancelling audit…")

    def finished_audit(self):
        worker = self.worker
        worker.wait()
        cancelled = worker.isInterruptionRequested()
        self.worker = None
        worker.deleteLater()

        if self.closing:
            self.close()
            return

        completed = len(self.model.results)
        self.complete = (
            not cancelled
            and not self.run_error
            and completed == len(self.paths)
        )

        if self.run_error:
            message = "Audit stopped: " + self.run_error
        elif cancelled:
            message = "Audit cancelled."
        elif self.complete:
            message = "Audit complete."
        else:
            message = "Audit incomplete."

        self.status.setText(
            f"{message} {completed:,} of "
            f"{len(self.paths):,} images inspected."
        )

        self.profile.setEnabled(True)
        self.operation.setEnabled(True)
        self.update_description()
        self.cancel_button.setEnabled(False)
        self.export_button.setEnabled(bool(completed))
        self.export_button.setVisible(bool(completed))
        self.cancel_button.hide()
        self.select_first()

        if self.complete:
            self.progress.setValue(self.progress.maximum())
            self.progress_reset.start(800)
        else:
            self.reset_progress()

    def reset_progress(self):
        if self.worker is None:
            self.progress.hide()
            self.progress.setValue(0)

    def reset_results(self, *_):
        if self.worker is not None:
            return

        self.model.clear()
        self.counts.clear()
        self.complete = False
        self.run_profile = None
        self.run_error = ""
        self.export_button.setEnabled(False)
        self.export_button.hide()
        self.filter.setCurrentIndex(0)
        self.update_metrics()
        self.reset_progress()
        self.details.clear()
        self.notice.hide()

        profile = self.profile.currentData()
        self.result_title.setText("Fields to check")
        self.details.setHeaderLabels(
            ["Field", "Profile value", "Check"]
        )

        if not profile:
            return

        operation = self.operation.currentText()

        for field in profile["fields"]:
            value = field["value"]
            label = profile_field_label(field["selector"])
            if operation == "Check absence":
                check = "Absent"
            elif operation == "Check populated" or value is None:
                check = "Populated"
            else:
                check = "Match value"

            item = QTreeWidgetItem([
                str(label),
                str(value) if value is not None else "Not specified",
                check,
            ])
            item.setToolTip(0, str(field["selector"]))
            self.details.addTopLevelItem(item)

        count = len(self.paths)
        self.status.setText(
            f"{count:,} image{'s' if count != 1 else ''} selected. "
            "Run audit to inspect these fields."
        )

    def select_first(self, *_):
        if not self.proxy.rowCount():
            if self.model.results:
                self.details.clear()
                self.notice.hide()
                self.result_title.setText("No matching images")
            elif self.worker is None and self.run_profile is not None:
                self.result_title.setText("No inspection results")
            return

        current = self.table.currentIndex()
        if not current.isValid():
            self.table.setCurrentIndex(self.proxy.index(0, 0))
        else:
            self.show_result(current, QModelIndex())

    def show_result(self, current, _previous):
        index = self.proxy.mapToSource(current)
        self.details.clear()
        self.notice.hide()

        if not index.isValid():
            return

        result = self.model.results[index.row()]
        passed = sum(f.status == PASS for f in result.findings)
        total = len(result.findings)

        self.result_title.setText(
            f"{Path(result.path).name}   ·   {passed} of {total} checks passed"
        )
        self.result_title.setToolTip(result.path)
        self.details.setHeaderLabels(["Field", "Details", "Status"])

        icons = {
            PASS: "dialog-ok",
            FAIL: "dialog-error",
            MISSING: "dialog-warning",
            CONFLICT: "dialog-warning",
            UNKNOWN: "dialog-question",
        }

        warnings = list(dict.fromkeys(
            str(w) for w in result.warnings if w
        ))

        for finding in result.findings:
            detail = str(finding.detail or "")
            display = detail

            if finding.status == UNKNOWN:
                if detail.startswith("Inspection coverage is limited:"):
                    reason = detail.partition(":")[2].strip()
                    if reason and reason not in warnings:
                        warnings.append(reason)
                    display = "See inspection warning below"
            elif (
                finding.status == MISSING
                and detail == "Required observation unavailable"
            ):
                display = "Required field was not found"

            item = QTreeWidgetItem([
                str(finding.rule), display, finding.status
            ])
            item.setIcon(2, QIcon.fromTheme(
                icons.get(finding.status, "dialog-information")
            ))
            item.setToolTip(0, str(finding.rule))
            item.setToolTip(1, detail)
            self.details.addTopLevelItem(item)

        if warnings:
            self.notice.setText(
                "Inspection warnings\n" + "\n".join(warnings)
            )
            self.notice.show()

    def export_csv(self):
        if self.worker or not self.model.results:
            return

        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Export metadata compliance",
            "kimng-metadata-compliance.csv",
            "CSV files (*.csv)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )

        if not filename:
            return

        if not filename.lower().endswith(".csv"):
            filename += ".csv"

        target = Path(filename)
        temporary = None


        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="",
                dir=target.parent,
                prefix=".kimng-audit-",
                delete=False,
            ) as stream:
                temporary = Path(stream.name)
                writer = csv.writer(stream)

                writer.writerow([
                    "Profile", "Operation", "Audit complete",
                    "Image", "Image status",
                    "Rule", "Rule status", "Finding",
                    "Inspection warnings",
                ])

                for result in self.model.results:
                    for finding in result.findings:
                        writer.writerow(map(spreadsheet_safe, (
                            self.run_profile.name,
                            self.run_operation,
                            "Yes" if self.complete else "No",
                            result.path,
                            result.status,
                            finding.rule,
                            finding.status,
                            finding.detail,
                            "; ".join(result.warnings),
                        )))

                stream.flush()
                os.fsync(stream.fileno())

            # Create-only publication. Do not overwrite an
            # existing report or a selected source file.
            os.link(temporary, target)

        except OSError as exc:
            QMessageBox.warning(
                self, "Export metadata compliance", str(exc)
            )
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def closeEvent(self, event):
        if self.worker:
            self.closing = True
            self.cancel()
            event.ignore()
            return

        super().closeEvent(event)
