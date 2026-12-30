"""Focused regression tests for extracted Image Health boundaries (Assignment 86A)."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = REPO_ROOT / "src" / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))


class HealthPolicyHeadlessTests(unittest.TestCase):
    def test_policy_module_imports_without_pyside6(self):
        code = (
            "import sys\n"
            "sys.modules['PySide6'] = None\n"
            "sys.modules['PySide6.QtCore'] = None\n"
            f"sys.path.insert(0, {str(BIN_DIR)!r})\n"
            "import kim_health_policy as p\n"
            "assert p.PROFILE_KEY == 'metadata_profile'\n"
            "assert p.extension_status({'mismatch': True, 'stamp': '1'}) == 'mismatch'\n"
            "assert p.extension_status({'extension_detail': 'boom'}) == 'failure'\n"
            "assert p.is_extension_correction_eligible({\n"
            "    'mismatch': True, 'stamp': '1', 'suggested': 'jpg',\n"
            "    'integrity': 'ok', 'decode_status': 'passed', 'additional_checks': {},\n"
            "})\n"
            "assert not p.is_extension_correction_eligible({\n"
            "    'mismatch': True, 'stamp': '1', 'suggested': 'jpg',\n"
            "    'integrity': 'damaged', 'decode_status': 'passed', 'additional_checks': {},\n"
            "})\n"
            "deps = p.custom_check_dependencies({'decoding'})\n"
            "assert {'extensions', 'integrity', 'decoding'} <= deps\n"
        )
        res = subprocess.run(
            [sys.executable, "-B", "-c", code],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(res.returncode, 0, res.stderr)


class HealthModelAndWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _make_rows(self, count: int) -> list[dict]:
        return [
            {
                "path": f"/tmp/health/img_{i:05d}.jpg",
                "extension": "jpg",
                "suggested": "png" if i % 10 == 0 else "jpg",
                "mismatch": (i % 10 == 0),
                "format": "PNG" if i % 10 == 0 else "JPEG",
                "dimensions": "64×48",
                "size": 1024 + i,
                "frames": "1",
                "stamp": f"1:2:{i}",
                "integrity": "ok",
                "decode_status": "passed",
                "additional_checks": {},
                "findings": "",
            }
            for i in range(count)
        ]

    def test_model_and_filter_10000_rows_and_sorting(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QTableView
        import kim_health_model as hm
        import kim_health_policy as hp

        view = QTableView()
        model = hm.HealthInventoryModel(
            view,
            labels=hp.health_status_labels(),
            result_labels=hp.health_result_labels(),
            icons=hp.health_status_icons(),
            check_titles=hp.health_check_titles(),
        )
        proxy = hm.HealthFilterProxy(view)
        proxy.setSourceModel(model)
        view.setModel(proxy)
        view.resize(900, 400)
        view.show()

        rows = self._make_rows(10_000)
        model.append(rows)
        self.app.processEvents()
        self.assertEqual(model.rowCount(), 10_000)
        self.assertEqual(proxy.rowCount(), 10_000)

        # Problems-only filter matches every 10th row.
        proxy.set_filter("", "attention")
        self.assertEqual(proxy.rowCount(), 1_000)

        # Text filter narrows cleanly.
        proxy.set_filter("img_000", "attention")
        self.assertEqual(proxy.rowCount(), 10)

        # Reset and sort by size descending.
        proxy.set_filter("", "")
        proxy.sort(4, Qt.DescendingOrder)
        self.assertEqual(proxy.data(proxy.index(0, 0)), "img_09999.jpg")

        view.close()
        view.deleteLater()
        self.app.processEvents()

    def test_scan_worker_pre_start_cancellation_exits_cleanly(self):
        import kim_health_policy as hp
        from kim_health_scan import HealthScanWorker

        called = []
        worker = HealthScanWorker(
            None,
            "extensions",
            inputs=["/tmp/nonexistent.jpg"],
            required_checks=hp.REQUIRED_HEALTH_CHECKS,
            additional_checks={},
            selected_sources_fn=lambda inputs: (called.append(inputs) or []),
            inspect_integrity_fn=lambda *a, **kw: called.append("integrity"),
            inspect_decoding_fn=lambda r: r,
            inspect_sidecars_fn=lambda *a, **kw: None,
        )
        worker.cancel()
        worker.start()
        self.assertTrue(worker.wait(2000))
        self.assertFalse(worker.complete)
        self.assertEqual(worker.error, "")
        self.assertEqual(called, [])
        worker.deleteLater()
        self.app.processEvents()

    def test_cancel_during_each_blocking_scan_boundary(self):
        from kim_health_policy import REQUIRED_HEALTH_CHECKS
        from kim_health_scan import HealthScanWorker
        from kim_process import checkpoint

        path = "/synthetic/sample.jpg"
        for stage in ("discovery", "inspection", "delivery"):
            with self.subTest(stage=stage):
                entered = Event()
                release = Event()

                def wait_at(boundary):
                    if stage == boundary:
                        entered.set()
                        if not release.wait(3):
                            raise RuntimeError(f"{boundary} test did not release")
                        if boundary != "delivery":
                            checkpoint()

                def discover(_inputs):
                    wait_at("discovery")
                    yield path, False

                def inspect(source, **_options):
                    wait_at("inspection")
                    return {"path": source, "extension": "jpg"}

                class SingleResultQueue(Queue):
                    def put(self, item, block=True, timeout=None):
                        if timeout is not None:
                            wait_at("delivery")
                        return super().put(item, block, timeout)

                worker = HealthScanWorker(
                    None, "extensions", inputs=[path],
                    required_checks=REQUIRED_HEALTH_CHECKS,
                    additional_checks={}, selected_sources_fn=discover,
                    inspect_integrity_fn=inspect,
                    inspect_decoding_fn=lambda row: row,
                    inspect_sidecars_fn=lambda *args, **kwargs: None,
                )
                worker.results = SingleResultQueue(maxsize=1)
                sentinel = object()
                if stage == "delivery":
                    worker.results.put_nowait(sentinel)
                try:
                    worker.start()
                    self.assertTrue(entered.wait(2), f"scan never reached {stage}")
                    worker.cancel()
                    release.set()
                    self.assertTrue(worker.wait(2000))
                    self.assertFalse(worker.complete)
                    self.assertEqual(worker.error, "")
                    if stage == "delivery":
                        self.assertIs(worker.results.get_nowait(), sentinel)
                    self.assertTrue(worker.results.empty())
                finally:
                    worker.cancel()
                    release.set()
                    worker.wait()
                    worker.deleteLater()
                    self.app.processEvents()

    def test_dialog_close_uses_scan_cancellation_and_drains_thread(self):
        from PySide6.QtWidgets import QDialog
        from kim_extensions_dialog import run_selection
        from kim_health_scan import HealthScanWorker
        from kim_process import checkpoint

        entered = Event()
        release = Event()

        def inspect(_worker, candidate):
            entered.set()
            if not release.wait(3):
                raise RuntimeError("dialog test did not release inspection")
            checkpoint()
            return {"path": candidate[0]}

        def close_while_scanning(dialog):
            dialog.start_scan()
            worker = dialog.worker
            try:
                self.assertTrue(entered.wait(2))
                dialog.reject()
                self.assertTrue(dialog.closing)
                self.assertFalse(dialog.cancel.isEnabled())
                release.set()
                self.assertTrue(worker.wait(2000))
                self.assertFalse(worker.complete)
                self.assertEqual(worker.error, "")
                self.assertTrue(worker.results.empty())
            finally:
                release.set()
            return QDialog.Rejected

        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.jpg"
            source.write_bytes(b"synthetic fixture")
            with (
                patch.object(QDialog, "exec", close_while_scanning),
                patch.object(HealthScanWorker, "inspect", inspect),
                patch.object(HealthScanWorker, "cancel", autospec=True,
                             side_effect=HealthScanWorker.cancel) as cancel,
            ):
                self.assertEqual(run_selection([str(source)]), 0)
                self.assertGreaterEqual(cancel.call_count, 2)


    def test_mismatched_source_recheck_and_reviewed_correction_preserve_source(self):
        import hashlib

        from PySide6.QtGui import QImage
        from kim_extensions_dialog import build_extension_plan, inspect_integrity
        from kim_file_copy import execute_reviewed_copies
        from kim_health_policy import REQUIRED_HEALTH_CHECKS, is_extension_correction_eligible
        from kim_health_scan import HealthScanWorker
        from kim_process import open_inspection_fd
        from kim_selection import selected_sources

        def snapshot(path):
            with os.fdopen(open_inspection_fd(path), "rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
                info = os.fstat(handle.fileno())
            return digest, info.st_size, info.st_atime_ns, info.st_mtime_ns, info.st_ctime_ns

        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.jpg"
            image = QImage(16, 16, QImage.Format_RGB32)
            image.fill(0xff556677)
            self.assertTrue(image.save(str(source), "PNG"))
            # An older access time makes an accidental ordinary read observable.
            os.utime(source, ns=(1_000_000_000, source.stat().st_mtime_ns))
            original = snapshot(source)

            def scan(observations=None, *, fresh=False):
                worker = HealthScanWorker(
                    None, "extensions", observations, inputs=[str(source)],
                    required_checks=REQUIRED_HEALTH_CHECKS,
                    additional_checks={}, selected_sources_fn=selected_sources,
                    inspect_integrity_fn=inspect_integrity,
                    inspect_decoding_fn=lambda row: row,
                    inspect_sidecars_fn=lambda *args, **kwargs: None,
                )
                worker.fresh = fresh
                try:
                    worker.start()
                    self.assertTrue(worker.wait(3000))
                    self.assertTrue(worker.complete, worker.error)
                    return worker.results.get_nowait()
                finally:
                    worker.cancel()
                    worker.wait()
                    worker.deleteLater()
                    self.app.processEvents()

            first = scan()
            checked = scan({str(source): first}, fresh=True)
            self.assertTrue(is_extension_correction_eligible(first), first)
            self.assertTrue(is_extension_correction_eligible(checked), checked)
            self.assertEqual(checked["stamp"], first["stamp"])
            self.assertEqual(snapshot(source), original)
            plan = build_extension_plan([checked])
            approved = source.with_suffix(".png")
            self.assertEqual(plan["entries"][0]["target"], str(approved))
            self.assertFalse(approved.exists())
            execute_reviewed_copies(plan)
            self.assertEqual(snapshot(approved)[0], original[0])
            self.assertEqual(snapshot(source), original)



if __name__ == "__main__":
    unittest.main()
