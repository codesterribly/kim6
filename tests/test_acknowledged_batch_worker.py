"""Deterministic lifecycle qualification tests for AcknowledgedBatchWorker (PY-WORKER-01)."""

from __future__ import annotations

import os
import resource
import sys
import threading
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = REPO_ROOT / "src" / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from kim_review_ui import AcknowledgedBatchWorker


class _FunctionBatchWorker(AcknowledgedBatchWorker):
    def __init__(self, fn, *, generation=None, parent=None):
        super().__init__(parent, generation=generation)
        self._fn = fn
        self.error = None

    def run(self):
        try:
            self._fn(self)
        except Exception as exc:
            self.error = exc


class AcknowledgedBatchWorkerLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def stop_worker(self, worker):
        worker.cancel()
        self.assertTrue(worker.wait(5000), "Worker did not exit during teardown")

    def start_worker(self, worker):
        self.addCleanup(self.stop_worker, worker)
        worker.start()

    def test_inventory_admission_honors_cancel_before_start(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from kim_create_dialog import InventoryAdmissionWorker

        with TemporaryDirectory() as folder:
            path = Path(folder) / "source.png"
            path.touch()
            worker = InventoryAdmissionWorker([str(path)], [])
            worker.cancel()
            with patch("kim_create_dialog.logical_absolute", wraps=lambda item: item) as qualify:
                self.start_worker(worker)
                self.assertTrue(worker.wait(2000))
                qualify.assert_not_called()

    def test_cancel_before_first_delivery(self):
        started = threading.Event()
        gate = threading.Event()
        received = []

        def work(w):
            started.set()
            gate.wait(2.0)
            w.emit_batches(range(10), batch_size=2)

        worker = _FunctionBatchWorker(work)
        worker.batch_ready.connect(lambda b: (received.extend(b), worker.acknowledge_batch()))
        self.start_worker(worker)
        self.assertTrue(started.wait(2.0))
        worker.cancel()
        gate.set()
        self.assertTrue(worker.wait(2000))
        self.app.processEvents()
        self.assertEqual(received, [])
        self.assertEqual(worker.emitted_batches, 0)

    def test_cancel_while_awaiting_acknowledgement_wakes_immediately(self):
        delivered = threading.Event()

        def work(w):
            w.emit_batches(range(100), batch_size=4)

        worker = _FunctionBatchWorker(work)
        # Intentionally do NOT acknowledge so worker blocks in _batch_consumed.wait().
        worker.batch_ready.connect(lambda _b: delivered.set(), Qt.ConnectionType.DirectConnection)
        self.start_worker(worker)
        self.assertTrue(delivered.wait(2.0))
        t0 = time.perf_counter_ns()
        worker.cancel()
        self.assertTrue(worker.wait(2000))
        latency_ms = (time.perf_counter_ns() - t0) / 1e6
        # Must wake immediately via Event.set(), not wait for 25 ms poll timeout.
        self.assertLess(latency_ms, 15.0, f"cancel wake-up took {latency_ms:.2f} ms")
        self.assertEqual(worker.max_in_flight, 1)

    def test_cancel_during_processing_stops_cleanly(self):
        batch_seen = threading.Event()
        allow_next = threading.Event()
        received = []

        def work(w):
            for i in range(5):
                if not w.emit_batch([i]):
                    return
                allow_next.wait(2.0)

        worker = _FunctionBatchWorker(work)

        def on_batch(b):
            received.extend(b)
            batch_seen.set()
            worker.acknowledge_batch()

        worker.batch_ready.connect(on_batch, Qt.ConnectionType.DirectConnection)
        self.start_worker(worker)
        self.assertTrue(batch_seen.wait(2.0))
        worker.cancel()
        allow_next.set()
        self.assertTrue(worker.wait(2000))
        self.assertEqual(received, [0])

    def test_stale_generation_results_rejected(self):
        active_generation = 2
        accepted = []

        def work(w):
            w.emit_batches([1, 2, 3], batch_size=1)

        worker = _FunctionBatchWorker(work, generation=1)

        def on_batch(b):
            if worker.generation == active_generation:
                accepted.extend(b)
            worker.acknowledge_batch()

        worker.batch_ready.connect(on_batch, Qt.ConnectionType.DirectConnection)
        self.start_worker(worker)
        self.assertTrue(worker.wait(2000))
        self.assertEqual(accepted, [])
        self.assertEqual(worker.emitted_batches, 3)

    def test_worker_exception_does_not_hang(self):
        def work(_w):
            raise RuntimeError("boom")

        worker = _FunctionBatchWorker(work)
        self.start_worker(worker)
        self.assertTrue(worker.wait(2000))
        self.assertIsInstance(worker.error, RuntimeError)
        self.assertEqual(str(worker.error), "boom")

    def test_repeated_open_close_cycles(self):
        for gen in range(10):
            received = []

            def work(w):
                w.emit_batches(range(8), batch_size=2)

            worker = _FunctionBatchWorker(work, generation=gen)
            worker.batch_ready.connect(
                lambda b, w=worker, out=received: (out.extend(b), w.acknowledge_batch()),
                Qt.ConnectionType.DirectConnection,
            )
            try:
                worker.start()
                self.assertTrue(worker.wait(2000))
                self.assertEqual(received, list(range(8)))
                self.assertEqual(worker.max_in_flight, 1)
            finally:
                self.stop_worker(worker)
                worker.deleteLater()
        self.app.processEvents()

    def test_10000_item_bounded_ordered_delivery(self):
        total = 10_000
        received = []
        rss_before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

        def work(w):
            w.emit_batches(range(total), batch_size=128)

        worker = _FunctionBatchWorker(work)
        worker.batch_ready.connect(
            lambda b: (received.extend(b), worker.acknowledge_batch()),
            Qt.ConnectionType.DirectConnection,
        )
        t0 = time.perf_counter_ns()
        self.start_worker(worker)
        self.assertTrue(worker.wait(5000))
        elapsed_ms = (time.perf_counter_ns() - t0) / 1e6
        rss_after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

        self.assertEqual(received, list(range(total)))
        self.assertEqual(worker.max_in_flight, 1)
        # Initial item flushes immediately (deadline=0.0) for responsive first delivery.
        self.assertGreaterEqual(worker.emitted_batches, (total + 127) // 128)
        self.assertLessEqual(worker.emitted_batches, (total + 127) // 128 + 1)
        self.assertLess(elapsed_ms, 5000.0)
        self.assertLess((rss_after - rss_before) / 1024.0, 32.0)


if __name__ == "__main__":
    unittest.main()
