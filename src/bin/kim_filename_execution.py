"""Native progress controller for reviewed filename operations."""

from pathlib import Path
from kim_file_copy import execute_reviewed_copies

def run_interactive_copies(
    plan,
    *,
    original_rename_authorized=False,
):
    """Execute a reviewed filename plan with native Qt progress."""
    from PySide6.QtCore import QThread, Signal
    from PySide6.QtWidgets import QApplication, QMessageBox

    from kim_job import (
        BatchProgressController,
        create_job_progress_dialog,
    )
    from kim_process import inspection_context
    from kim_preview import verify_plan

    verify_plan(plan)

    app = QApplication.instance()

    if app is None:
        app = QApplication([])

    action = (
        "Rename original images"
        if (
            plan["operation"] == "rename"
            and plan["policy"] == "overwrite"
        )
        else (
            "Rename images"
            if plan["operation"] == "rename"
            else "Correct image extensions"
        )
    )

    class Worker(QThread):
        progress = Signal(int, int, str, str)
        completed = Signal(object)

        def __init__(self):
            super().__init__()
            self.results = []
            self.error = None

        def run(self):
            try:
                with inspection_context(
                    cancelled=self.isInterruptionRequested
                ):
                    self.results = execute_reviewed_copies(
                        plan,
                        cancelled=self.isInterruptionRequested,
                        progress=lambda index, total, source:
                            self.progress.emit(
                                index + 1,
                                total,
                                source,
                                (
                                    "Renaming original image"
                                    if plan["policy"] == "overwrite"
                                    else "Copying and verifying image"
                                ),
                            ),
                        completed=self.completed.emit,
                        original_rename_authorized=(
                            original_rename_authorized
                        ),
                    )
            except Exception as exc:
                self.error = str(exc)

    dialog = create_job_progress_dialog(
        "Preparing reviewed filename copies",
        "Cancel",
        0,
        len(plan["entries"]),
        parent=None,
    )

    dialog.setWindowTitle("KIMng - " + action)

    def normalize(result):
        status = result["status"]

        return dict(
            result,
            ok=status == "succeeded",
            cancelled=status == "cancelled",
            skipped=status in ("skipped", "not-scheduled"),
        )

    controller = BatchProgressController(
        dialog,
        action,
        len(plan["entries"]),
        normalize_result=normalize,
    )

    worker = Worker()

    worker.progress.connect(controller.progressed)
    worker.completed.connect(controller.item_finished)

    controller.run(worker)

    results = worker.results

    if worker.error:
        QMessageBox.critical(
            None,
            "KIMng - " + action,
            worker.error,
        )
        return 1

    failures = [
        row for row in results
        if row["status"] == "failed"
    ]

    warnings = [
        (row["target"], warning)
        for row in results
        for warning in row.get("warnings", ())
    ]

    interrupted = [
        row for row in results
        if row["status"] in ("cancelled", "not-scheduled")
    ]

    partial = [
        row for row in results
        if row["status"] == "partial"
    ]

    if failures or warnings or interrupted or partial:
        from kim_job import (
            build_batch_result,
            batch_result_dialog,
        )

        normalized = []

        for row in results:
            status = row["status"]

            if status in ("not-scheduled", "skipped"):
                continue

            item = normalize(row)

            item["warning"] = "; ".join(
                row.get("warnings", ())
            )

            if status == "partial":
                item["error"] = (
                    "Partial rename. Original retained: "
                    + str(row["source"])
                    + "; published destination: "
                    + str(row["target"])
                    + "; "
                    + item["warning"]
                )

            normalized.append(item)

        actionable = [
            entry["source"]
            for entry in plan["entries"]
            if entry["status"] == "change"
        ]

        report = build_batch_result(
            action,
            plan["entries"],
            actionable,
            normalized,
            stopped=bool(interrupted),
        )

        for row in results:
            if row.get("published") and row["status"] == "partial":
                report["groups"]["retained"].append(
                    str(row["target"])
                )

        dialog = batch_result_dialog(report)
        dialog.exec()

    return int(bool(failures or interrupted or partial))


def main(argv=None):
    import json
    import sys

    args = list(sys.argv[1:] if argv is None else argv)

    if len(args) != 2 or args[0] not in (
        "--execute-reviewed-copies",
        "--execute-confirmed-original-renames",
    ):
        raise ValueError("Expected a reviewed filename plan")

    plan = json.loads(Path(args[1]).read_text())

    authorized = (
        args[0] == "--execute-confirmed-original-renames"
    )

    if authorized and (
        plan.get("operation") != "rename"
        or plan.get("policy") != "overwrite"
    ):
        raise ValueError(
            "Expected a confirmed original-renaming plan"
        )

    if not authorized and plan.get("policy") != "create":
        raise ValueError(
            "Original renaming requires explicit authorization"
        )

    return run_interactive_copies(
        plan,
        original_rename_authorized=authorized,
    )


if __name__ == "__main__":
    import sys

    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
