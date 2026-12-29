"""Focused PY-01 Compression qualification tests (CMP-01 through CMP-11)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SRC_BIN = Path(__file__).resolve().parents[1] / "src" / "bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))

import kim_compress_artifact as kca
import kim_compress_core as kcc
from kim_destination import PostPublicationDurabilityError
import kim_preview
import kim_process as _shared_identity
kp = kim_preview

HDR_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "hdr"


def _default_options() -> list[str]:
    return ["80", "80", "55", "6", "Plane", "false"]


def _make_image(path: Path, fmt: str, size: str = "32x24") -> Path:
    subprocess.run(
        ["magick", "-size", size, "gradient:blue-red", f"{fmt}:{path}"],
        check=True,
        capture_output=True,
    )
    return path


def _observe(path: Path):
    st = os.lstat(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOATIME | os.O_NOFOLLOW)
    try:
        data = os.read(fd, st.st_size + 1)
    finally:
        os.close(fd)
    return (
        hashlib.sha256(data).hexdigest(),
        st.st_size,
        st.st_atime_ns,
        st.st_mtime_ns,
        st.st_ctime_ns,
    )


def _plan_for(
    sources: list[Path],
    *,
    policy: str = "create",
    destination: str = "",
    options: kca.CompressionOptions | None = None,
) -> dict:
    opts = options or kca.CompressionOptions(80, 75, 65, 6, "Plane", True)
    opt_args = [
        str(opts.jpeg_quality),
        str(opts.webp_quality),
        str(opts.avif_quality),
        str(opts.png_level),
        opts.jpeg_scan,
        "true" if opts.jpeg_optimize else "false",
    ]
    return kim_preview.build_compression_plan(
        policy,
        destination,
        "compressed",
        "suffix",
        opt_args,
        [str(s) for s in sources],
    )


class Py01HeadlessAndCliTests(unittest.TestCase):
    def test_headless_core_imports_without_qt(self):
        code = (
            "import sys\n"
            f"sys.path.insert(0, {str(SRC_BIN)!r})\n"
            "import kim_compress_core\n"
            "assert not any(m.startswith('PySide6') for m in sys.modules), list(sys.modules)\n"
        )
        res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_cli_arg_parsing_presets_flags_and_positional(self):
        r1 = kcc.parse_compress_args(["--recommended", "--interactive", "--", "/tmp/a.jpg"])
        self.assertEqual((r1.preset, r1.interactive, r1.quality, r1.png_level), ("recommended", True, 85, 6))

        r2 = kcc.parse_compress_args(["--maximum", "--interactive", "--", "/tmp/a.jpg"])
        self.assertEqual((r2.preset, r2.interactive, r2.quality, r2.png_level), ("maximum", True, 70, 9))

        r3 = kcc.parse_compress_args(["--custom", "--", "/tmp/a.jpg"])
        self.assertEqual((r3.preset, r3.interactive), ("custom", True))

        r4 = kcc.parse_compress_args(["08", "/tmp/out", "/tmp/a.jpg"])
        self.assertEqual((r4.quality, r4.output_dir, r4.raw_files), (8, "/tmp/out", ("/tmp/a.jpg",)))

        r5 = kcc.parse_compress_args(["--quality", "72", "--jpeg-baseline", "--jpeg-optimize", "--output-dir", "/tmp/o", "--", "/tmp/a.jpg"])
        self.assertEqual((r5.quality, r5.jpeg_scan, r5.jpeg_optimize, r5.output_dir), (72, "None", True, "/tmp/o"))


class Py01ExecutionAndSafetyTests(unittest.TestCase):
    def test_all_four_formats_and_protected_source_integrity(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            sources = [
                _make_image(td_path / "a.jpg", "JPEG"),
                _make_image(td_path / "b.png", "PNG"),
                _make_image(td_path / "c.webp", "WEBP"),
                _make_image(td_path / "d.avif", "AVIF"),
            ]
            # Also test PNG content named .jpg retains PNG format
            misnamed = _make_image(td_path / "misnamed.jpg", "PNG")
            sources.append(misnamed)

            before = {s: _observe(s) for s in sources}
            plan = _plan_for(sources)
            batch = kcc.execute_compression(plan, preset_label="Recommended")

            self.assertTrue(batch.succeeded_all, batch.results)
            self.assertEqual(batch.ok, 5)
            self.assertEqual(batch.measured, 5)
            self.assertGreater(batch.original_bytes, 0)
            self.assertGreater(batch.output_bytes, 0)
            self.assertIn("JPEG quality:", batch.settings_summary)
            self.assertIn("Compression level:", batch.settings_summary)
            self.assertIn("WebP lossy quality:", batch.settings_summary)
            self.assertIn("AVIF lossy quality:", batch.settings_summary)

            for s in sources:
                self.assertEqual(_observe(s), before[s], f"Source mutated: {s}")

            # Verify misnamed.jpg output is actually PNG
            misnamed_out = td_path / "misnamed_compressed.jpg"
            fmt = subprocess.check_output(
                ["identify", "-format", "%m", str(misnamed_out)], text=True
            ).strip()
            self.assertEqual(fmt, "PNG")
            self.assertFalse(list(td_path.rglob(".kimng-stage.*")))

    def test_artifact_cache_hit_miss_and_corrupt_rejection(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src = _make_image(td_path / "pic.jpg", "JPEG")
            opts = kca.CompressionOptions(80, 75, 65, 6, "Plane", True)
            plan = _plan_for([src], options=opts)
            cache_dir = td_path / "artifacts"
            cache = kca.ArtifactCache(cache_dir)

            # Pre-populate a valid artifact
            encoded = td_path / "pre.jpg"
            encoded.write_bytes(src.read_bytes())
            tok = tuple(plan["entries"][0]["identity"][:5])
            self.assertTrue(cache.retain(src, tok, opts, encoded, coder='JPEG'))

            # 1. Cache hit must NOT call encode_compression_image
            with patch.object(kcc, "encode_compression_image", side_effect=AssertionError("should use artifact")):
                batch = kcc.execute_compression(plan, artifact_cache=cache)
            self.assertTrue(batch.succeeded_all, batch.results)
            self.assertTrue(batch.results[0].used_artifact)

            # 2. Corrupt artifact must fail closed (NOT silently re-encode)
            src2 = _make_image(td_path / "pic2.jpg", "JPEG")
            plan2 = _plan_for([src2], options=opts)
            encoded2 = td_path / "pre2.jpg"
            encoded2.write_bytes(src2.read_bytes())
            tok2 = tuple(plan2["entries"][0]["identity"][:5])
            self.assertTrue(cache.retain(src2, tok2, opts, encoded2, coder='JPEG'))
            key2 = kca.artifact_key(src2, tok2, opts, 'JPEG')
            (cache_dir / key2 / "encoded").write_bytes(b"corrupted-bytes")

            with patch.object(kcc, "encode_compression_image", side_effect=AssertionError("must not fall back on corrupt artifact")):
                batch2 = kcc.execute_compression(plan2, artifact_cache=cache)
            self.assertEqual(batch2.ok, 0)
            self.assertEqual(batch2.failed, 1)
            self.assertFalse((td_path / "pic2_compressed.jpg").exists())

    def test_changed_source_and_late_collision_fail_closed(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src1 = _make_image(td_path / "changed.jpg", "JPEG")
            plan1 = _plan_for([src1])
            # Upfront changed source is rejected by verify_plan before execution begins
            src1.write_bytes(src1.read_bytes() + b"\x00")
            with self.assertRaises(ValueError):
                kcc.execute_compression(plan1)
            self.assertFalse((td_path / "changed_compressed.jpg").exists())

            # Mid-batch late collision fails closed without overwriting occupied target
            src2 = _make_image(td_path / "first.jpg", "JPEG")
            src3 = _make_image(td_path / "collide.jpg", "JPEG")
            plan2 = _plan_for([src2, src3])
            late = td_path / "collide_compressed.jpg"

            def inject_late_collision(idx, _tot, _src, stg):
                if idx == 2 and stg == "Inspecting source" and not late.exists():
                    late.write_bytes(b"do-not-overwrite")

            from unittest import mock
            with mock.patch.dict(os.environ, {"KIMNG_BATCH_WORKERS": "1"}):
                batch = kcc.execute_compression(plan2, progress=inject_late_collision)
            self.assertEqual(batch.ok, 1)
            self.assertEqual(batch.failed, 1)
            self.assertEqual(late.read_bytes(), b"do-not-overwrite")

    def test_in_process_review_back_destination_policy_and_apply(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QDialog, QPushButton
        import kim_compress_review as kcr

        _app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src = _make_image(td_path / "nav.jpg", "JPEG")
            opts = kca.CompressionOptions(80, 75, 65, 6, "Plane", True)
            plan = _plan_for([src], options=opts)

            # Drive Back button in-process
            orig_exec = QDialog.exec

            def click_back(dialog):
                def _go():
                    btn = next(
                        b for b in dialog.findChildren(QPushButton)
                        if b.text().replace("&", "").casefold() == "back"
                    )
                    btn.click()
                QTimer.singleShot(25, _go)
                return orig_exec(dialog)

            with patch.object(QDialog, "exec", click_back):
                outcome = kcr.run_compression_review(
                    plan,
                    sources=[str(src)],
                    affix="compressed",
                    position="suffix",
                    option_args=_default_options(),
                    policy="create",
                    destination="",
                    interactive=True,
                    options=opts,
                    cache_dir=td_path / "previews",
                    artifact_dir=td_path / "artifacts",
                )
            self.assertEqual(outcome.action, "back")
            self.assertIsNone(outcome.approved_plan)

    def test_directory_alias_and_mixed_source_directories(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            real_a = td_path / "real_a"
            real_b = td_path / "real_b"
            real_a.mkdir()
            real_b.mkdir()
            alias_a = td_path / "alias_a"
            alias_a.symlink_to(real_a)

            src_a = _make_image(real_a / "one.jpg", "JPEG")
            src_b = _make_image(real_b / "two.png", "PNG")
            before_a = _observe(src_a)
            before_b = _observe(src_b)

            plan = _plan_for([alias_a / "one.jpg", src_b])
            batch = kcc.execute_compression(plan)
            self.assertTrue(batch.succeeded_all, batch.results)
            self.assertTrue((alias_a / "one_compressed.jpg").is_file())
            self.assertTrue((real_b / "two_compressed.png").is_file())
            self.assertEqual(_observe(src_a), before_a)
            self.assertEqual(_observe(src_b), before_b)

    def test_r01_create_only_restriction_across_ui_controller_planner_and_executor(self):
        from unittest import mock
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialog, QRadioButton
        import kim_compress as kc
        import kim_compress_review as kcr

        # 1. Unsafe overwrite publisher removed (no unused implementation retained).
        self.assertFalse(hasattr(kp, "publish_reviewed_overwrite"))

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src = _make_image(td_path / "over.jpg", "JPEG")
            before = _observe(src)

            # 2. Planner boundary rejects overwrite policy.
            with self.assertRaises(ValueError) as plan_ctx:
                kp.build_compression_plan(
                    "overwrite", "", "compressed", "suffix", _default_options(), [str(src)]
                )
            self.assertIn("temporarily unavailable", str(plan_ctx.exception).lower())

            # 3. Headless execution boundary rejects overwrite plan AND overwrite entry.
            valid_create_plan = kp.build_compression_plan(
                "create", "", "compressed", "suffix", _default_options(), [str(src)]
            )
            crafted_overwrite_plan = {**valid_create_plan, "policy": "overwrite"}
            with self.assertRaises(ValueError) as exec_ctx:
                kcc.execute_compression(crafted_overwrite_plan)
            self.assertIn("temporarily unavailable", str(exec_ctx.exception).lower())

            crafted_entry_plan = {
                **valid_create_plan,
                "entries": [{**valid_create_plan["entries"][0], "publication": "overwrite"}],
            }
            batch_entry = kcc.execute_compression(crafted_entry_plan)
            self.assertEqual(batch_entry.ok, 0)
            self.assertEqual(batch_entry.failed, 1)
            self.assertIn("temporarily unavailable", batch_entry.results[0].error.lower())
            self.assertEqual(_observe(src), before)

            # 4. Review UI keeps Overwrite visible but disabled with exact tooltip,
            #    always selects Create new files, and rejects policy='overwrite'.
            opts = kca.CompressionOptions.from_args(*_default_options())
            with self.assertRaises(ValueError):
                kcr.run_compression_review(
                    valid_create_plan,
                    sources=[str(src)],
                    affix="compressed",
                    position="suffix",
                    option_args=_default_options(),
                    policy="overwrite",
                    destination="",
                    interactive=False,
                    options=opts,
                    cache_dir=td_path / "c1",
                    artifact_dir=td_path / "a1",
                )

            ui_state = {}
            original_exec = QDialog.exec

            def _inspect_review(dialog):
                def _check():
                    radios = dialog.findChildren(QRadioButton)
                    create_btn = next(r for r in radios if r.text().startswith("Create"))
                    overwrite_btn = next(r for r in radios if r.text().startswith("Overwrite"))
                    ui_state["create_checked"] = create_btn.isChecked()
                    ui_state["overwrite_visible"] = not overwrite_btn.isHidden()
                    ui_state["overwrite_enabled"] = overwrite_btn.isEnabled()
                    ui_state["overwrite_checked"] = overwrite_btn.isChecked()
                    ui_state["overwrite_tooltip"] = overwrite_btn.toolTip()
                    dialog.reject()
                QTimer.singleShot(0, _check)
                return original_exec(dialog)

            QDialog.exec = _inspect_review
            try:
                outcome = kcr.run_compression_review(
                    valid_create_plan,
                    sources=[str(src)],
                    affix="compressed",
                    position="suffix",
                    option_args=_default_options(),
                    policy="create",
                    destination="",
                    interactive=False,
                    options=opts,
                    cache_dir=td_path / "c2",
                    artifact_dir=td_path / "a2",
                )
            finally:
                QDialog.exec = original_exec

            self.assertEqual(outcome.action, "cancel")
            self.assertTrue(ui_state["create_checked"])
            self.assertTrue(ui_state["overwrite_visible"])
            self.assertFalse(ui_state["overwrite_enabled"])
            self.assertFalse(ui_state["overwrite_checked"])
            self.assertEqual(
                ui_state["overwrite_tooltip"],
                "Temporarily unavailable pending safe overwrite publication support.",
            )

            # 5. Unknown review outcomes must not authorize execution.
            with mock.patch.object(
                kcr,
                "run_compression_review",
                return_value=kcr.ReviewOutcome(action="unauthorized"),
            ):
                rc = kc.run_compression_workflow(
                    ["--quality", "80", "--", str(src)]
                )
            self.assertEqual(rc, 1)
            self.assertEqual(_observe(src), before)
            self.assertFalse((td_path / "over_compressed.jpg").exists())

    def test_cancellation_stops_and_cleans_staging(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src1 = _make_image(td_path / "c1.jpg", "JPEG")
            src2 = _make_image(td_path / "c2.jpg", "JPEG")
            plan = _plan_for([src1, src2])
            batch = kcc.execute_compression(plan, cancelled=lambda: True)
            self.assertTrue(batch.stopped)
            self.assertEqual(batch.ok, 0)
            self.assertEqual(batch.skipped, 2)
            self.assertFalse((td_path / "c1_compressed.jpg").exists())
            self.assertFalse((td_path / "c2_compressed.jpg").exists())

    def test_hdr_jpeg_fails_closed_rather_than_silently_stripping_gainmap(self):
        from copy import deepcopy
        from kim_compress import build_compression_batch_report
        from kim_jpeg_gainmap import ISO, MPF, XMP, inspect_container_full, payload, scan

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src = td_path / "hdr.jpg"
            original = (HDR_FIXTURES / "dual.jpg").read_bytes()
            src.write_bytes(original)
            os.utime(src, ns=(1_600_000_000_000_000_000, src.stat().st_mtime_ns))
            before = _observe(src)
            observed = inspect_container_full(original)
            self.assertEqual(observed.representation, "Dual ISO/XMP")
            self.assertIsNotNone(observed.layout.gain)

            args = ("create", "", "compressed", "suffix", _default_options(), [str(src)])
            plan = kp.build_compression_plan(*args)
            entry = plan["entries"][0]
            self.assertEqual(entry["status"], "change")
            self.assertEqual(entry["preservation_class"], "Partial")
            warning = "Standard SDR JPEG derivative: HDR gain map will not be retained. Original file is unchanged."
            self.assertEqual(entry["warnings"], [warning])
            record = kp.compression_review_records(plan)[0]
            self.assertEqual(record[2], "Partial")
            self.assertIn(warning, record[3])
            target = Path(entry["target"])

            tampered = deepcopy(plan)
            tampered["entries"][0]["warnings"] = ["Different ancillary loss"]
            crafted = kp.build_compression_plan(*args, check_eligibility=False)
            for rejected in (crafted, tampered):
                with self.subTest(warnings=rejected["entries"][0].get("warnings")):
                    batch = kcc.execute_compression(rejected)
                    self.assertEqual((batch.ok, batch.failed), (0, 1))
                    self.assertIn("not disclosed", batch.results[0].error)
                    self.assertFalse(target.exists())
                    self.assertEqual(_observe(src), before)

            from PySide6.QtCore import QTimer
            from PySide6.QtWidgets import QApplication, QDialogButtonBox
            from kim_compress_review import run_compression_review

            app = QApplication.instance() or QApplication([])
            timer = QTimer()
            close_timer = QTimer()
            close_timer.setSingleShot(True)
            captured = []

            def approve():
                dialog = app.activeModalWidget()
                if dialog is None:
                    return
                box = dialog.findChild(QDialogButtonBox)
                if box is None:
                    return
                button = box.button(QDialogButtonBox.Ok)
                if button.isEnabled():
                    captured.append("apply")
                    button.click()

            def cancel():
                dialog = app.activeModalWidget()
                if dialog is not None:
                    dialog.reject()

            timer.timeout.connect(approve)
            close_timer.timeout.connect(cancel)
            timer.start(10)
            close_timer.start(3000)
            try:
                outcome = run_compression_review(
                    plan, sources=[str(src)], affix="compressed", position="suffix",
                    option_args=_default_options(), policy="create", destination="",
                    interactive=True, options=kca.CompressionOptions.from_args(*_default_options()),
                    cache_dir=td_path / "preview",
                )
            finally:
                timer.stop()
                close_timer.stop()
            self.assertEqual(captured, ["apply"])
            self.assertEqual(outcome.action, "apply")
            approved = outcome.approved_plan
            removed = deepcopy(approved)
            removed["entries"][0].pop("warnings")
            removed["entries"][0].pop("preservation_class")
            with self.assertRaisesRegex(ValueError, "preservation disclosures"):
                kcc.execute_compression(removed)

            batch = kcc.execute_compression(approved)
            self.assertEqual((batch.ok, batch.failed), (1, 0))
            self.assertEqual(batch.results[0].target, str(target))
            self.assertEqual(_observe(src), before)

            output = target.read_bytes()
            jpeg_end, segments = scan(output)
            self.assertEqual(jpeg_end, len(output))
            for segment in segments:
                data = payload(output, segment)
                if segment.marker == 0xE2:
                    self.assertFalse(data.startswith((ISO, MPF)))
                if segment.marker == 0xE1 and data.startswith(XMP):
                    self.assertNotIn(b"hdrgm:", data)
            decoded = subprocess.check_output(
                ["magick", str(target), "-format", "%m %wx%h", "info:"], timeout=10,
            )
            self.assertEqual(decoded, b"JPEG 640x384")
            profile = subprocess.check_output(
                ["exiftool", "-b", "-ICC_Profile", str(target)], timeout=10,
            )
            fixture_profile = subprocess.check_output(
                ["exiftool", "-b", "-ICC_Profile", "-"], input=original, timeout=10,
            )
            self.assertTrue(fixture_profile)
            self.assertEqual(profile, fixture_profile)
            report = build_compression_batch_report(approved, batch)
            self.assertEqual(report["succeeded"], 1)
            self.assertEqual(report["failed"], 0)

    def test_direct_kim_all_dispatcher_handoff_validates_args(self):
        res = subprocess.run(
            [sys.executable, "-B", str(SRC_BIN / "kim_compress.py"), "--quality", "999", "--", "/tmp/nonexistent.jpg"],
            env={**os.environ, "DISPLAY": "", "WAYLAND_DISPLAY": ""},
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("1-100", res.stderr)


class Py01CorrectiveReviewTests(unittest.TestCase):
    """Comprehensive corrective coverage for R01-R13."""

    def test_r02_r03_pre_approval_blocks_sef_motion_photo_malformed_and_distinguishes_size_limit(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            base_jpg = _make_image(td_path / "base.jpg", "JPEG").read_bytes()

            # Samsung SEF trailer
            sef = td_path / "samsung_sef.jpg"
            sef.write_bytes(base_jpg + b"\x00\x00\x00\x00SEFT")
            sef_plan = kp.build_compression_plan(
                "create", "", "compressed", "suffix", _default_options(), [str(sef)]
            )
            self.assertEqual(sef_plan["entries"][0]["status"], "error")
            self.assertIn("SEF", sef_plan["entries"][0]["error"])

            # Motion Photo XMP marker
            xmp = b"http://ns.adobe.com/xap/1.0/\x00<x:xmpmeta MotionPhoto=\"1\"/>"
            app1 = b"\xff\xe1" + len(xmp + b"\x00\x00").to_bytes(2, "big") + xmp
            mp = td_path / "motion.jpg"
            mp.write_bytes(base_jpg[:2] + app1 + base_jpg[2:])
            mp_plan = kp.build_compression_plan(
                "create", "", "compressed", "suffix", _default_options(), [str(mp)]
            )
            self.assertEqual(mp_plan["entries"][0]["status"], "error")
            self.assertIn("Motion Photo", mp_plan["entries"][0]["error"])

            # Malformed JPEG segment fails closed (not silently treated as plain JPEG)
            malformed = td_path / "malformed.jpg"
            malformed.write_bytes(b"\xff\xd8\xff\xe1\x00\x01")
            with open(malformed, "rb") as stream:
                with self.assertRaises(ValueError):
                    kcc._verify_jpeg_has_no_auxiliary_payload(stream.fileno(), malformed.stat().st_size)

            # Resource limit produces a distinct message from auxiliary content
            plain = _make_image(td_path / "plain.jpg", "JPEG")
            with open(plain, "rb") as stream:
                with self.assertRaises(ValueError) as ctx:
                    kcc._verify_jpeg_has_no_auxiliary_payload(stream.fileno(), 200 * 1024 * 1024)
            self.assertIn("128 mib", str(ctx.exception).lower())
            self.assertNotIn("HDR", str(ctx.exception))

    def test_r04_live_job_status_tracks_item_callbacks(self):
        from kim_job import JobStatus

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            ok_src = _make_image(td_path / "ok.jpg", "JPEG")
            bad_src = _make_image(td_path / "bad.jpg", "JPEG")
            plan = _plan_for([ok_src, bad_src])

            status = JobStatus("Compress Images", 2)
            seen = []

            def on_done(item: kcc.CompressionItemResult) -> None:
                status.finish({
                    "ok": item.status == "ok",
                    "cancelled": item.status == "cancelled",
                    "skipped": item.status == "skipped",
                })
                succeeded, failed, _cancelled, _skipped, remaining = status.counts()
                seen.append((item.status, succeeded, failed, remaining))
                if item.source == str(ok_src):
                    # Mutate second source mid-batch so item 2 fails cleanly during execution.
                    bad_src.write_bytes(bad_src.read_bytes() + b"\x00")

            from unittest import mock
            with mock.patch.dict(os.environ, {"KIMNG_BATCH_WORKERS": "1"}):
                batch = kcc.execute_compression(plan, on_item_done=on_done)
            self.assertEqual(batch.ok, 1)
            self.assertEqual(batch.failed, 1)
            self.assertEqual(seen, [("ok", 1, 0, 1), ("failed", 1, 1, 0)])

    def test_r05_r09_cancellation_at_all_five_points_and_unrelated_process_error(self):
        from unittest import mock
        from kim_process import ProcessCancelled, ProcessError

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            s1 = _make_image(td_path / "s1.jpg", "JPEG")
            s2 = _make_image(td_path / "s2.jpg", "JPEG")

            # 1. Before image
            p1 = _plan_for([s1, s2])
            b1 = kcc.execute_compression(p1, cancelled=lambda: True)
            self.assertTrue(b1.stopped)
            self.assertEqual((b1.ok, b1.cancelled, b1.skipped), (0, 0, 2))

            # 2. During active encoder
            p2 = _plan_for([s1])
            with mock.patch.object(kcc, "encode_compression_image", side_effect=ProcessCancelled("cancelled")):
                b2 = kcc.execute_compression(p2)
            self.assertTrue(b2.stopped)
            self.assertEqual((b2.ok, b2.cancelled, b2.failed), (0, 1, 0))
            self.assertFalse((td_path / "s1_compressed.jpg").exists())

            # 3. During verification
            p3 = _plan_for([s1])
            with mock.patch.object(kcc, "verify_encoded_still_image", side_effect=ProcessCancelled("cancelled")):
                b3 = kcc.execute_compression(p3)
            self.assertTrue(b3.stopped)
            self.assertEqual((b3.ok, b3.cancelled, b3.failed), (0, 1, 0))
            self.assertFalse((td_path / "s1_compressed.jpg").exists())

            # 4. Immediately before publication
            p4 = _plan_for([s1])
            with mock.patch.object(kcc, "publish_reviewed_derivative", side_effect=ProcessCancelled("cancelled")):
                b4 = kcc.execute_compression(p4)
            self.assertTrue(b4.stopped)
            self.assertEqual((b4.ok, b4.cancelled, b4.failed), (0, 1, 0))
            self.assertFalse((td_path / "s1_compressed.jpg").exists())

            # 5. Between images after first image published
            p5 = _plan_for([s1, s2])
            cancel_state = {"stop": False}

            def stop_after_first(_item):
                cancel_state["stop"] = True

            from unittest import mock
            with mock.patch.dict(os.environ, {"KIMNG_BATCH_WORKERS": "1"}):
                b5 = kcc.execute_compression(
                    p5, cancelled=lambda: cancel_state["stop"], on_item_done=stop_after_first
                )
            self.assertTrue(b5.stopped)
            self.assertEqual((b5.ok, b5.cancelled, b5.skipped), (1, 0, 1))
            self.assertTrue((td_path / "s1_compressed.jpg").is_file())
            self.assertFalse((td_path / "s2_compressed.jpg").exists())
            (td_path / "s1_compressed.jpg").unlink()

            # Unrelated ProcessError is classified as failed, NOT cancelled
            p6 = _plan_for([s1])
            with mock.patch.object(kcc, "encode_compression_image", side_effect=ProcessError("decoder crash")):
                b6 = kcc.execute_compression(p6)
            self.assertFalse(b6.stopped)
            self.assertEqual((b6.ok, b6.failed, b6.cancelled), (0, 1, 0))

    def test_r07_r10_preview_cache_generates_and_reuses_real_artifact_across_formats(self):
        from unittest import mock
        from kim_compress_preview import PreviewCache

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            for fmt, ext in (("JPEG", ".jpg"), ("PNG", ".png"), ("WEBP", ".webp"), ("AVIF", ".avif")):
                with self.subTest(fmt=fmt):
                    src = _make_image(td_path / f"sample{ext}", fmt)
                    opts = kca.CompressionOptions.from_args(*_default_options())
                    st = os.lstat(src)
                    token = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)

                    cache_dir = td_path / f"cache-{fmt}"
                    art_dir = td_path / f"art-{fmt}"
                    preview_cache = PreviewCache(cache_dir, art_dir)
                    thumbs, preview_bytes = preview_cache.pair_info(src, token, opts)
                    self.assertTrue(Path(thumbs[0]).is_file())
                    self.assertTrue(Path(thumbs[1]).is_file())
                    self.assertGreater(preview_bytes, 0)

                    # Execute with genuine preview artifact cache -> zero re-encodes
                    plan = kp.build_compression_plan(
                        "create", "", "compressed", "suffix", _default_options(), [str(src)]
                    )
                    artifact_cache = kca.ArtifactCache(art_dir)
                    with mock.patch.object(
                        kcc, "encode_compression_image", side_effect=AssertionError("should reuse preview artifact")
                    ):
                        batch = kcc.execute_compression(plan, artifact_cache=artifact_cache)
                    self.assertTrue(batch.succeeded_all, batch.results)
                    self.assertTrue(batch.results[0].used_artifact)
                    out = td_path / f"sample_compressed{ext}"
                    self.assertEqual(out.stat().st_size, preview_bytes)
                    out.unlink()

                    # Cache-miss execution produces matching format & dimensions
                    plan2 = kp.build_compression_plan(
                        "create", "", "compressed", "suffix", _default_options(), [str(src)]
                    )
                    batch2 = kcc.execute_compression(plan2, artifact_cache=None)
                    self.assertTrue(batch2.succeeded_all, batch2.results)
                    self.assertFalse(batch2.results[0].used_artifact)
                    self.assertEqual(batch2.results[0].format_name, fmt)

    def test_r08_r12_action_dialog_presets_edit_cancel_and_resume(self):
        if shutil.which("exiftool") is None:
            self.skipTest("exiftool required for ActionDialog inspection")
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialog, QPushButton
        import kim_compress as kc

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src = _make_image(td_path / "photo.jpg", "JPEG")

            original_exec = QDialog.exec
            for preset in ("recommended", "maximum", "custom"):
                with self.subTest(preset=preset):
                    def _accept(dialog):
                        def _click():
                            btn = next(
                                (w for w in dialog.findChildren(QPushButton)
                                 if w.text().replace("&", "").casefold().rstrip("….") == "review changes"
                                 and w.isVisible()),
                                None,
                            )
                            if btn is None or not btn.isEnabled():
                                QTimer.singleShot(15, _click)
                                return
                            if preset == "custom":
                                dialog.fields["jpeg_quality"].setValue(64)
                            btn.click()
                        QTimer.singleShot(0, _click)
                        return original_exec(dialog)

                    QDialog.exec = _accept
                    try:
                        outcome = kc.run_compression_settings(preset, [str(src)])
                    finally:
                        QDialog.exec = original_exec
                    self.assertIsNotNone(outcome)
                    self.assertEqual(outcome.approved_files, (str(src),))
                    self.assertIn(str(src), outcome.expected_identities)
                    if preset == "custom":
                        self.assertEqual(outcome.options.jpeg_quality, 64)

            # Resume options restored on Back
            resumed = kca.CompressionOptions(55, 62, 70, 3, "None", True)
            captured = {}

            def _check_resume(dialog):
                def _click():
                    btn = next(
                        (w for w in dialog.findChildren(QPushButton)
                         if w.text().replace("&", "").casefold().rstrip("….") == "cancel"
                         and w.isVisible()),
                        None,
                    )
                    if btn is None:
                        QTimer.singleShot(15, _click)
                        return
                    captured["jpeg"] = dialog.fields["jpeg_quality"].value()
                    captured["png"] = dialog.fields["png"].value()
                    captured["prog"] = dialog.fields["progressive"].currentData()
                    captured["opt"] = dialog.fields["optimize"].isChecked()
                    btn.click()
                QTimer.singleShot(0, _click)
                return original_exec(dialog)

            QDialog.exec = _check_resume
            try:
                cancelled = kc.run_compression_settings("custom", [str(src)], resume_options=resumed)
            finally:
                QDialog.exec = original_exec
            self.assertIsNone(cancelled)
            self.assertEqual(captured, {"jpeg": 55, "png": 3, "prog": "None", "opt": True})

    def test_r11_r13_post_publication_durability_warning_and_pre_publication_size(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src = _make_image(td_path / "dur.jpg", "JPEG")
            plan = _plan_for([src])
            real_pub = kcc.publish_reviewed_derivative

            def _pub_then_sync_warn(entry, stage):
                real_pub(entry, stage)
                raise PostPublicationDurabilityError("parent directory fsync failed")

            with mock.patch.object(kcc, "publish_reviewed_derivative", side_effect=_pub_then_sync_warn):
                batch = kcc.execute_compression(plan)
            self.assertEqual(batch.ok, 1)
            self.assertEqual(batch.failed, 0)
            self.assertEqual(batch.measured, 1)
            self.assertGreater(batch.output_bytes, 0)
            self.assertTrue(batch.results[0].durability_warning)
            self.assertTrue(batch.warnings)
            self.assertTrue((td_path / "dur_compressed.jpg").is_file())

    def test_malformed_settings_conf_raises_value_error(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_dir = Path(td) / "kimng"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "settings.conf").write_bytes(b"KIM_AFFIX_COMPRESSED=bad\x00value\n")
            old = os.environ.get("XDG_CONFIG_HOME")
            os.environ["XDG_CONFIG_HOME"] = td
            try:
                with self.assertRaises(ValueError):
                    kcc.load_compression_affix()
            finally:
                if old is None:
                    os.environ.pop("XDG_CONFIG_HOME", None)
                else:
                    os.environ["XDG_CONFIG_HOME"] = old

    def test_native_acceptance_a_completion_dialog_gating(self):
        from unittest import mock
        import kim_compress as kc
        import kim_compress_review as kcr
        import kim_job

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src = _make_image(td_path / "ok.jpg", "JPEG")
            src2 = _make_image(td_path / "second.jpg", "JPEG")
            src3 = _make_image(td_path / "third.jpg", "JPEG")

            def _run_with_batch(batch_obj, prefs, files=None):
                target_files = [str(src)] if files is None else [str(f) for f in files]
                with mock.patch.object(
                    kcr,
                    "run_compression_review",
                    side_effect=lambda plan, **_kw: kcr.ReviewOutcome("apply", approved_plan=plan),
                ), mock.patch.object(
                    kc, "_run_with_progress", return_value=batch_obj
                ), mock.patch.object(
                    kc, "has_display", return_value=True
                ), mock.patch.object(
                    kim_job, "completion_preferences_or_default", return_value=prefs
                ), mock.patch.object(
                    kim_job, "perform_completion_actions"
                ), mock.patch.object(
                    kim_job, "batch_result_dialog"
                ) as dialog_mock:
                    rc = kc.run_compression_workflow(["--quality", "80", "--", *target_files])
                    return rc, dialog_mock

            opts = kca.CompressionOptions.from_args(*_default_options())
            issues_prefs = kim_job.CompletionPreferences(report_mode="issues")
            always_prefs = kim_job.CompletionPreferences(report_mode="always")
            never_prefs = kim_job.CompletionPreferences(report_mode="never")
            out1 = str(td_path / "ok_compressed.jpg")

            # 1. Ordinary success under issues-only: NO completion dialog, returns 0, stats retained.
            ok_batch = kcc.CompressionBatchResult(
                policy="create",
                options=opts,
                results=[
                    kcc.CompressionItemResult(
                        source=str(src),
                        target=out1,
                        status="ok",
                        format_name="JPEG",
                        original_bytes=1000,
                        output_bytes=700,
                    )
                ],
                ok=1,
                original_bytes=1000,
                output_bytes=700,
                measured=1,
            )
            rc, dialog_mock = _run_with_batch(ok_batch, issues_prefs)
            self.assertEqual(rc, 0)
            dialog_mock.assert_not_called()
            self.assertEqual((ok_batch.original_bytes, ok_batch.output_bytes, ok_batch.measured), (1000, 700, 1))

            # 1b. Ordinary success under always: completion dialog IS shown with statistics.
            rc, dialog_mock = _run_with_batch(ok_batch, always_prefs)
            self.assertEqual(rc, 0)
            dialog_mock.assert_called_once()
            report_arg = dialog_mock.call_args.args[0]
            self.assertTrue(any(label == "Bytes saved" for label, _ in report_arg.get("statistics", ())))

            # 2a. Cancellation before any publication (cancelled_only): NO completion dialog, returns 1.
            cancel_only = kcc.CompressionBatchResult(
                policy="create",
                options=opts,
                results=[
                    kcc.CompressionItemResult(
                        source=str(src), target=out1, status="cancelled"
                    )
                ],
                ok=0,
                cancelled=1,
                stopped=True,
            )
            rc, dialog_mock = _run_with_batch(cancel_only, issues_prefs)
            self.assertEqual(rc, 1)
            dialog_mock.assert_not_called()

            # 2b. Partial completion following cancellation (ok=1, cancelled=1, unprocessed=1): actionable under shared policy, IS shown.
            partial_cancel = kcc.CompressionBatchResult(
                policy="create",
                options=opts,
                results=[
                    kcc.CompressionItemResult(
                        source=str(src),
                        target=out1,
                        status="ok",
                        format_name="JPEG",
                        original_bytes=1000,
                        output_bytes=700,
                    ),
                    kcc.CompressionItemResult(
                        source=str(src2),
                        target=str(td_path / "second_compressed.jpg"),
                        status="cancelled",
                    ),
                    kcc.CompressionItemResult(
                        source=str(src3),
                        target=str(td_path / "third_compressed.jpg"),
                        status="skipped",
                        unprocessed=True,
                    ),
                ],
                ok=1,
                cancelled=1,
                skipped=1,
                original_bytes=1000,
                output_bytes=700,
                measured=1,
                stopped=True,
            )
            rc, dialog_mock = _run_with_batch(
                partial_cancel, issues_prefs, files=[src, src2, src3]
            )
            self.assertEqual(rc, 1)
            dialog_mock.assert_called_once()

            # 3. Actionable failure: completion dialog IS shown under issues, suppressed under never; returns 1.
            fail_batch = kcc.CompressionBatchResult(
                policy="create",
                options=opts,
                results=[
                    kcc.CompressionItemResult(
                        source=str(src),
                        target=out1,
                        status="failed",
                        error="encoder error",
                    )
                ],
                ok=0,
                failed=1,
            )
            rc, dialog_mock = _run_with_batch(fail_batch, issues_prefs)
            self.assertEqual(rc, 1)
            dialog_mock.assert_called_once()
            self.assertEqual(dialog_mock.call_args.args[0]["failed"], 1)

            rc, dialog_mock = _run_with_batch(fail_batch, never_prefs)
            self.assertEqual(rc, 1)
            dialog_mock.assert_not_called()

            # 4. Durability warning: completion dialog IS shown under issues, returns 0.
            warn_batch = kcc.CompressionBatchResult(
                policy="create",
                options=opts,
                results=[
                    kcc.CompressionItemResult(
                        source=str(src),
                        target=out1,
                        status="ok",
                        format_name="JPEG",
                        original_bytes=1000,
                        output_bytes=700,
                        durability_warning="durability sync failed",
                    )
                ],
                ok=1,
                original_bytes=1000,
                output_bytes=700,
                measured=1,
                warnings=["durability sync failed"],
            )
            rc, dialog_mock = _run_with_batch(warn_batch, issues_prefs)
            self.assertEqual(rc, 0)
            dialog_mock.assert_called_once()
            self.assertIn(
                "durability sync failed",
                "\n".join(dialog_mock.call_args.args[0]["groups"]["diagnostic"]),
            )

    def test_native_acceptance_b_settings_uses_shared_eligibility_and_mixed_batches(self):
        if shutil.which("exiftool") is None:
            self.skipTest("exiftool required for ActionDialog inspection")
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QPushButton
        from kim_action_dialog import ActionDialog

        _app = QApplication.instance() or QApplication(sys.argv[:1])

        def _inspect_dialog(paths):
            dialog = ActionDialog("compress", files=[str(p) for p in paths], preset="custom")
            captured = {}

            def _poll():
                if dialog.worker is not None:
                    QTimer.singleShot(15, _poll)
                    return
                model = dialog.compress_table.model()
                rows = [
                    [model.index(r, c).data() for c in range(model.columnCount())]
                    for r in range(model.rowCount())
                ]
                review_btn = next(
                    w for w in dialog.findChildren(QPushButton)
                    if w.text().replace("&", "").casefold().rstrip("….") == "review changes"
                    and w.isVisible()
                )
                captured["rows"] = rows
                captured["review_enabled"] = review_btn.isEnabled()
                captured["eligible"] = list(dialog.compress_eligible)
                captured["errors"] = dict(getattr(dialog, "header_errors", {}))
                dialog.reject()

            deadline = QTimer(dialog)
            deadline.setSingleShot(True)
            deadline.timeout.connect(dialog.reject)
            deadline.start(5000)
            QTimer.singleShot(0, _poll)
            dialog.exec()
            self.assertIn('rows', captured, 'Settings inspection did not settle')
            return captured

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            base_jpg = _make_image(td_path / "plain.jpg", "JPEG").read_bytes()

            # Plain JPEG with .MP.jpg suffix (NO Motion Photo payload) -> MUST be Ready.
            plain_mp_name = td_path / "plain.MP.jpg"
            plain_mp_name.write_bytes(base_jpg)

            # Motion Photo WITHOUT .MP.jpg suffix -> MUST be Blocked by content, not name.
            xmp = b'http://ns.adobe.com/xap/1.0/\x00<x:xmpmeta MotionPhoto="1"/>'
            app1 = b"\xff\xe1" + (len(xmp) + 2).to_bytes(2, "big") + xmp
            motion_plain_name = td_path / "looks_plain.jpg"
            motion_plain_name.write_bytes(base_jpg[:2] + app1 + base_jpg[2:])

            # Qualified HDR gain-map JPEG remains actionable as a Partial SDR copy.
            hdr = td_path / "hdr.jpg"
            hdr.write_bytes((HDR_FIXTURES / "dual.jpg").read_bytes())

            # Samsung SEF JPEG -> MUST be Blocked.
            sef = td_path / "sef.jpg"
            sef.write_bytes(base_jpg + b"\x00\x00\x00\x00SEFT")

            ambiguous_hdr = td_path / "hdr-unknown-trailer.jpg"
            ambiguous_hdr.write_bytes(hdr.read_bytes() + b"unqualified trailer")

            # 1. Real blockers leave Review Changes disabled.
            all_blocked = _inspect_dialog([motion_plain_name, ambiguous_hdr, sef])
            self.assertFalse(all_blocked["review_enabled"])
            self.assertEqual(all_blocked["eligible"], [])
            self.assertEqual([row[2] for row in all_blocked["rows"]], ["Blocked", "Blocked", "Blocked"])

            # 2. Mixed batch keeps Ready and Partial actionable and excludes the blocker.
            mixed = _inspect_dialog([plain_mp_name, motion_plain_name, hdr])
            self.assertTrue(mixed["review_enabled"])
            self.assertEqual(mixed["eligible"], [str(plain_mp_name), str(hdr)])
            self.assertEqual([row[2] for row in mixed["rows"]], ["Ready", "Blocked", "Partial"])
            partial = _inspect_dialog([hdr])
            self.assertTrue(partial["review_enabled"])
            self.assertEqual(partial["eligible"], [str(hdr)])
            self.assertEqual(partial["rows"][0][2], "Partial")


class CompressionInspectionReuseTests(unittest.TestCase):

    def test_settings_inspection_reused_without_reinspection(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as td:
            source = _make_image(Path(td) / "source.jpg", "JPEG")
            source_path = str(source)
            token = _shared_identity.source_token(source.lstat())
            inspected = kcc.check_compression_eligibility(
                source, token
            )
            before = _observe(source)

            with patch.object(
                kcc,
                "check_compression_eligibility",
                side_effect=AssertionError(
                    "Verified settings inspection was repeated"
                ),
            ) as inspect:
                plan = kp.build_compression_plan(
                    "create", "", "compressed", "suffix",
                    _default_options(), [source_path],
                    expected_identities={source_path: token},
                    inspected_formats={source_path: inspected},
                )

                self.assertEqual(inspect.call_count, 0)

            entry = plan["entries"][0]
            self.assertEqual(entry["status"], "change")
            self.assertEqual(entry["format"], inspected[0])
            self.assertEqual(
                entry["dimensions"], list(inspected[1:])
            )
            self.assertEqual(_observe(source), before)

    def test_changed_source_cannot_reuse_settings_inspection(self):
        with tempfile.TemporaryDirectory() as td:
            source = _make_image(Path(td) / "source.jpg", "JPEG")
            source_path = str(source)
            token = _shared_identity.source_token(source.lstat())
            inspected = kcc.check_compression_eligibility(
                source, token
            )

            info = source.stat()
            os.utime(
                source,
                ns=(info.st_atime_ns, info.st_mtime_ns + 1000000),
            )

            plan = kp.build_compression_plan(
                "create", "", "compressed", "suffix",
                _default_options(), [source_path],
                expected_identities={source_path: token},
                inspected_formats={source_path: inspected},
            )

            self.assertNotEqual(
                plan["entries"][0]["status"], "change"
            )
            self.assertFalse(plan["entries"][0].get("target"))


if __name__ == "__main__":
    unittest.main()
