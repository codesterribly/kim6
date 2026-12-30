"""Child Qt driver for the interactive cases in native_acceptance_harness."""

import json
from pathlib import Path
import runpy
import sys
import traceback

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QDialogButtonBox, QLabel, QLineEdit, QMessageBox, QTableView,
)


def button(dialog, role):
    for box in dialog.findChildren(QDialogButtonBox):
        if box.window() is dialog and (control := box.button(role)) is not None:
            return control
    raise RuntimeError(f"Missing {role.name} button in {dialog.windowTitle()}")


def table_values(table, column):
    model = table.model()
    return [str(model.index(row, column).data()) for row in range(model.rowCount())]


def has_preview(widget):
    pixmap = widget.pixmap()
    return pixmap is not None and not pixmap.isNull()


class WorkflowDriver:
    def __init__(self, app, case):
        self.app = app
        self.case = case
        self.evidence = {}
        self.configured = False
        self.last_state = "launcher did not open a dialog"
        self.timer = QTimer()
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.poll)
        self.deadline = QTimer()
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(self.timeout)

    def fail(self, detail):
        self.evidence["error"] = detail
        self.timer.stop()
        self.app.closeAllWindows()

    def timeout(self):
        self.fail(self.last_state)

    def settings(self, dialog):
        workflow = self.case["workflow"]
        if self.evidence.get("action") == "cancel":
            button(dialog, QDialogButtonBox.Cancel).click()
            return

        if workflow == "contactsheet":
            if not self.configured:
                dialog.output.setText(self.case["targets"][0])
                self.configured = True
            paths = dialog.ordered.eligible_paths()
            thumbnails = dialog.ordered.thumbnails
            ready = has_preview(dialog.preview) and all(path in thumbnails for path in paths)
            inventory = [Path(path).name for path in paths]
            advance = dialog.create
        else:
            if workflow == "resize-custom" and not self.configured:
                method = dialog.fields["method"]
                method.setCurrentIndex(method.findData("percent"))
                dialog.fields["percent"].setValue(50)
                self.configured = True
            table = dialog.resize_table if workflow == "resize-custom" else dialog.compress_table
            model = table.model()
            inventory = table_values(table, 0)
            if workflow == "resize-custom":
                ready = all(
                    value == "1200 × 800" for value in table_values(table, 2)
                ) and all(value == "Ready" for value in table_values(table, 3))
            else:
                ready = all(
                    model.index(row, 0).data(Qt.DecorationRole) is not None
                    for row in range(model.rowCount())
                )
            ready = ready and dialog.worker is None
            advance = dialog.apply

        self.last_state = (
            f"{dialog.windowTitle()}: inventory {inventory}, "
            f"preview ready={ready}, Review enabled={advance.isEnabled()}"
        )
        if sorted(inventory) != sorted(self.case["sources"]) or not ready or not advance.isEnabled():
            return
        if self.evidence.get("settings"):
            return
        self.evidence.update(settings=dialog.windowTitle(), inventory=inventory, settings_preview=True)
        advance.click()

    def review(self, dialog):
        from kim_review_ui import DestinationControls

        if self.evidence.get("action"):
            return
        if not self.evidence.get("settings"):
            raise RuntimeError("Review opened before Settings inventory was ready")

        apply = button(dialog, QDialogButtonBox.Ok)
        destination = dialog.findChild(DestinationControls)
        if destination is None:
            raise RuntimeError("Review omitted destination controls")
        parent = Path(destination.entry.text())
        workflow = self.case["workflow"]
        if workflow == "contactsheet":
            view = next(v for v in dialog.findChildren(QTableView)
                        if v.accessibleName() == "Reviewed images and excluded sources")
            preview = next(label for label in dialog.findChildren(QLabel)
                           if label.accessibleName() == "Configured output preview")
            self.last_state = (
                f"{dialog.windowTitle()}: rows={view.model().rowCount()}, "
                f"preview ready={has_preview(preview)}, Apply enabled={apply.isEnabled()}"
            )
            if view.model().rowCount() != len(self.case["sources"]) or not has_preview(preview):
                return
            names = [field.text() for field in dialog.findChildren(QLineEdit)
                     if field.isReadOnly() and field is not destination.entry
                     and field.text().endswith(".pdf")]
        else:
            table = (dialog.view.table if workflow == "convert-webp" else
                     next(v for v in dialog.findChildren(QTableView) if v.window() is dialog))
            if table is None:
                return
            names = table_values(table, 1)
            self.last_state = (
                f"{dialog.windowTitle()}: planned names={names}, "
                f"Apply enabled={apply.isEnabled()}, tooltip={apply.toolTip()}"
            )
        targets = [str(parent / name) for name in names]
        if not apply.isEnabled():
            return
        if sorted(targets) != sorted(self.case["targets"]):
            raise RuntimeError(f"Review shows {targets}, expected {self.case['targets']}")
        cancel = self.case["cancel"]
        self.evidence.update(
            review=dialog.windowTitle(), review_targets=targets, review_actionable=True,
            action="cancel" if cancel else "apply",
        )
        (button(dialog, QDialogButtonBox.Cancel) if cancel else apply).click()

    def poll(self):
        if self.evidence.get("error"):
            return
        self.timer.start(20)
        dialog = self.app.activeModalWidget()
        if dialog is None:
            return
        title = dialog.windowTitle()
        try:
            if isinstance(dialog, QMessageBox):
                self.fail(f"{title}: {dialog.text()} {dialog.informativeText()}")
            elif hasattr(dialog, "bar") and hasattr(dialog, "cancelling") and self.evidence.get("action") == "apply":
                return
            elif title == self.case["settings"]:
                self.settings(dialog)
            elif title == self.case["review"]:
                self.review(dialog)
            else:
                raise RuntimeError(f"Unexpected modal dialog: {title}")
        except Exception:
            self.fail(traceback.format_exc(limit=5))

    def run(self, launcher):
        self.timer.start(20)
        self.deadline.start(18000)
        try:
            runpy.run_path(str(launcher), run_name="__main__")
        finally:
            self.timer.stop()
            self.deadline.stop()
            print("__KIMNG_INTERACTION__" + json.dumps(self.evidence), flush=True)


if __name__ == "__main__":
    specification = json.loads(sys.argv[1])
    launcher = Path(sys.argv[2])
    sys.argv = sys.argv[2:]
    sys.path.insert(0, str(launcher.parent))
    app = QApplication([str(launcher)])
    WorkflowDriver(app, specification).run(launcher)
