"""Focused regression tests for kim_recipe_core.ordered_review_inspections()."""

import contextvars
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/bin"))

import kim_process
import kim_recipe_core


class RecipeReviewSchedulerTests(unittest.TestCase):

    def test_selection_order_and_bounded_admission(self):
        files = [f"/tmp/item-{i}.jpg" for i in range(6)]
        lock = threading.Lock()
        active = 0
        max_active = 0
        started = []
        completed = []

        def inspect(index, source):
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
            try:
                # Reverse completion timing to prove selection order is preserved.
                time.sleep(0.03 if index % 2 == 0 else 0.005)
                return ("ok", index, source)
            finally:
                with lock:
                    active -= 1

        results = list(
            kim_recipe_core.ordered_review_inspections(
                files,
                inspect,
                cancelled=lambda: False,
                workers=2,
                started=lambda idx, src: started.append((idx, src)),
                completed=lambda idx, res: completed.append((idx, res)),
            )
        )

        self.assertEqual([idx for idx, _ in results], [0, 1, 2, 3, 4, 5])
        self.assertEqual([idx for idx, _ in started], [0, 1, 2, 3, 4, 5])
        self.assertEqual([idx for idx, _ in completed], [0, 1, 2, 3, 4, 5])
        self.assertLessEqual(max_active, 2)
        self.assertEqual(active, 0)

    def test_psd_and_psb_are_serialized(self):
        files = [
            "/tmp/a.psd",
            "/tmp/b.psb",
            "/tmp/c.psd",
            "/tmp/d.jpg",
        ]
        lock = threading.Lock()
        active_psd = 0
        max_active_psd = 0

        def inspect(index, source):
            nonlocal active_psd, max_active_psd
            is_psd = Path(source).suffix.lower() in (".psd", ".psb")
            if is_psd:
                with lock:
                    active_psd += 1
                    max_active_psd = max(max_active_psd, active_psd)
            try:
                time.sleep(0.03 if is_psd else 0.005)
                return source
            finally:
                if is_psd:
                    with lock:
                        active_psd -= 1

        results = list(
            kim_recipe_core.ordered_review_inspections(
                files,
                inspect,
                cancelled=lambda: False,
                workers=3,
            )
        )

        self.assertEqual([src for _, src in results], files)
        self.assertEqual(max_active_psd, 1)

    def test_contextvars_and_worker_caches_are_propagated(self):
        marker = contextvars.ContextVar("recipe_test_marker", default=None)
        token = marker.set("propagated")
        seen_context = []
        seen_header_caches = set()
        overlay_policies = []
        logo_entries = []
        lock = threading.Lock()

        from contextlib import contextmanager

        @contextmanager
        def fake_headers(cache):
            with lock:
                seen_header_caches.add(id(cache))
            yield

        @contextmanager
        def fake_overlay(omit):
            with lock:
                overlay_policies.append(omit)
            yield

        @contextmanager
        def fake_logos():
            with lock:
                logo_entries.append(True)
            yield

        try:
            with (
                patch("kim_recipe_image.checked_input_headers", fake_headers),
                patch("kim_recipe_image.standalone_overlay_metadata_policy", fake_overlay),
                patch("kim_image_ops.logo_inspections", fake_logos),
            ):
                def inspect(index, source):
                    with lock:
                        seen_context.append(marker.get())
                    return index

                results = list(
                    kim_recipe_core.ordered_review_inspections(
                        ["/tmp/1.jpg", "/tmp/2.jpg", "/tmp/3.jpg"],
                        inspect,
                        cancelled=lambda: False,
                        workers=2,
                        omit_overlay_metadata=True,
                    )
                )
        finally:
            marker.reset(token)

        self.assertEqual(results, [(0, 0), (1, 1), (2, 2)])
        self.assertEqual(seen_context, ["propagated", "propagated", "propagated"])
        self.assertGreaterEqual(len(seen_header_caches), 1)
        self.assertLessEqual(len(seen_header_caches), 2)
        self.assertEqual(overlay_policies, [True, True, True])
        self.assertEqual(len(logo_entries), 3)

    def test_cancellation_settles_started_and_invokes_completed_once(self):
        files = [f"/tmp/cancel-{i}.jpg" for i in range(5)]
        cancel_flag = threading.Event()
        both_started = threading.Event()
        started_lock = threading.Lock()
        started_indices = []
        completed_indices = []
        worker_saw_cancelled = {}

        def inspect(index, source):
            with started_lock:
                started_indices.append(index)
                if index in (0, 1) and len(started_indices) >= 2:
                    both_started.set()
            if index in (0, 1):
                both_started.wait(timeout=1.0)
                cancel_flag.set()
                time.sleep(0.02)
            worker_saw_cancelled[index] = kim_process.cancelled()
            return f"done-{index}"

        def on_completed(index, result):
            completed_indices.append((index, result))

        delivered = list(
            kim_recipe_core.ordered_review_inspections(
                files,
                inspect,
                cancelled=cancel_flag.is_set,
                workers=2,
                completed=on_completed,
            )
        )

        self.assertEqual(delivered, [])
        # Only the initially admitted workers (0, 1) should have started.
        self.assertEqual(sorted(started_indices), [0, 1])
        # Started work that finished cleanly must be reported to completed() once.
        self.assertEqual(sorted(completed_indices), [(0, "done-0"), (1, "done-1")])
        self.assertTrue(all(worker_saw_cancelled[i] for i in (0, 1)))

    def test_failed_worker_is_not_reported_to_completed(self):
        files = ["/tmp/ok-0.jpg", "/tmp/fail-1.jpg", "/tmp/ok-2.jpg"]
        completed_indices = []
        second_started = threading.Event()

        def inspect(index, source):
            if index == 1:
                second_started.set()
                raise RuntimeError("boom")
            second_started.wait(timeout=0.5)
            time.sleep(0.02)
            return f"res-{index}"

        with self.assertRaisesRegex(RuntimeError, "boom"):
            list(
                kim_recipe_core.ordered_review_inspections(
                    files,
                    inspect,
                    cancelled=lambda: False,
                    workers=2,
                    completed=lambda idx, res: completed_indices.append((idx, res)),
                )
            )

        self.assertNotIn(1, [idx for idx, _ in completed_indices])
        self.assertIn((0, "res-0"), completed_indices)

    def test_empty_and_serial_paths(self):
        started = []
        completed = []

        self.assertEqual(
            list(
                kim_recipe_core.ordered_review_inspections(
                    [],
                    lambda i, s: s,
                    cancelled=lambda: False,
                    workers=3,
                    started=lambda i, s: started.append(i),
                    completed=lambda i, r: completed.append(i),
                )
            ),
            [],
        )
        self.assertEqual(started, [])
        self.assertEqual(completed, [])

        results = list(
            kim_recipe_core.ordered_review_inspections(
                ["/tmp/only.jpg"],
                lambda i, s: f"serial-{i}",
                cancelled=lambda: False,
                workers=1,
                started=lambda i, s: started.append(i),
                completed=lambda i, r: completed.append(i),
            )
        )
        self.assertEqual(results, [(0, "serial-0")])
        self.assertEqual(started, [0])
        self.assertEqual(completed, [0])

    def test_cancel_while_waiting_for_psd_lock(self):
        files = ["/tmp/first.psd", "/tmp/waiting.psd", "/tmp/never.psd"]
        cancel_flag = threading.Event()
        first_entered = threading.Event()
        release_first = threading.Event()
        entered_second = threading.Event()
        second_saw_cancelled = []
        started = []
        completed = []
        order = []

        def inspect(index, source):
            order.append(("enter", index))
            if index == 0:
                first_entered.set()
                release_first.wait(timeout=2.0)
                return f"psd-{index}"
            if index == 1:
                entered_second.set()
                second_saw_cancelled.append(kim_process.cancelled())
                # Simulate protected inspection returning cancelled without opening source.
                return f"cancelled-{index}"
            return f"unexpected-{index}"

        results = []
        def run_consumer():
            for item in kim_recipe_core.ordered_review_inspections(
                files,
                inspect,
                cancelled=cancel_flag.is_set,
                workers=2,
                started=lambda i, s: started.append(i),
                completed=lambda i, r: completed.append((i, r)),
            ):
                results.append(item)

        consumer = threading.Thread(target=run_consumer)
        consumer.start()
        self.assertTrue(first_entered.wait(timeout=1.0))
        # Give worker 1 time to block on photoshop_lock, then cancel.
        time.sleep(0.05)
        cancel_flag.set()
        self.assertTrue(entered_second.wait(timeout=1.0))
        release_first.set()
        consumer.join(timeout=2.0)

        self.assertFalse(consumer.is_alive())
        self.assertEqual(results, [])
        self.assertEqual(second_saw_cancelled, [True])
        self.assertEqual(sorted(completed), [(0, "psd-0"), (1, "cancelled-1")])
        self.assertNotIn(("enter", 2), order)

    def test_cancel_while_real_subprocess_running_settles_cleanly(self):
        files = ["/tmp/slow-0.jpg", "/tmp/never-1.jpg"]
        cancel_flag = threading.Event()
        started_proc = threading.Event()
        outcomes = []
        completed = []

        def inspect(index, source):
            if index == 0:
                started_proc.set()
                return kim_process.run_process(
                    [sys.executable, "-c", "import time; time.sleep(30)"],
                    timeout=30,
                )
            return f"should-not-run-{index}"

        t0 = time.monotonic()

        def run_consumer():
            try:
                for item in kim_recipe_core.ordered_review_inspections(
                    files,
                    inspect,
                    cancelled=cancel_flag.is_set,
                    workers=1,
                    completed=lambda i, r: completed.append((i, r)),
                ):
                    outcomes.append(item)
            except kim_process.ProcessCancelled:
                outcomes.append("cancelled-exc")

        def run_with_context():
            with kim_process.inspection_context(cancelled=cancel_flag.is_set):
                run_consumer()

        consumer = threading.Thread(target=run_with_context)
        consumer.start()
        self.assertTrue(started_proc.wait(timeout=1.0))
        time.sleep(0.05)
        cancel_flag.set()
        consumer.join(timeout=3.0)
        elapsed = time.monotonic() - t0

        self.assertFalse(consumer.is_alive())
        self.assertLess(elapsed, 3.0)
        self.assertEqual(outcomes, ["cancelled-exc"])
        self.assertEqual(completed, [])

    def test_cancel_while_parallel_worker_subprocess_running_settles(self):
        files = ["/tmp/slow-0.jpg", "/tmp/slow-1.jpg", "/tmp/never-2.jpg"]
        cancel_flag = threading.Event()
        proc_started = threading.Event()
        lock = threading.Lock()
        entered = []
        completed = []
        caught = []

        def inspect(index, source):
            with lock:
                entered.append(index)
                if len(entered) == 1:
                    proc_started.set()
            if index == 0:
                kim_process.run_process(
                    [sys.executable, "-c", "import time; time.sleep(30)"],
                    timeout=30,
                )
            return f"ok-{index}"

        t0 = time.monotonic()

        def run_consumer():
            try:
                list(
                    kim_recipe_core.ordered_review_inspections(
                        files,
                        inspect,
                        cancelled=cancel_flag.is_set,
                        workers=2,
                        completed=lambda i, r: completed.append((i, r)),
                    )
                )
            except kim_process.ProcessCancelled:
                caught.append("ProcessCancelled")

        consumer = threading.Thread(target=run_consumer)
        consumer.start()
        self.assertTrue(proc_started.wait(timeout=1.0))
        time.sleep(0.08)
        cancel_flag.set()
        consumer.join(timeout=3.0)
        elapsed = time.monotonic() - t0

        self.assertFalse(consumer.is_alive())
        self.assertLess(elapsed, 3.0)
        self.assertEqual(caught, ["ProcessCancelled"])
        self.assertNotIn(2, entered)
        # Worker 1 succeeded cleanly and must still be reported once to completed();
        # worker 0 was cancelled and must not be reported to completed().
        self.assertEqual(completed, [(1, "ok-1")])

    def test_cancel_after_partial_completion_no_duplicates_or_lost_results(self):
        files = [f"/tmp/p-{i}.jpg" for i in range(5)]
        cancel_flag = threading.Event()
        started = []
        completed = []
        delivered = []
        second_done = threading.Event()

        def inspect(index, source):
            if index == 1:
                time.sleep(0.03)
                second_done.set()
            return f"res-{index}"

        for index, result in kim_recipe_core.ordered_review_inspections(
            files,
            inspect,
            cancelled=cancel_flag.is_set,
            workers=2,
            started=lambda i, s: started.append(i),
            completed=lambda i, r: completed.append((i, r)),
        ):
            delivered.append((index, result))
            if index == 0:
                cancel_flag.set()
                second_done.wait(timeout=1.0)

        self.assertEqual(delivered, [(0, "res-0")])
        # Every index passed to completed() must appear at most once.
        completed_indices = [i for i, _ in completed]
        self.assertEqual(len(completed_indices), len(set(completed_indices)))
        # Both index 0 (delivered) and index 1 (already started & finished) must be reported.
        self.assertIn((0, "res-0"), completed)
        self.assertIn((1, "res-1"), completed)
        # Later unstarted items must never be started or completed.
        self.assertTrue(all(i <= 2 for i in started))


if __name__ == "__main__":
    unittest.main()
