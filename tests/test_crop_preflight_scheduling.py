"""Focused admission contract for standalone Crop preflight."""
import os
from pathlib import Path
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/bin'))

import kim_crop_standalone as crop
from kim_recipe_core import PreviewRow


class CropPreflightSchedulingTests(unittest.TestCase):
    def test_inspection_admission_is_bounded_and_results_keep_source_indices(self):
        active = 0
        peak = 0
        real_executor = ThreadPoolExecutor

        class CountedFuture:
            def __init__(self, future):
                self.future = future
                self.observed = False

            def result(self, *args, **kwargs):
                nonlocal active
                try:
                    return self.future.result(*args, **kwargs)
                finally:
                    if not self.observed:
                        self.observed = True
                        active -= 1

            def cancel(self):
                nonlocal active
                cancelled = self.future.cancel()
                if cancelled and not self.observed:
                    self.observed = True
                    active -= 1
                return cancelled

        class CountedExecutor:
            def __init__(self, *args, **kwargs):
                self.executor = real_executor(*args, **kwargs)

            def submit(self, *args, **kwargs):
                nonlocal active, peak
                active += 1
                peak = max(peak, active)
                return CountedFuture(self.executor.submit(*args, **kwargs))

            def shutdown(self, *args, **kwargs):
                return self.executor.shutdown(*args, **kwargs)

            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.shutdown(wait=True)

        def inspect(_recipe, source, *, index=1, **_kwargs):
            selected = [source]
            start_index = index
            time.sleep(0.001 if start_index % 3 else 0.003)
            return PreviewRow(str(selected[0]), properties={'index': start_index}), False

        files = [f'/synthetic/source-{index}.jpg' for index in range(64)]
        worker = crop.CropPreflight({'id': 'crop'}, files)
        with patch('concurrent.futures.ThreadPoolExecutor', CountedExecutor), \
                patch.object(crop, 'inspect_review_source', side_effect=inspect):
            worker.run()

        self.assertEqual(worker.error, '')
        self.assertEqual(peak, 3)
        self.assertEqual(active, 0)
        self.assertEqual([row.source for row in worker.rows], files)
        self.assertEqual([row.properties['index'] for row in worker.rows],
                         list(range(1, len(files) + 1)))

    def test_interruption_stops_admission_and_joins_owned_inspections(self):
        from threading import Lock

        files = [f'/synthetic/source-{index}.jpg' for index in range(64)]
        worker = crop.CropPreflight({'id': 'crop'}, files)
        started = []
        finished = []
        lock = Lock()

        def inspect(_recipe, source, *, index=1, **_kwargs):
            selected = [source]
            start_index = index
            with lock:
                started.append(start_index)
            if start_index == 1:
                worker.requestInterruption()
            time.sleep(0.005)
            with lock:
                finished.append(start_index)
            return PreviewRow(str(selected[0])), False

        with patch.object(crop, 'inspect_review_source', side_effect=inspect):
            worker.start()
            self.assertTrue(worker.wait(5000))

        self.assertIn('cancelled', worker.error.lower())
        self.assertEqual(worker.rows, [])
        self.assertLess(len(started), len(files))
        self.assertEqual(sorted(started), sorted(finished))

    def test_unexpected_inspection_error_reaches_review_worker(self):
        files = ['/synthetic/one.jpg', '/synthetic/two.jpg',
                 '/synthetic/three.jpg']
        worker = crop.CropPreflight({'id': 'crop'}, files)

        def inspect(_recipe, source, *, index=1, **_kwargs):
            selected = [source]
            start_index = index
            if start_index == 2:
                raise ValueError('synthetic inspection failure')
            return PreviewRow(str(selected[0])), False

        with patch.object(crop, 'inspect_review_source', side_effect=inspect):
            worker.run()

        self.assertEqual(worker.error, 'synthetic inspection failure')
        self.assertEqual(worker.rows, [])
