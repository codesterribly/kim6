"""Resource-aware concurrent Compression: equivalence, artifact reuse, and safety."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/bin"))

import kim_compress_core as core
from kim_compress_artifact import ArtifactCache, CompressionOptions
from kim_preview import build_compression_plan
from kim_process import open_inspection_fd


def _file_signature(path: Path) -> tuple[int, int, int, int, int, str]:
    st = path.lstat()
    h = hashlib.sha256()
    with os.fdopen(open_inspection_fd(path), "rb") as stream:
        while chunk := stream.read(1024 * 1024):
            h.update(chunk)
    return (st.st_dev, st.st_ino, st.st_size, st.st_atime_ns, st.st_mtime_ns, h.hexdigest())


def _output_digest(path: Path) -> str:
    """Hash output bytes, ignoring ImageMagick's regenerated PNG timestamp chunks."""
    if path.suffix.lower() != ".png":
        h = hashlib.sha256()
        with os.fdopen(open_inspection_fd(path), "rb") as stream:
            while chunk := stream.read(1024 * 1024):
                h.update(chunk)
        return h.hexdigest()

    h = hashlib.sha256()
    sig = b"\x89PNG\r\n\x1a\n"
    with os.fdopen(open_inspection_fd(path), "rb") as stream:
        assert stream.read(8) == sig
        h.update(sig)
        while True:
            hdr = stream.read(8)
            length, kind = struct.unpack(">I4s", hdr)
            payload = stream.read(length)
            crc = stream.read(4)
            assert (zlib.crc32(kind + payload) & 0xFFFFFFFF) == struct.unpack(">I", crc)[0]
            ts = kind == b"tIME" or (
                kind == b"tEXt"
                and payload.split(b"\x00", 1)[0] in (b"date:timestamp", b"date:create", b"date:modify")
            )
            if not ts:
                h.update(hdr)
                h.update(payload)
                h.update(crc)
            if kind == b"IEND":
                break
    return h.hexdigest()


def _make_sef_suffix() -> bytes:
    records = (
        (0x0A01, b"Image_UTC_Data", b"1752340967000"),
        (0x0AA1, b"MCC_Data", b"310"),
        (0x0C61, b"Camera_Capture_Mode_Info", b"1"),
    )
    body = bytearray()
    entries = []
    for tag, name, value in records:
        offset = len(body)
        body.extend(struct.pack("<HHI", 0, tag, len(name)))
        body.extend(name)
        body.extend(value)
        entries.append((tag, offset, len(body) - offset))
    directory_start = len(body)
    directory = bytearray(b"SEFH")
    directory.extend(struct.pack("<II", 107, len(entries)))
    for tag, offset, length in entries:
        directory.extend(struct.pack("<HHII", 0, tag, directory_start - offset, length))
    body.extend(directory)
    body.extend(struct.pack("<I", len(directory)))
    body.extend(b"SEFT")
    return bytes(body)


