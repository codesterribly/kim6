"""Native progress controller for reviewed filename operations."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()


from kim_file_copy import execute_reviewed_copies

def run_interactive_copies(
    plan,
    *,
    original_rename_authorized=False,
):
    """Execute a reviewed filename plan with native Qt progress."""
    from pathlib import Path
    from PySide6.QtCore import QThread, Signal
    from PySide6.QtWidgets import QApplication, QMessageBox

    from kim_job import (
        BatchProgressController,
        create_job_progress_dialog,
        present_batch_completion,
    )
    from kim_process import inspection_context
    from kim_plan_validation import verify_plan

    verify_plan(plan)

    app = QApplication.instance()

    if app is None:
        app = QApplication([])
        if _kimng_gui_trace_started is not None:
            from kim_trace_qt import install_gui_trace
            install_gui_trace(app, _kimng_gui_trace_started)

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
    active = dialog.completion_active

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

    from kim_job import build_batch_result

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

    outputs = tuple(dict.fromkeys(
        str(Path(row["target"]))
        for row in results
        if row["status"] == "succeeded"
        and row.get("target")
        and Path(row["target"]).is_absolute()
        and Path(row["target"]).is_file()
    ))

    present_batch_completion(
        report,
        outputs=outputs,
        active=active,
        force_report=bool(failures or partial or warnings),
    )

    return int(bool(failures or interrupted or partial))
