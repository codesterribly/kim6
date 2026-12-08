"""Native progress accounting, cancellation and worker ownership."""

import os
import time
import unittest
from pathlib import Path
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/bin"))

from PySide6.QtCore import QThread, QTimer, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from kim_job import (
    BatchProgressController,
    JobStatus,
    create_job_progress_dialog,
    run_progress_worker,
)


class ProbeWorker(QThread):
    progressed = Signal(int)

    def __init__(self, hold=False):
        super().__init__()
        self.hold = hold
        self.started_work = False
        self.stopped = False
        self.completed = False

    def run(self):
        self.started_work = True
        deadline = time.monotonic() + 5
        for number in (1, 2):
            if self.hold:
                while not self.isInterruptionRequested():
                    if time.monotonic() >= deadline:
                        return
                    self.msleep(10)
            if self.isInterruptionRequested():
                self.stopped = True
                return
            self.progressed.emit(number)
            self.msleep(30)
        self.completed = True


class ProgressTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, total=2):
        dialog = create_job_progress_dialog(
            "Preparing images", "Cancel", 0, total
        )
        dialog.setValue(0)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def run_worker(self, dialog, worker):
        watchdog = QTimer()
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(dialog.cancel)
        watchdog.start(6000)
        try:
            run_progress_worker(dialog, worker)
        finally:
            watchdog.stop()
        self.assertFalse(worker.isRunning())
        self.assertTrue(dialog.finished_job)
        self.assertFalse(dialog.isVisible())

    def test_initial_progress_and_unicode_label(self):
        dialog = self.dialog()
        label = "Processing photo 雪 with spaces.png"
        dialog.setLabelText(label)
        self.assertEqual(dialog.label.text(), label)
        self.assertEqual(dialog.label.textFormat(), Qt.PlainText)
        self.assertEqual(dialog.bar.minimum(), 0)
        self.assertEqual(dialog.bar.maximum(), 2)
        self.assertEqual(dialog.bar.value(), 0)

    def test_job_accounting_distinguishes_all_outcomes(self):
        job = JobStatus("Test", 5)
        job.start("/tmp/image 雪.png", 1)
        self.assertEqual(job.counts(), (0, 0, 0, 0, 5))
        for result in (
            {"ok": True},
            {"ok": False},
            {"cancelled": True},
            {"skipped": True},
        ):
            job.finish(result)
        self.assertEqual(job.counts(), (1, 1, 1, 1, 1))
        self.assertIn("image 雪.png", job.label())

    def test_batch_controller_shows_source_stage_and_counts(self):
        dialog = self.dialog(3)
        controller = BatchProgressController(dialog, "Test", 3)

        self.assertEqual(dialog.bar.value(), 0)
        controller.started("/tmp/folder/image 雪.png", 1)
        controller.stage_changed("Verifying image")

        self.assertIn("image 雪.png", dialog.label.text())
        self.assertEqual(dialog.source_directory.text(), "/tmp/folder")
        self.assertEqual(dialog.status_label.text(), "Verifying image")

        controller.item_finished({"ok": True})
        controller.started("/tmp/second.png", 2)
        controller.item_finished({"skipped": True})
        controller.started("/tmp/third.png", 3)
        controller.item_finished({"ok": False})

        self.assertEqual(dialog.bar.value(), 3)
        self.assertEqual(dialog.count_labels["succeeded"].text(), "1")
        self.assertEqual(dialog.count_labels["failed"].text(), "1")
        self.assertEqual(dialog.count_labels["skipped"].text(), "1")
        self.assertEqual(dialog.count_labels["remaining"].text(), "0")

    def test_cancel_requests_are_idempotent(self):
        dialog = self.dialog()
        requests = []
        dialog.canceled.connect(lambda: requests.append(True))
        dialog.cancel_button.click()
        dialog.cancel()
        dialog.reject()
        dialog.close()

        self.assertEqual(requests, [True])
        self.assertTrue(dialog.cancelling)
        self.assertFalse(dialog.cancel_button.isEnabled())
        self.assertFalse(dialog.finished_job)

    def test_success_reaches_final_progress_and_joins_worker(self):
        dialog = self.dialog()
        worker = ProbeWorker()
        values = []

        def update(value):
            values.append(value)
            dialog.setValue(value)

        worker.progressed.connect(update)
        self.run_worker(dialog, worker)

        self.assertTrue(worker.completed)
        self.assertFalse(worker.stopped)
        self.assertEqual(values, [1, 2])
        self.assertEqual(dialog.bar.value(), 2)

    def test_cancel_button_stops_worker_before_next_item(self):
        dialog = self.dialog()
        worker = ProbeWorker(hold=True)
        values = []
        worker.progressed.connect(values.append)

        QTimer.singleShot(80, dialog.cancel_button.click)
        self.run_worker(dialog, worker)

        self.assertTrue(worker.started_work)
        self.assertTrue(worker.stopped)
        self.assertFalse(worker.completed)
        self.assertEqual(values, [])

    def test_window_close_requests_cancellation_not_premature_exit(self):
        dialog = self.dialog()
        worker = ProbeWorker(hold=True)
        observations = []

        def close_window():
            dialog.close()
            observations.append((
                dialog.isVisible(),
                dialog.cancelling,
                dialog.finished_job,
            ))

        QTimer.singleShot(80, close_window)
        self.run_worker(dialog, worker)

        self.assertEqual(observations, [(True, True, False)])
        self.assertTrue(worker.stopped)

    def test_escape_requests_worker_cancellation(self):
        dialog = self.dialog()
        worker = ProbeWorker(hold=True)

        QTimer.singleShot(
            80, lambda: QTest.keyClick(dialog, Qt.Key_Escape)
        )

        self.run_worker(dialog, worker)
        self.assertTrue(worker.stopped)

    def test_cancelling_one_dialog_does_not_cancel_another(self):
        first = self.dialog()
        second = self.dialog()
        first.cancel()

        self.assertTrue(first.cancelling)
        self.assertFalse(second.cancelling)
        self.assertTrue(second.cancel_button.isEnabled())

    def test_native_busy_and_determinate_ranges(self):
        dialog = self.dialog()

        dialog.bar.setRange(0, 0)
        self.assertEqual(dialog.bar.maximum(), 0)

        dialog.bar.setRange(0, 100)
        for value in (0, 25, 75, 100):
            dialog.setValue(value)
            self.assertEqual(dialog.bar.value(), value)

    def test_video_single_item_uses_current_stage_progress(self):
        dialog = self.dialog(1)
        dialog.configureItemProgress(1, determinate=True)

        self.assertTrue(dialog.bar.isHidden())
        dialog.setCurrentItemProgress(35)
        self.assertEqual(dialog._item_progress_bar.value(), 35)

        dialog.setCurrentItemProgress(None)
        self.assertEqual(dialog._item_progress_bar.maximum(), 0)

        dialog.setCurrentItemProgress(100)
        self.assertEqual(dialog._item_progress_bar.value(), 100)

    def test_video_batch_accounting_does_not_claim_early_completion(self):
        dialog = self.dialog(3)
        dialog.configureItemProgress(3, determinate=True)
        dialog.setCurrentItemProgress(90)
        self.assertEqual(dialog.bar.value(), 0)

        dialog.setVideoBatchAccounting(2, 1, 1, 0, 0)
        self.assertEqual(dialog.bar.value(), 2)
        self.assertEqual(dialog.count_labels["remaining"].text(), "1")
        self.assertEqual(dialog.count_labels["failed"].text(), "1")

    def test_large_batch_accounting_is_exact(self):
        job = JobStatus("Large batch", 10000)

        for index in range(10000):
            job.start(f"/tmp/image-{index}.png", index + 1)
            job.finish({"ok": True})

        self.assertEqual(job.counts(), (10000, 0, 0, 0, 0))

    def test_finished_dialog_cannot_emit_new_cancellation(self):
        dialog = self.dialog()
        requests = []
        dialog.canceled.connect(lambda: requests.append(True))
        dialog.complete()
        dialog.cancel()
        dialog.reject()

        self.assertEqual(requests, [])
        self.assertTrue(dialog.finished_job)


if __name__ == "__main__":
    unittest.main()
