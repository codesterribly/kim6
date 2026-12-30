"""Single-flight backend capability discovery: concurrency, invalidation, cancellation, bounds."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/bin"))

import kim_image_encoding as encoding
import kim_metadata_execution as meta_exec
import kim_process as process
import kim_recipe_image as recipe_image
import kim_video_process as video_process


class BackendCapabilityTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kim-im02-test-")
        self.root = Path(self._tmp.name)
        self._clear_all_caches()

    def tearDown(self):
        self._clear_all_caches()
        self._tmp.cleanup()

    def _clear_all_caches(self):
        process._djxl_thread_option_supported.cache_clear()
        process._MAGICK_FORMAT_CACHE.clear()
        process._MAGICK_QUANTUM_CACHE.clear()
        video_process._FFMPEG_ENCODER_CACHE.clear()
        recipe_image._input_name_filters.cache_clear()

    def test_single_flight_concurrent_cold_starts(self):
        workers = 4

        # 1. djxl
        if shutil.which("djxl"):
            barrier = threading.Barrier(workers)
            calls = 0
            lock = threading.Lock()
            real_run = process.run_process

            def count_djxl(*a, **kw):
                nonlocal calls
                with lock:
                    calls += 1
                return real_run(*a, **kw)

            with patch.object(process, "run_process", side_effect=count_djxl):
                def w(_):
                    barrier.wait()
                    return process.djxl_thread_option_supported("djxl")
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    vals = list(pool.map(w, range(workers)))
            self.assertEqual(calls, 1)
            self.assertEqual(len(set(vals)), 1)

        # 2. ImageMagick format registry + quantum
        if shutil.which("magick"):
            for label, fn in [
                ("format", lambda: encoding.magick_format_registry().supports("JPEG", "read")),
                ("quantum", meta_exec._native_quantum_supported),
            ]:
                self._clear_all_caches()
                barrier = threading.Barrier(workers)
                calls = 0
                lock = threading.Lock()
                real_run = process.run_process

                def count_im(*a, **kw):
                    nonlocal calls
                    with lock:
                        calls += 1
                    return real_run(*a, **kw)

                with patch.object(process, "run_process", side_effect=count_im):
                    def w(_):
                        barrier.wait()
                        return fn()
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        vals = list(pool.map(w, range(workers)))
                self.assertEqual(calls, 1, f"{label} spawned {calls} probes")
                self.assertEqual(len(set(vals)), 1)

        # 3. FFmpeg encoders
        if shutil.which("ffmpeg"):
            barrier = threading.Barrier(workers)
            calls = 0
            lock = threading.Lock()
            real_run = video_process.run_bounded_process

            def count_ff(*a, **kw):
                nonlocal calls
                with lock:
                    calls += 1
                return real_run(*a, **kw)

            with patch.object(video_process, "run_bounded_process", side_effect=count_ff):
                def w(_):
                    barrier.wait()
                    return len(video_process.ffmpeg_video_encoders())
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    vals = list(pool.map(w, range(workers)))
            self.assertEqual(calls, 1)
            self.assertEqual(len(set(vals)), 1)

    def test_different_keys_do_not_serialize(self):
        cache = process.SingleFlightCapabilityCache(maxsize=4)
        entered = threading.Barrier(2, timeout=2.0)

        def probe(label):
            entered.wait()
            return label

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(cache.get_or_probe, "k1", lambda: probe("v1"))
            f2 = pool.submit(cache.get_or_probe, "k2", lambda: probe("v2"))
            self.assertEqual((f1.result(timeout=3), f2.result(timeout=3)), ("v1", "v2"))

    def test_executable_and_config_env_invalidation(self):
        bin_a = self.root / "bin_a"
        bin_b = self.root / "bin_b"
        bin_a.mkdir()
        bin_b.mkdir()

        magick_a = bin_a / "magick"
        magick_a.write_text("#!/bin/sh\necho 'Version: ImageMagick 7.1 Q16 x86_64'\n", encoding="utf-8")
        magick_a.chmod(0o755)

        magick_b = bin_b / "magick"
        magick_b.write_text("#!/bin/sh\necho 'Version: ImageMagick 7.1 Q16-HDRI x86_64'\n", encoding="utf-8")
        magick_b.chmod(0o755)

        with patch.dict(os.environ, {"PATH": f"{bin_a}:{os.environ.get('PATH', '')}"}):
            self.assertTrue(meta_exec._native_quantum_supported())

        with patch.dict(os.environ, {"PATH": f"{bin_b}:{os.environ.get('PATH', '')}"}):
            self.assertFalse(meta_exec._native_quantum_supported())

        # Config env invalidation for magick_format_registry
        calls = 0
        fake_res = subprocess.CompletedProcess(["magick"], 0, stdout="JPEG* JPEG rw- JPEG\n", stderr="")

        def fake_run(*a, **kw):
            nonlocal calls
            calls += 1
            return fake_res

        with patch.object(process, "run_process", side_effect=fake_run):
            with patch.dict(os.environ, {"PATH": str(bin_a), "MAGICK_CONFIGURE_PATH": "/tmp/cfg1"}):
                self.assertTrue(encoding.magick_format_registry().supports("JPEG", "read"))
                self.assertTrue(encoding.magick_format_registry().supports("JPEG", "read"))
                self.assertEqual(calls, 1)
            with patch.dict(os.environ, {"PATH": str(bin_a), "MAGICK_CONFIGURE_PATH": "/tmp/cfg2"}):
                self.assertTrue(encoding.magick_format_registry().supports("JPEG", "read"))
                self.assertEqual(calls, 2)

    def test_negative_caching_vs_transient_failure_recovery(self):
        fake_bin = self.root / "fake_djxl_bin"
        fake_bin.mkdir()
        fake_djxl = fake_bin / "djxl"
        fake_djxl.write_text("#!/bin/sh\necho 'usage: djxl'\n", encoding="utf-8")
        fake_djxl.chmod(0o755)

        # 1. Successful negative capability (rc=0, no --num_threads) IS cached
        calls = 0
        real_run = process.run_process

        def count_run(*a, **kw):
            nonlocal calls
            calls += 1
            return real_run(*a, **kw)

        with patch.dict(os.environ, {"PATH": str(fake_bin)}), \
             patch.object(process, "run_process", side_effect=count_run):
            self.assertFalse(process.djxl_thread_option_supported("djxl"))
            self.assertFalse(process.djxl_thread_option_supported("djxl"))
            self.assertEqual(calls, 1)

        # 2. Failed probe (rc=1) is NOT cached; subsequent call recovers
        self._clear_all_caches()
        attempt = 0

        def flaky_run(*a, **kw):
            nonlocal attempt
            attempt += 1
            if attempt == 1:
                return subprocess.CompletedProcess(a[0], 1, stdout=b"", stderr=b"boom")
            return subprocess.CompletedProcess(a[0], 0, stdout=b"--num_threads", stderr=b"")

        with patch.dict(os.environ, {"PATH": str(fake_bin)}), \
             patch.object(process, "run_process", side_effect=flaky_run):
            self.assertFalse(process.djxl_thread_option_supported("djxl"))
            self.assertTrue(process.djxl_thread_option_supported("djxl"))
            self.assertEqual(attempt, 2)

        # 3. _input_name_filters does NOT permanently cache empty failure
        self._clear_all_caches()
        magick_fake = fake_bin / "magick"
        magick_fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        magick_fake.chmod(0o755)
        f_attempt = 0

        def flaky_im(*a, **kw):
            nonlocal f_attempt
            f_attempt += 1
            if f_attempt == 1:
                return subprocess.CompletedProcess(a[0], 1, stdout="", stderr="err")
            return subprocess.CompletedProcess(a[0], 0, stdout="JPEG* JPEG rw- JPEG\n", stderr="")

        with patch.dict(os.environ, {"PATH": str(fake_bin)}), \
             patch.object(process, "run_process", side_effect=flaky_im):
            first = recipe_image._input_name_filters()
            self.assertEqual(recipe_image._input_name_filters.cache_info().currsize, 0)
            second = recipe_image._input_name_filters()
            self.assertGreater(len(second), len(first))
            self.assertEqual(recipe_image._input_name_filters.cache_info().currsize, 1)

    def test_waiter_cancellation_and_leader_failure_recovery(self):
        cache = process.SingleFlightCapabilityCache(maxsize=4)
        leader_started = threading.Event()
        release_leader = threading.Event()

        def slow_probe():
            leader_started.set()
            release_leader.wait(timeout=3.0)
            return "ok"

        cancel_waiter = threading.Event()

        def run_leader():
            return cache.get_or_probe("k", slow_probe)

        def run_waiter():
            leader_started.wait(timeout=2.0)
            with process.inspection_context(cancelled=cancel_waiter.is_set):
                return cache.get_or_probe("k", slow_probe)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_leader = pool.submit(run_leader)
            f_waiter = pool.submit(run_waiter)
            time.sleep(0.08)
            cancel_waiter.set()
            with self.assertRaises(process.ProcessCancelled):
                f_waiter.result(timeout=2.0)
            release_leader.set()
            self.assertEqual(f_leader.result(timeout=2.0), "ok")

        # Leader fails -> waiter recovers without being stranded
        cache.clear()
        started2 = threading.Event()
        fail_first = [True]

        def leader_fails_waiter_succeeds():
            if fail_first[0]:
                fail_first[0] = False
                started2.set()
                time.sleep(0.08)
                raise ValueError("transient leader failure")
            return "recovered"

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(cache.get_or_probe, "k2", leader_fails_waiter_succeeds)
            started2.wait(timeout=2.0)
            f2 = pool.submit(cache.get_or_probe, "k2", leader_fails_waiter_succeeds)
            with self.assertRaises(ValueError):
                f1.result(timeout=2.0)
            self.assertEqual(f2.result(timeout=2.0), "recovered")

    def test_cache_bounds_and_no_import_cycle(self):
        cache = process.SingleFlightCapabilityCache(maxsize=3)
        for i in range(6):
            cache.get_or_probe(f"k{i}", lambda v=i: v)
        self.assertEqual(len(cache), 3)

        # Fresh Python process verifying kim_process does not import upper modules
        res = subprocess.run(
            [
                sys.executable, "-B", "-c",
                "import sys, kim_process; "
                "assert 'kim_image_encoding' not in sys.modules; "
                "assert 'kim_video_process' not in sys.modules; "
                "assert 'kim_metadata_execution' not in sys.modules",
            ],
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src/bin")},
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(res.returncode, 0)

    def test_module_owned_cache_init_and_no_dict_equality(self):
        # Module-owned caches exist immediately upon fresh import without lazy race,
        # kim_image_encoding remains headless (no PySide6 import), and caches do
        # not compare equal to plain dicts.
        res = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys, kim_image_encoding as e; "
                "assert not any(m == 'PySide6' or m.startswith('PySide6.') for m in sys.modules); "
                "assert not hasattr(e, '_magick_caches'); "
                "import kim_process as p; "
                "assert isinstance(p._MAGICK_FORMAT_CACHE, p.SingleFlightCapabilityCache); "
                "assert isinstance(p._MAGICK_QUANTUM_CACHE, p.SingleFlightCapabilityCache); "
                "assert p._MAGICK_FORMAT_CACHE != {}",
            ],
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src/bin")},
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(res.returncode, 0)

    def test_format_registry_is_immutable(self):
        reg = encoding.FormatRegistry.parse("JPEG* JPEG rw- JPEG\nPNG* PNG r-- PNG\n")
        self.assertTrue(reg.supports("JPEG", "write"))
        with self.assertRaises(TypeError):
            reg._modes["PNG"] = "rw+"
        with self.assertRaises(AttributeError):
            reg._modes = {}
        with self.assertRaises(AttributeError):
            del reg._modes
        with self.assertRaises(AttributeError):
            reg.extra = 123

    def test_symlink_invocation_preserves_argv0_and_retargeting_invalidates(self):
        bin_dir = self.root / "symbin"
        bin_dir.mkdir()
        target_a = self.root / "tool_a.sh"
        target_b = self.root / "tool_b.sh"
        # Prints argv[0] basename check: succeeds with JPEG rw- only if invoked as 'magick'.
        target_a.write_text(
            '#!/bin/sh\n'
            'if [ "$(basename "$0")" != "magick" ]; then echo "WRONG_ARGV0:$0" >&2; exit 2; fi\n'
            'echo "JPEG* JPEG rw- JPEG"\n'
        )
        target_b.write_text(
            '#!/bin/sh\n'
            'if [ "$(basename "$0")" != "magick" ]; then echo "WRONG_ARGV0:$0" >&2; exit 2; fi\n'
            'echo "PNG* PNG rw- PNG"\n'
        )
        target_a.chmod(0o755)
        target_b.chmod(0o755)

        link = bin_dir / "magick"
        link.symlink_to(target_a)

        with patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}):
            reg_a = encoding.magick_format_registry()
            self.assertTrue(reg_a.supports("JPEG", "write"))
            self.assertFalse(reg_a.supports("PNG", "write"))

            # Retarget symlink to target_b -> must invalidate cache and preserve argv[0].
            link.unlink()
            link.symlink_to(target_b)
            reg_b = encoding.magick_format_registry()
            self.assertFalse(reg_b.supports("JPEG", "write"))
            self.assertTrue(reg_b.supports("PNG", "write"))

    def test_timeout_and_process_cancelled_across_migrated_consumers(self):
        import kim_icon_core as icon_core

        timeout_exc = subprocess.TimeoutExpired(["magick", "-list", "format"], 10)
        with patch.object(process, "run_process", side_effect=timeout_exc):
            # Quantum returns False on timeout without caching.
            self.assertFalse(encoding.magick_native_quantum_supported())
            self.assertEqual(len(process._MAGICK_QUANTUM_CACHE), 0)
            # Recipe encoder_capabilities translates timeout to RecipeError without caching.
            with self.assertRaises(recipe_image.RecipeError):
                recipe_image.encoder_capabilities()
            # Recipe _input_name_filters falls back cleanly without caching.
            real_which = shutil.which
            with patch.object(
                shutil, "which",
                side_effect=lambda cmd, *a, **kw: None if cmd == "djxl" else real_which(cmd, *a, **kw),
            ):
                self.assertEqual(
                    recipe_image.input_name_filters(),
                    ["All Supported Images ()", "All Files (*)"],
                )
            # Independent djxl decoder remains available even when ImageMagick times out.
            with patch.object(
                shutil, "which",
                side_effect=lambda cmd, *a, **kw: "/usr/bin/djxl" if cmd == "djxl" else real_which(cmd, *a, **kw),
            ):
                self.assertEqual(
                    recipe_image.input_name_filters(),
                    ["All Supported Images (*.jxl)", "JPEG XL Images (*.jxl)", "All Files (*)"],
                )
            self.assertEqual(len(process._MAGICK_FORMAT_CACHE), 0)

        # FFmpeg timeout translates to ValueError without caching.
        with patch.object(video_process, "run_bounded_process", side_effect=subprocess.TimeoutExpired(["ffmpeg"], 30)):
            with self.assertRaises(ValueError):
                video_process.ffmpeg_video_encoders()
            self.assertEqual(len(video_process._FFMPEG_ENCODER_CACHE), 0)

        # ProcessCancelled propagates cleanly through all migrated consumers.
        with process.inspection_context(cancelled=lambda: True):
            with self.assertRaises(process.ProcessCancelled):
                encoding.magick_format_registry()
            with self.assertRaises(process.ProcessCancelled):
                encoding.magick_native_quantum_supported()
            with self.assertRaises(process.ProcessCancelled):
                recipe_image.encoder_capabilities()
            with self.assertRaises(process.ProcessCancelled):
                recipe_image.input_name_filters()

    def test_recipe_scope_respects_backend_identity_change(self):
        backend_a = ("/usr/bin/magick", "/usr/bin/magick", 1, 10, 100, 1, 1, ())
        backend_b = ("/usr/bin/magick", "/usr/bin/magick", 1, 20, 200, 2, 2, ())
        active = [backend_a]
        res_a = subprocess.CompletedProcess(["magick"], 0, "JPEG* JPEG rw- JPEG\n", "")
        res_b = subprocess.CompletedProcess(["magick"], 0, "PNG* PNG rw- PNG\n", "")

        with patch.object(encoding, "magick_backend_identity", side_effect=lambda: active[0]), \
             patch.object(process, "run_process", side_effect=[res_a, res_b]):
            with recipe_image.checked_input_headers({}):
                r1 = recipe_image.encoder_capabilities()
                self.assertTrue(r1.supports("JPEG", "write"))
                active[0] = backend_b
                r2 = recipe_image.encoder_capabilities()
                self.assertTrue(r2.supports("PNG", "write"))
                self.assertFalse(r2.supports("JPEG", "write"))

    def test_waiter_revalidates_identity_after_leader_success_and_failure(self):
        # 1. Leader succeeds, but backend identity changes before waiter returns -> waiter fails closed.
        cache = process.SingleFlightCapabilityCache(maxsize=4)
        leader_in = threading.Event()
        release_leader = threading.Event()
        leader_ok = [True]
        waiter_ok = [True]

        def leader_probe():
            leader_in.set()
            release_leader.wait(timeout=5)
            return "val_old"

        def run_leader():
            return cache.get_or_probe("k1", leader_probe, revalidate=lambda: leader_ok[0])

        def run_waiter():
            leader_in.wait(timeout=5)
            return cache.get_or_probe("k1", lambda: "never", revalidate=lambda: waiter_ok[0])

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_leader = pool.submit(run_leader)
            f_waiter = pool.submit(run_waiter)
            leader_in.wait(timeout=5)
            # Wait briefly so waiter is blocked on slot.done.wait(...)
            time.sleep(0.05)
            # Simulate backend identity changing for waiter right as leader completes.
            waiter_ok[0] = False
            release_leader.set()
            self.assertEqual(f_leader.result(timeout=5), "val_old")
            with self.assertRaisesRegex(ValueError, "Backend identity changed while waiting"):
                f_waiter.result(timeout=5)

        # 2. Leader fails, and backend identity changed while waiter was waiting -> waiter does NOT retry under stale key.
        cache2 = process.SingleFlightCapabilityCache(maxsize=4)
        leader2_in = threading.Event()
        release_leader2 = threading.Event()
        waiter2_ok = [True]
        waiter2_probed = [0]

        def failing_leader():
            leader2_in.set()
            release_leader2.wait(timeout=5)
            raise ValueError("leader failed")

        def waiter2_probe():
            waiter2_probed[0] += 1
            return "should_not_run"

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_l2 = pool.submit(lambda: cache2.get_or_probe("k2", failing_leader, revalidate=lambda: True))
            f_w2 = pool.submit(lambda: (leader2_in.wait(timeout=5), cache2.get_or_probe("k2", waiter2_probe, revalidate=lambda: waiter2_ok[0]))[1])
            leader2_in.wait(timeout=5)
            time.sleep(0.05)
            waiter2_ok[0] = False
            release_leader2.set()
            with self.assertRaises(ValueError):
                f_l2.result(timeout=5)
            with self.assertRaisesRegex(ValueError, "Backend identity changed while waiting"):
                f_w2.result(timeout=5)
        self.assertEqual(waiter2_probed[0], 0)
        self.assertEqual(len(cache2), 0)

    def test_empty_or_malformed_magick_listing_does_not_poison_cache(self):
        fake_backend = ("/usr/bin/magick", "/usr/bin/magick", 1, 99, 100, 1, 1, ())
        responses = [
            subprocess.CompletedProcess(["magick"], 0, "", ""),
            subprocess.CompletedProcess(["magick"], 0, "not a valid format table\n", ""),
            subprocess.CompletedProcess(["magick"], 0, "JPEG* JPEG rw- JPEG\n", ""),
        ]
        with patch.object(encoding, "magick_backend_identity", return_value=fake_backend), \
             patch.object(process, "run_process", side_effect=responses) as run_mock:
            with self.assertRaisesRegex(ValueError, "empty or malformed"):
                encoding.magick_format_registry()
            self.assertEqual(len(process._MAGICK_FORMAT_CACHE), 0)

            with self.assertRaisesRegex(ValueError, "empty or malformed"):
                encoding.magick_format_registry()
            self.assertEqual(len(process._MAGICK_FORMAT_CACHE), 0)

            # Valid listing with negative capability (AVIF absent) IS cached.
            reg1 = encoding.magick_format_registry()
            reg2 = encoding.magick_format_registry()
            self.assertTrue(reg1.supports("JPEG", "write"))
            self.assertFalse(reg1.supports("AVIF", "write"))
            self.assertIs(reg1, reg2)
            self.assertEqual(len(process._MAGICK_FORMAT_CACHE), 1)
            self.assertEqual(run_mock.call_count, 3)


if __name__ == "__main__":
    unittest.main()
