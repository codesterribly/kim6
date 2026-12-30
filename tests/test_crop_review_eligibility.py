"""Crop review eligibility, shared progress and publication authority."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QThread, Signal, QTimer
from PySide6.QtWidgets import (
    QApplication, QDialog, QTableWidget,
)

import kim_crop_standalone as crop
import kim_job
import kim_review_ui


class CropReviewEligibilityTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

        self.files = [
            str(self.root / name)
            for name in (
                "first.jpg",
                "blocked.jpg",
                "third.jpg",
            )
        ]

        self.recipe = {
            "destination": {"mode": "beside"},
        }

        self.rows = []

        for index, source in enumerate(self.files):
            target = str(
                Path(source).with_name(
                    Path(source).stem + "_cropped.jpg"
                )
            )

            self.rows.append(
                SimpleNamespace(
                    source=source,
                    output=target,
                    problems=(
                        ["Protected metadata inspection failed"]
                        if index == 1 else []
                    ),
                    approved=(
                        None if index == 1
                        else SimpleNamespace(
                            source=source,
                            output=target,
                        )
                    ),
                    properties={
                        "original_display_width": 400,
                        "original_display_height": 300,
                        "display_width": 200,
                        "display_height": 150,
                    },
                    warnings=[
                        "Auxiliary metadata will not be retained"
                    ],
                )
            )

    def review(self, rows=None):
        with patch.object(crop.QTimer, "singleShot"):
            dialog = crop.CropReview(
                self.recipe, self.files
            )

        worker = SimpleNamespace(
            rows=self.rows if rows is None else rows,
            error="",
            deleteLater=lambda: None,
        )

        dialog.worker = worker
        dialog.checked()

        self.addCleanup(dialog.close)

        return dialog

    def test_mixed_inventory_and_exact_subset_approval(self):
        dialog = self.review()

        self.assertEqual(dialog.ready_indices, (0, 2))
        self.assertTrue(dialog.apply_button.isEnabled())
        self.assertEqual(dialog.table.rowCount(), 3)

        self.assertEqual(
            dialog.table.item(1, 4).text(), "Blocked"
        )

        self.assertEqual(
            dialog.table.item(1, 3).text(), "No output"
        )

        self.assertEqual(
            dialog.table.item(1, 2).text(), "-"
        )

        approved = (
            self.rows[0].approved,
            self.rows[2].approved,
        )

        with patch.object(
            crop, "approve_rows",
            return_value=approved,
        ) as validator:
            dialog.approve()

        validator.assert_called_once_with(
            dialog.recipe,
            [self.files[0], self.files[2]],
            [self.rows[0], self.rows[2]],
        )

        self.assertEqual(
            dialog.approved_indices, (0, 2)
        )

        self.assertIs(
            dialog.approved_plan, approved
        )

    def test_all_blocked_cannot_apply(self):
        for row in self.rows:
            row.problems = ["Blocked"]

        dialog = self.review()

        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertEqual(dialog.ready_indices, ())

    def test_incomplete_review_cannot_apply(self):
        dialog = self.review(self.rows[:2])

        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertEqual(dialog.ready_indices, ())

    def test_destination_invalidates_authority(self):
        dialog = self.review()

        dialog.approved_indices = (0, 2)
        dialog.approved_plan = object()

        dialog.destination_entry.setText(
            str(self.root / "new")
        )

        self.assertIsNone(dialog.approved_plan)
        self.assertEqual(dialog.approved_indices, ())
        self.assertFalse(dialog.apply_button.isEnabled())

    def test_unchanged_destination_does_not_reinspect(self):
        dialog = self.review()

        with patch.object(dialog, "recheck") as recheck:
            dialog.destination_controls.submit()

        recheck.assert_not_called()
        self.assertTrue(dialog.apply_button.isEnabled())

    def test_changed_destination_requires_reinspection(self):
        dialog = self.review()
        destination = str(self.root / "new")

        with patch.object(dialog, "recheck") as recheck:
            dialog.destination_entry.setText(destination)
            dialog.destination_controls.submit()

        recheck.assert_called_once()

        self.assertEqual(
            dialog.recipe["destination"]["path"],
            destination,
        )

    def test_failed_destination_validation_invalidates_and_rechecks_previous_path(self):
        directory = self.root / "destination"
        directory.mkdir()
        self.recipe["destination"] = {"mode": "directory", "path": str(directory), "ask": False}
        dialog = self.review()
        self.assertTrue(dialog.apply_button.isEnabled())

        directory.rmdir()
        directory.write_text("occupied by a regular file")
        dialog.destination_controls.submit()
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertEqual(dialog.destination_entry.text(), str(directory))

        directory.unlink()
        directory.mkdir()
        with patch.object(dialog, "recheck") as recheck:
            dialog.destination_controls.submit()
        recheck.assert_called_once()
        self.assertFalse(dialog.apply_button.isEnabled())

    def test_grouped_warnings_preserve_paths(self):
        dialog = self.review()
        text = dialog.details.toPlainText()

        self.assertEqual(
            text.count(
                "Auxiliary metadata will not be retained"
            ),
            1,
        )

        self.assertIn(self.rows[0].output, text)
        self.assertIn(self.rows[2].output, text)
        self.assertNotIn(self.rows[1].output, text)

        self.assertIn(
            "Protected metadata inspection failed",
            text,
        )

        self.assertIn(self.files[1], text)
        self.assertTrue(dialog.details.isHidden())

    def test_existing_compact_mode_preserved(self):
        table = QTableWidget(20, 5)
        self.addCleanup(table.close)

        kim_review_ui.fit_review_rows(table)

        self.assertEqual(
            table.minimumHeight(),
            table.maximumHeight(),
        )

        kim_review_ui.fit_review_rows(
            table, expandable=True
        )

        self.assertGreater(
            table.maximumHeight(),
            table.minimumHeight(),
        )

    def test_review_expansion_uses_inventory_space(self):
        dialog = self.review()
        dialog.show()
        self.app.processEvents()

        before = dialog.table.height()

        dialog.resize(
            dialog.width(),
            dialog.height() + 160,
        )

        self.app.processEvents()

        self.assertGreater(
            dialog.table.height(),
            before + 100,
        )

    def invoke(
        self, outcomes, *,
        cancelled=False,
        error="",
        indices=(0, 2),
    ):
        approved = tuple(
            self.rows[index].approved
            for index in indices
        )

        review = SimpleNamespace(
            exec=lambda: QDialog.Accepted,
            approved=self.recipe,
            approved_plan=approved,
            approved_indices=indices,
            review_rows=self.rows,
        )

        class Worker(QThread):
            item_started = Signal(str, int)
            item_finished = Signal(dict, int)
            stage_changed = Signal(str)

            def __init__(self):
                super().__init__()
                self.results = []
                self.cancelled = cancelled
                self.error = error

            def run(self):
                for index, result in enumerate(outcomes, 1):
                    self.item_started.emit(
                        result["source"], index
                    )

                    self.stage_changed.emit(
                        "Writing output"
                    )

                    if result.get("ok"):
                        Path(result["output"]).write_bytes(
                            b"disposable output"
                        )

                    self.results.append(result)
                    self.item_finished.emit(result, index)

        worker = Worker()

        dialogs = []

        original_create = kim_job.create_job_progress_dialog

        def create(*args, **kwargs):
            dialog = original_create(*args, **kwargs)
            dialogs.append(dialog)
            return dialog

        with (
            patch.object(
                crop, "CropReview", return_value=review
            ),
            patch.object(
                crop, "RecipeWorker", return_value=worker
            ) as constructor,
            patch.object(
                kim_job,
                "create_job_progress_dialog",
                side_effect=create,
            ),
            patch.object(
                kim_job, "present_batch_completion"
            ) as complete,
        ):
            status = crop.run_standalone_crop(
                self.recipe, self.files
            )

        constructor.assert_called_once_with(
            self.recipe,
            [self.files[index] for index in indices],
            approved_plan=approved,
            standalone_crop=True,
        )

        complete.assert_called_once()

        self.assertFalse(worker.isRunning())
        self.assertEqual(len(dialogs), 1)

        dialog = dialogs[0]

        self.assertTrue(dialog.finished_job)

        self.assertEqual(
            dialog.windowTitle(),
            "KIMng - Crop - Progress",
        )

        self.assertEqual(
            dialog.bar.value(), len(outcomes)
        )

        args, kwargs = complete.call_args

        self.assertEqual(
            kwargs["active"],
            dialog.completion_active,
        )

        return status, args[0], kwargs

    def success(self, index, warning=""):
        item = self.rows[index].approved

        return {
            "source": item.source,
            "output": item.output,
            "ok": True,
            "warning": warning,
        }

    def test_only_eligible_outputs_execute(self):
        status, report, kwargs = self.invoke([
            self.success(0),
            self.success(2),
        ])

        self.assertEqual(status, 0)
        self.assertEqual(report["succeeded"], 2)
        self.assertEqual(report["excluded"], 1)
        self.assertEqual(report["failed"], 0)
        self.assertEqual(report["unprocessed"], 0)

        self.assertEqual(
            kwargs["outputs"],
            (
                self.rows[0].output,
                self.rows[2].output,
            ),
        )

        self.assertFalse(
            Path(self.rows[1].output).exists()
        )

    def test_stop_on_error_counts_remaining_eligible(self):
        status, report, kwargs = self.invoke([
            {
                "source": self.files[0],
                "ok": False,
                "error": "Late collision",
            },
        ])

        self.assertEqual(status, 1)
        self.assertEqual(report["failed"], 1)
        self.assertEqual(report["excluded"], 1)
        self.assertEqual(report["unprocessed"], 1)
        self.assertFalse(report["stopped"])
        self.assertEqual(kwargs["outputs"], ())
        self.assertTrue(kwargs["force_report"])

    def test_cancel_retains_successful_output(self):
        status, report, kwargs = self.invoke(
            [
                self.success(0),
                {
                    "source": self.files[2],
                    "ok": False,
                    "cancelled": True,
                    "error": "Cancelled",
                },
            ],
            cancelled=True,
        )

        self.assertEqual(status, 1)
        self.assertTrue(report["stopped"])
        self.assertEqual(report["cancelled"], 1)
        self.assertEqual(report["excluded"], 1)
        self.assertEqual(report["failed"], 0)

        self.assertEqual(
            kwargs["outputs"],
            (self.rows[0].output,),
        )

    def test_worker_error_is_not_reported_as_success(self):
        status, report, kwargs = self.invoke(
            [],
            error="Execution initialization failed",
        )

        self.assertEqual(status, 1)
        self.assertEqual(report["unprocessed"], 2)

        self.assertEqual(
            kim_job.batch_result_heading(report),
            "Crop failed",
        )

        self.assertTrue(kwargs["force_report"])

    def test_unexpected_incomplete_execution_is_disclosed(self):
        status, report, kwargs = self.invoke([
            self.success(0),
        ])

        self.assertEqual(status, 1)

        self.assertEqual(
            kim_job.batch_result_heading(report),
            "Crop partially completed",
        )

        self.assertIn(
            "Processing stopped unexpectedly.",
            report["groups"]["diagnostic"],
        )

    def test_preservation_advisory_is_not_failure(self):
        status, report, kwargs = self.invoke([
            self.success(0, "Optional metadata omitted"),
            self.success(2),
        ])

        self.assertEqual(status, 0)

        self.assertEqual(
            kim_job.batch_result_heading(report),
            "Crop completed",
        )

        self.assertTrue(
            any(
                "Optional metadata omitted" in item
                for item in report["groups"]["diagnostic"]
            )
        )

    def test_rejected_review_never_constructs_worker(self):
        review = SimpleNamespace(
            exec=lambda: QDialog.Rejected
        )

        with (
            patch.object(
                crop, "CropReview", return_value=review
            ),
            patch.object(
                crop, "RecipeWorker"
            ) as worker,
        ):
            status = crop.run_standalone_crop(
                self.recipe, self.files
            )

        self.assertEqual(status, 131)
        worker.assert_not_called()

    def test_mismatched_approval_never_constructs_worker(self):
        review = SimpleNamespace(
            exec=lambda: QDialog.Accepted,
            approved=self.recipe,
            approved_indices=(0, 2),
            approved_plan=(
                self.rows[2].approved,
                self.rows[0].approved,
            ),
            review_rows=self.rows,
        )

        with (
            patch.object(
                crop, "CropReview", return_value=review
            ),
            patch.object(
                crop, "RecipeWorker"
            ) as worker,
        ):
            status = crop.run_standalone_crop(
                self.recipe, self.files
            )

        self.assertEqual(status, 1)
        worker.assert_not_called()

    def test_shared_progress_cancels_owned_thread(self):
        entered = Event()
        interrupted = Event()

        class Worker(QThread):
            def run(self):
                entered.set()

                deadline = time.monotonic() + 5

                while time.monotonic() < deadline:
                    if self.isInterruptionRequested():
                        interrupted.set()
                        return

                    time.sleep(.005)

        worker = Worker()

        dialog = kim_job.create_job_progress_dialog(
            "Cropping selected images…",
            "Cancel all",
            0,
            3,
        )

        controller = kim_job.BatchProgressController(
            dialog, "Crop", 3
        )

        timer = QTimer(dialog)
        timer.setInterval(10)

        def cancel_when_started():
            if entered.is_set():
                timer.stop()
                dialog.cancel()

        timer.timeout.connect(cancel_when_started)
        timer.start()

        controller.run(worker)

        timer.stop()

        self.assertTrue(interrupted.is_set())
        self.assertFalse(worker.isRunning())
        self.assertTrue(dialog.finished_job)
        self.assertTrue(controller.job.cancelling)

    def test_real_engine_executes_reviewed_subset(self):
        from kim_recipe_core import RECIPE_SCHEMA, preview, approve_rows
        from kim_recipe_execution import RecipeWorker

        recipe = {
            "schema": RECIPE_SCHEMA,
            "id": "mixed-crop-qualification",
            "name": "Crop qualification",
            "description": "",
            "media": "image",
            "steps": [{
                "op": "file.rename_output",
                "pattern": "{stem}_cropped",
            }],
            "destination": {"mode": "beside"},
        }

        first = self.root / "first.png"
        third = self.root / "third.png"
        blocked = self.root / "blocked.png"

        subprocess.run(
            [
                "magick",
                "-size", "32x24",
                "xc:blue",
                str(first),
            ],
            check=True,
            capture_output=True,
        )

        shutil.copyfile(first, third)
        blocked.write_bytes(b"not an image")

        sources = list(map(str, (first, blocked, third)))

        def snapshot(path):
            fd = os.open(
                path,
                os.O_RDONLY | os.O_NOATIME,
            )

            try:
                before = os.fstat(fd)
                data = b""

                while block := os.read(fd, 65536):
                    data += block

                return (
                    hashlib.sha256(data).hexdigest(),
                    before.st_size,
                    before.st_atime_ns,
                    before.st_mtime_ns,
                    before.st_ctime_ns,
                )
            finally:
                os.close(fd)

        originals = {
            path: snapshot(path)
            for path in sources
        }

        rows = preview(
            recipe,
            sources,
            number_collisions=True,
        )

        self.assertFalse(rows[0].problems)
        self.assertTrue(rows[1].problems)
        self.assertFalse(rows[2].problems)

        approved = approve_rows(
            recipe,
            [sources[0], sources[2]],
            [rows[0], rows[2]],
        )

        worker = RecipeWorker(
            recipe,
            [sources[0], sources[2]],
            approved_plan=approved,
            standalone_crop=True,
        )

        worker.run()

        self.assertFalse(worker.error, worker.error)
        self.assertEqual(len(worker.results), 2)

        self.assertTrue(
            all(result["ok"] for result in worker.results),
            worker.results,
        )

        self.assertEqual(
            [result["output"] for result in worker.results],
            [item.output for item in approved],
        )

        self.assertTrue(
            all(
                Path(item.output).is_file()
                for item in approved
            )
        )

        self.assertFalse(
            (self.root / "blocked_cropped.png").exists()
        )

        self.assertEqual(
            {
                path: snapshot(path)
                for path in sources
            },
            originals,
        )


if __name__ == "__main__":
    unittest.main()