def _make_fixture(path: Path, fmt: str, size: str = "256x192") -> Path:
    if fmt == "AVIF" and shutil.which("heif-enc"):
        tmp_png = path.with_suffix(".tmp.png")
        subprocess.run(["magick", "-size", size, "gradient:blue-yellow", "-colorspace", "sRGB", str(tmp_png)], check=True)
        subprocess.run(["heif-enc", "-A", "-q", "85", "-o", str(path), str(tmp_png)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        tmp_png.unlink()
        return path
    subprocess.run(["magick", "-size", size, "gradient:blue-yellow", "-colorspace", "sRGB", str(path)], check=True)
    return path


class CompressionConcurrencyTests(unittest.TestCase):
    OPT_ARGS = ["85", "85", "80", "6", "Plane", "false"]

    def setUp(self):
        if shutil.which("magick") is None:
            self.skipTest("ImageMagick is required")
        self._tmp = tempfile.TemporaryDirectory(prefix="kim-im01-test-")
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _run_plan(self, sources, out_dir, workers, *, artifact_cache=None, cancelled=None, progress=None):
        plan = build_compression_plan(
            "create", str(out_dir), "compressed", "suffix",
            self.OPT_ARGS, [str(p) for p in sources], check_eligibility=True,
        )
        with patch.dict(os.environ, {"KIMNG_BATCH_WORKERS": str(workers)}):
            return core.execute_compression(
                plan, artifact_cache, cancelled=cancelled, progress=progress,
            )

    def test_differential_equivalence_and_source_preservation_all_formats(self):
        formats = [("JPEG", ".jpg"), ("PNG", ".png"), ("WEBP", ".webp")]
        if shutil.which("heif-enc"):
            formats.append(("AVIF", ".avif"))

        sources = []
        for idx, (fmt, ext) in enumerate(formats):
            src = _make_fixture(self.root / f"img_{idx}{ext}", fmt)
            sources.append(src)

        before_sigs = {str(p): _file_signature(p) for p in sources}

        out_seq = self.root / "out_seq"
        out_con = self.root / "out_con"
        out_seq.mkdir()
        out_con.mkdir()

        seq = self._run_plan(sources, out_seq, workers=1)

        # Prove deterministic multi-worker admission and real execution overlap.
        admitted_workers = []
        real_budget = core._compression_concurrency_budget
        real_encode = core.encode_compression_image
        overlap_barrier = threading.Barrier(2, timeout=5)
        lock = threading.Lock()
        in_flight = [0]
        max_in_flight = [0]
        worker_threads = set()
        barrier_used = [0]

        def spy_budget(entries):
            budget, threads = real_budget(entries)
            admitted_workers.append(budget["workers"])
            return budget, threads

        def overlapping_encode(*args, **kwargs):
            with lock:
                in_flight[0] += 1
                max_in_flight[0] = max(max_in_flight[0], in_flight[0])
                worker_threads.add(threading.get_ident())
                join_barrier = barrier_used[0] < 2
                if join_barrier:
                    barrier_used[0] += 1
            try:
                if join_barrier:
                    overlap_barrier.wait()
                return real_encode(*args, **kwargs)
            finally:
                with lock:
                    in_flight[0] -= 1

        with patch.object(core, "_compression_concurrency_budget", side_effect=spy_budget), \
             patch.object(core, "encode_compression_image", side_effect=overlapping_encode):
            con = self._run_plan(sources, out_con, workers=4)

        self.assertGreaterEqual(admitted_workers[0], 2)
        self.assertGreaterEqual(max_in_flight[0], 2)
        self.assertGreaterEqual(len(worker_threads), 2)

        self.assertEqual(seq.ok, len(sources))
        self.assertEqual(con.ok, len(sources))
        self.assertEqual([r.source for r in con.results], [str(p) for p in sources])
        self.assertEqual(con.formats_used, seq.formats_used)
        self.assertEqual(con.original_bytes, seq.original_bytes)
        self.assertEqual(con.measured, seq.measured)

        for r_seq, r_con in zip(seq.results, con.results):
            self.assertEqual(r_seq.format_name, r_con.format_name)
            self.assertEqual(
                _output_digest(Path(r_seq.target)),
                _output_digest(Path(r_con.target)),
            )

        # Originals untouched (SHA-256 + size + atime + mtime)
        for p in sources:
            self.assertEqual(_file_signature(p), before_sigs[str(p)])
            self.assertEqual(
                [x for x in out_con.iterdir() if x.name.startswith(".kimng-stage.")],
                [],
            )

    def test_mixed_cached_and_uncached_artifacts_concurrent(self):
        sources = [_make_fixture(self.root / f"m_{i}.jpg", "JPEG") for i in range(4)]
        art_dir = self.root / "artifacts"
        art_dir.mkdir(mode=0o700)
        cache = ArtifactCache(art_dir)
        opts = CompressionOptions.from_args(*self.OPT_ARGS)

        for idx in (0, 2):
            src = sources[idx]
            st = src.lstat()
            tok = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
            tmp_enc = art_dir / f"enc_{idx}.jpg"
            core.encode_compression_image(src, tok, "JPEG", opts, tmp_enc)
            self.assertTrue(cache.retain(src, tok, opts, tmp_enc, coder="JPEG"))

        out_dir = self.root / "out_mixed"
        out_dir.mkdir()
        batch = self._run_plan(sources, out_dir, workers=4, artifact_cache=cache)
        self.assertEqual(batch.ok, 4)
        self.assertEqual([r.used_artifact for r in batch.results], [True, False, True, False])

    def test_independent_failure_source_mutation_and_late_collision(self):
        sources = [
            _make_fixture(self.root / "f_0.jpg", "JPEG"),
            _make_fixture(self.root / "f_1.png", "PNG"),
            _make_fixture(self.root / "f_2.jpg", "JPEG"),
            _make_fixture(self.root / "f_3.jpg", "JPEG"),
        ]
        out_dir = self.root / "out_fail"
        out_dir.mkdir()
        plan = build_compression_plan(
            "create", str(out_dir), "compressed", "suffix",
            self.OPT_ARGS, [str(p) for p in sources], check_eligibility=True,
        )

        # Force deterministic concurrent overlap while injecting source mutation
        # on item 1 (PNG) and late destination collision on item 2 (JPEG).
        real_encode = core.encode_compression_image
        overlap_barrier = threading.Barrier(2, timeout=5)
        lock = threading.Lock()
        in_flight = [0]
        max_in_flight = [0]
        barrier_used = [0]

        def hook_encode(source, expected_token, coder, options, output_path, **kw):
            with lock:
                in_flight[0] += 1
                max_in_flight[0] = max(max_in_flight[0], in_flight[0])
                join_barrier = barrier_used[0] < 2
                if join_barrier:
                    barrier_used[0] += 1
            try:
                if join_barrier:
                    overlap_barrier.wait()
                if Path(source).name == "f_1.png":
                    Path(source).write_bytes(Path(source).read_bytes() + b"\x00")
                if Path(source).name == "f_2.jpg":
                    Path(plan["entries"][2]["target"]).write_bytes(b"occupied")
                return real_encode(source, expected_token, coder, options, output_path, **kw)
            finally:
                with lock:
                    in_flight[0] -= 1

        with patch.dict(os.environ, {"KIMNG_BATCH_WORKERS": "4"}), \
             patch.object(core, "encode_compression_image", side_effect=hook_encode):
            batch = core.execute_compression(plan)

        self.assertGreaterEqual(max_in_flight[0], 2)
        self.assertEqual([r.status for r in batch.results], ["ok", "failed", "failed", "ok"])
        self.assertEqual(batch.ok, 2)
        self.assertEqual(batch.failed, 2)
        # Finding #4: Failed eligible PNG preserves pre-IM01 formats_used accounting in selection order.
        self.assertEqual(batch.formats_used, ["JPEG", "PNG"])
        self.assertEqual(Path(plan["entries"][2]["target"]).read_bytes(), b"occupied")
        self.assertEqual([x for x in out_dir.iterdir() if x.name.startswith(".kimng-stage.")], [])

    def test_cancellation_after_publication_preserves_committed_ok_and_reaps_subprocesses(self):
        from kim_process import run_process

        sources = [_make_fixture(self.root / f"c_{i}.png", "PNG") for i in range(4)]
        out_dir = self.root / "out_cancel_pub"
        out_dir.mkdir()
        cancel_ev = threading.Event()
        both_started = threading.Barrier(2, timeout=5)
        child_started = threading.Event()
        pid_file = self.root / "child.pid"
        real_encode = core.encode_compression_image
        real_publish = core.publish_reviewed_derivative

        def hook_encode(source, expected_token, coder, options, output_path, **kw):
            name = Path(source).name
            if name in ("c_0.png", "c_1.png"):
                both_started.wait()
            if name == "c_1.png":
                # Spawn a real long-running subprocess under worker 2 before c_0 cancels.
                run_process(
                    [
                        "python3", "-c",
                        (
                            f"import os, pathlib, time; "
                            f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid())); "
                            f"time.sleep(30)"
                        ),
                    ],
                    timeout=30,
                )
            return real_encode(source, expected_token, coder, options, output_path, **kw)

        def hook_publish(entry, stage_path):
            real_publish(entry, stage_path)
            if Path(entry["source"]).name == "c_0.png":
                # Wait until worker 2's live child process has written its PID, then cancel.
                deadline = threading.Event()
                for _ in range(100):
                    if pid_file.is_file() and pid_file.read_text().strip():
                        child_started.set()
                        break
                    deadline.wait(0.02)
                cancel_ev.set()

        with patch.object(core, "encode_compression_image", side_effect=hook_encode), \
             patch.object(core, "publish_reviewed_derivative", side_effect=hook_publish):
            batch = self._run_plan(sources, out_dir, workers=2, cancelled=cancel_ev.is_set)

        self.assertTrue(child_started.is_set(), "Worker 2 subprocess never started")
        self.assertTrue(batch.stopped)
        self.assertEqual(len(batch.results), 4)
        # c_0 published before cancel -> MUST remain status="ok" with file on disk.
        self.assertEqual(batch.results[0].status, "ok")
        self.assertTrue(Path(batch.results[0].target).is_file())
        self.assertEqual(batch.results[1].status, "cancelled")
        self.assertEqual([r.status for r in batch.results[2:]], ["skipped", "skipped"])
        self.assertEqual([x for x in out_dir.iterdir() if x.name.startswith(".kimng-stage.")], [])

        # Verify worker 2's live child subprocess was terminated and reaped.
        pid = int(pid_file.read_text().strip())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_cancellation_during_budget_returns_clean_cancelled_batch(self):
        sources = [_make_fixture(self.root / f"b_{i}.jpg", "JPEG") for i in range(3)]
        out_dir = self.root / "out_budget_cancel"
        out_dir.mkdir()
        plan = build_compression_plan(
            "create", str(out_dir), "compressed", "suffix",
            self.OPT_ARGS, [str(p) for p in sources], check_eligibility=True,
        )

        # Cancel becomes True only after the initial pre-budget check, i.e., inside budget computation.
        checks = [0]

        def cancel_inside_budget():
            checks[0] += 1
            return checks[0] >= 2

        notified = []
        with patch.dict(os.environ, {"KIMNG_BATCH_WORKERS": "4"}):
            batch = core.execute_compression(
                plan,
                cancelled=cancel_inside_budget,
                on_item_done=notified.append,
            )

        self.assertTrue(batch.stopped)
        self.assertEqual(batch.ok, 0)
        self.assertEqual(batch.failed, 0)
        self.assertEqual(batch.skipped, 3)
        self.assertEqual(len(batch.results), 3)
        self.assertEqual(len(notified), 3)
        self.assertEqual([r.status for r in batch.results], ["skipped", "skipped", "skipped"])
        self.assertEqual(list(out_dir.iterdir()), [])

    def test_settings_auxiliary_classification_avoids_rescan_and_falls_back_when_missing(self):
        sources = [_make_fixture(self.root / f"aux_{i}.jpg", "JPEG") for i in range(2)]
        out_dir = self.root / "out_aux"
        out_dir.mkdir()
        identities = {}
        formats = {}
        aux_flags = {}
        for src in sources:
            st = src.lstat()
            identities[str(src)] = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
            formats[str(src)] = ("JPEG", 256, 192)
            aux_flags[str(src)] = False

        # When interactive Settings carries inspected_auxiliary, plan gets auxiliary_preservation=False
        # and budget admits concurrency with ZERO additional JPEG scans.
        plan_with_aux = build_compression_plan(
            "create", str(out_dir), "compressed", "suffix",
            self.OPT_ARGS, [str(p) for p in sources],
            expected_identities=identities,
            inspected_formats=formats,
            inspected_auxiliary=aux_flags,
            check_eligibility=True,
        )
        self.assertEqual(
            [e.get("auxiliary_preservation") for e in plan_with_aux["entries"]],
            [False, False],
        )

        with patch.dict(os.environ, {"KIMNG_BATCH_WORKERS": "4"}), \
             patch.object(core, "_verify_jpeg_has_no_auxiliary_payload", side_effect=AssertionError("unexpected rescan")):
            budget_con, _ = core._compression_concurrency_budget(plan_with_aux["entries"])
        self.assertGreaterEqual(budget_con["workers"], 2)

        # When auxiliary classification is unavailable, budget falls back conservatively to sequential
        # without doing a redundant JPEG scan.
        plan_no_aux = build_compression_plan(
            "create", str(out_dir), "compressed", "suffix",
            self.OPT_ARGS, [str(p) for p in sources],
            expected_identities=identities,
            inspected_formats=formats,
            check_eligibility=True,
        )
        self.assertEqual(
            [e.get("auxiliary_preservation") for e in plan_no_aux["entries"]],
            [None, None],
        )
        with patch.dict(os.environ, {"KIMNG_BATCH_WORKERS": "4"}), \
             patch.object(core, "_verify_jpeg_has_no_auxiliary_payload", side_effect=AssertionError("unexpected rescan")):
            budget_seq, _ = core._compression_concurrency_budget(plan_no_aux["entries"])
        self.assertEqual(budget_seq["workers"], 1)

    def test_resource_budget_and_large_avif_cap(self):
        # Missing preview_source -> sequential
        budget_missing, _ = core._compression_concurrency_budget([
            {"status": "change", "publication": "create", "target": str(self.root / "a.jpg")},
            {"status": "change", "publication": "create", "target": str(self.root / "b.jpg")},
        ])
        self.assertEqual(budget_missing["workers"], 1)

        # Large AVIF (>12MP) -> capped at <= 2 workers
        large_avif_entries = [
            {
                "status": "change", "publication": "create",
                "source": str(self.root / f"big_{i}.avif"),
                "target": str(self.root / f"big_{i}_c.avif"),
                "identity": (0, i, 2_000_000, 0, 0, 0o644),
                "auxiliary_preservation": False,
                "preview_source": {
                    "format": "AVIF", "width": 4096, "height": 3072,
                    "frames": 1, "animated": False,
                },
            }
            for i in range(4)
        ]
        with patch.dict(os.environ, {"KIMNG_BATCH_WORKERS": "4"}):
            budget_avif, _ = core._compression_concurrency_budget(large_avif_entries)
        self.assertLessEqual(budget_avif["workers"], 2)

    def test_specialized_sef_jpeg_falls_back_to_sequential_and_preserves_trailer(self):
        suffix = _make_sef_suffix()
        j1 = _make_fixture(self.root / "sef_0.jpg", "JPEG")
        j1.write_bytes(j1.read_bytes() + suffix)
        j2 = _make_fixture(self.root / "sef_1.jpg", "JPEG")

        out_dir = self.root / "out_sef"
        out_dir.mkdir()
        plan = build_compression_plan(
            "create", str(out_dir), "compressed", "suffix",
            self.OPT_ARGS, [str(j1), str(j2)], check_eligibility=True,
        )
        self.assertTrue(plan["entries"][0].get("auxiliary_preservation"))
        self.assertFalse(plan["entries"][1].get("auxiliary_preservation"))

        with patch.dict(os.environ, {"KIMNG_BATCH_WORKERS": "4"}):
            budget, _ = core._compression_concurrency_budget(plan["entries"])
            self.assertEqual(budget["workers"], 1)
            batch = core.execute_compression(plan)

        self.assertEqual(batch.ok, 2)
        self.assertTrue(Path(batch.results[0].target).read_bytes().endswith(suffix))


if __name__ == "__main__":
    unittest.main()
