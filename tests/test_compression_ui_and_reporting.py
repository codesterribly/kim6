"""Focused regression tests for COMP-UI:
- Compression Review & Settings layout geometry (normal, enlarged, maximized)
- Complete inventory accounting across all 6 categories (every source once)
- Shared batch_result_dialog statistics, settings summary, and Copy Report
- Authoritative shared completion preferences (always, issues, never, headless)
"""

from __future__ import annotations

import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_BIN = REPO_ROOT / "src" / "bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))

import kim_compress as kc
import kim_compress_artifact as kca
import kim_compress_core as kcc
import kim_compress_review as kcr
import kim_job
import kim_preview as preview


def _make_jpeg(path: Path, size: str = "64x48") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["magick", "-size", size, "gradient:red-blue", "-colorspace", "sRGB", str(path)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return path


class CompressionUIAndReportingTests(unittest.TestCase):
    OPT_ARGS = ["85", "85", "80", "6", "Plane", "false"]

    def setUp(self):
        if shutil.which("magick") is None:
            self.skipTest("ImageMagick is required")
        self._tmp = tempfile.TemporaryDirectory(prefix="kim-comp-ui-test-")
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_legacy_show_compression_result_removed(self):
        self.assertFalse(hasattr(kim_job, "show_compression_result"))

    def test_complete_inventory_accounting_every_source_once(self):
        sources = [_make_jpeg(self.root / f"img_{i}.jpg") for i in range(5)]
        blocked = self.root / "unsupported.heic"
        blocked.write_bytes(b"not-a-supported-compression-input")
        out_dir = self.root / "out"
        out_dir.mkdir()

        # Pre-create collision target for img_2 under skip policy.
        (out_dir / "img_2_compressed.jpg").write_bytes(b"existing")

        excluded = [{
            "source": str(blocked),
            "target": "",
            "status": "error",
            "error": "HEIC format is not supported for compression.",
            "note": "HEIC format is not supported for compression.",
        }]
        plan = preview.build_compression_plan(
            "create",
            str(out_dir),
            "compressed",
            "suffix",
            self.OPT_ARGS,
            [str(p) for p in sources],
            excluded_entries=excluded,
            check_eligibility=True,
            collision_policy="skip",
        )

        # Blocked source is in excluded_entries, NEVER in executable entries.
        self.assertEqual(len(plan["entries"]), 5)
        self.assertEqual(len(plan["excluded_entries"]), 1)
        self.assertNotIn(str(blocked), [e["source"] for e in plan["entries"]])
        self.assertEqual(plan["entries"][2]["status"], "skip")

        # Simulate all 6 distinct outcomes across the 6 selected files:
        # img_0: succeeded (published)
        # img_1: failed
        # img_2: collision-skipped (plan status='skip')
        # img_3: cancelled during processing
        # img_4: not processed following cancellation (IM01 cancellation tail status='skipped')
        # unsupported.heic: blocked/excluded during Settings
        published_0 = Path(plan["entries"][0]["target"])
        published_0.write_bytes(b"compressed-jpeg-bytes")

        opts = kca.CompressionOptions.from_args(*self.OPT_ARGS)
        batch = kcc.CompressionBatchResult(
            policy="create",
            options=opts,
            ok=1,
            failed=1,
            cancelled=1,
            skipped=2,
            original_bytes=2000,
            output_bytes=1200,
            measured=1,
            stopped=True,
            settings_summary="JPEG: quality 85, progressive",
            warnings=["durability fsync warning"],
            results=[
                kcc.CompressionItemResult(
                    source=str(sources[0]),
                    target=str(published_0),
                    status="ok",
                    format_name="JPEG",
                    original_bytes=2000,
                    output_bytes=1200,
                    durability_warning="durability fsync warning",
                ),
                kcc.CompressionItemResult(
                    source=str(sources[1]),
                    target=plan["entries"][1]["target"],
                    status="failed",
                    format_name="JPEG",
                    error="encode failed",
                ),
                kcc.CompressionItemResult(
                    source=str(sources[2]),
                    target="",
                    status="skipped",
                    error=plan["entries"][2]["skip_reason"],
                ),
                kcc.CompressionItemResult(
                    source=str(sources[3]),
                    target=plan["entries"][3]["target"],
                    status="cancelled",
                    format_name="JPEG",
                ),
                kcc.CompressionItemResult(
                    source=str(sources[4]),
                    target=plan["entries"][4]["target"],
                    status="skipped",
                    error="",
                ),
            ],
        )

        report = kc.build_compression_batch_report(plan, batch)
        self.assertEqual(report["succeeded"], 1)
        self.assertEqual(report["failed"], 1)
        self.assertEqual(report["skipped"], 1)       # collision-skipped only
        self.assertEqual(report["cancelled"], 1)     # cancelled during processing
        self.assertEqual(report["unprocessed"], 1)   # cancellation tail normalized!
        self.assertEqual(report["excluded"], 1)      # blocked in Settings
        total_accounted = (
            report["succeeded"]
            + report["failed"]
            + report["skipped"]
            + report["cancelled"]
            + report["unprocessed"]
            + report["excluded"]
        )
        self.assertEqual(total_accounted, 6)

        normalized = kc._normalize_compression_results(plan, batch)
        outputs = kim_job.published_batch_outputs(plan["entries"], normalized)
        self.assertEqual(outputs, (str(published_0),))

    def test_statistics_rules_and_copy_report_in_shared_dialog(self):
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        opts = kca.CompressionOptions.from_args(*self.OPT_ARGS)
        out_file = self.root / "saved.jpg"
        out_file.write_bytes(b"abc")

        # 1. Incomplete measurement must include measured-output counts and NOT report misleading savings.
        incomplete = kcc.CompressionBatchResult(
            policy="create", options=opts, ok=2, original_bytes=1000, output_bytes=500, measured=1
        )
        inc_rows = dict(kc._compression_statistics_rows(incomplete))
        self.assertEqual(inc_rows["Measured outputs"], "1 of 2")
        self.assertIn("Unavailable", inc_rows["Size statistics"])
        self.assertNotIn("Bytes saved", inc_rows)

        # 2. Zero published outputs must report Not applicable.
        zero_ok = kcc.CompressionBatchResult(policy="create", options=opts, ok=0, failed=1)
        zero_rows = dict(kc._compression_statistics_rows(zero_ok))
        self.assertIn("Not applicable", zero_rows["Size statistics"])

        # 3. Complete measured savings + Copy Report clipboard content.
        saved_batch = kcc.CompressionBatchResult(
            policy="create",
            options=opts,
            ok=1,
            original_bytes=10_000,
            output_bytes=6_000,
            measured=1,
            settings_summary="JPEG: quality 85, progressive",
            warnings=["sync notice"],
        )
        stats = kc._compression_statistics_rows(saved_batch)
        self.assertEqual(dict(stats)["Percentage saved"], "40.00%")

        report = kim_job.build_batch_result(
            "Compress",
            [],
            [],
            [],
            statistics=stats,
            settings_summary=saved_batch.settings_summary,
        )
        report["succeeded"] = 1
        report["groups"]["diagnostic"].append("sync notice")

        decision = kim_job.CompletionDecision(
            show_report=True,
            show_destinations=True,
            expand_details=False,
            notify=False,
            open_directories=(),
            play_sound=False,
        )
        dialog = kim_job.batch_result_dialog(
            report, decision=decision, outputs=(str(out_file),)
        )
        try:
            self.assertTrue(hasattr(dialog, "copy_report_button"))
            self.assertEqual(dialog.copy_report_button.text(), "Copy Report")
            dialog.copy_report_button.click()
            copied = QApplication.clipboard().text()
            self.assertIn("Compression completed", copied)
            self.assertIn("Succeeded: 1", copied)
            self.assertIn("Bytes saved:", copied)
            self.assertIn("40.00%", copied)
            self.assertIn("JPEG: quality 85, progressive", copied)
            self.assertIn(str(out_file), copied)
            self.assertIn("sync notice", copied)
        finally:
            dialog.close()
            dialog.deleteLater()
            app.processEvents()

        # 4. Destination visibility disabled: Copy Report must omit Saved as / output paths.
        hidden_dest_decision = kim_job.CompletionDecision(
            show_report=True,
            show_destinations=False,
            expand_details=False,
            notify=False,
            open_directories=(),
            play_sound=False,
        )
        dialog_hidden = kim_job.batch_result_dialog(
            report, decision=hidden_dest_decision, outputs=(str(out_file),)
        )
        try:
            app.clipboard().clear()
            dialog_hidden.copy_report_button.click()
            app.processEvents()
            copied_hidden = app.clipboard().text()
            self.assertIn("Compression completed", copied_hidden)
            self.assertIn("Percentage saved: 40.00%", copied_hidden)
            self.assertIn("JPEG: quality 85, progressive", copied_hidden)
            self.assertNotIn("Saved as:", copied_hidden)
            self.assertNotIn(str(out_file), copied_hidden)
        finally:
            dialog_hidden.close()
            dialog_hidden.deleteLater()
            app.processEvents()

    def test_completion_preferences_modes_and_headless_output(self):
        out_file = self.root / "ok_out.jpg"
        out_file.write_bytes(b"ok")
        report = kim_job.build_batch_result(
            "Compress",
            [],
            [],
            [],
            statistics=[("Bytes saved", "400.00 B (400 bytes)")],
            settings_summary="JPEG: quality 85",
        )
        report["succeeded"] = 1

        # Headless under always prints full report including statistics and outputs to stderr.
        buf = io.StringIO()
        with patch.object(
            kim_job,
            "completion_preferences_or_default",
            return_value=kim_job.CompletionPreferences(report_mode="always", show_destinations=True),
        ), patch("sys.stderr", buf):
            decision = kim_job.present_batch_completion(
                report, outputs=(str(out_file),), graphical=False
            )
        self.assertTrue(decision.show_report)
        text = buf.getvalue()
        self.assertIn("Compression completed", text)
        self.assertIn("Bytes saved:", text)
        self.assertIn("JPEG: quality 85", text)
        self.assertIn(str(out_file), text)

        # Notification and sound respect preferences when graphical=True.
        with patch.object(
            kim_job,
            "completion_preferences_or_default",
            return_value=kim_job.CompletionPreferences(
                report_mode="never", notify="always", sound=True
            ),
        ), patch.object(kim_job, "perform_completion_actions") as actions, \
           patch.object(kim_job, "batch_result_dialog") as dlg:
            dec = kim_job.present_batch_completion(
                report, outputs=(str(out_file),), graphical=True, active=True
            )
        self.assertFalse(dec.show_report)
        self.assertTrue(dec.notify)
        self.assertTrue(dec.play_sound)
        actions.assert_called_once()
        dlg.assert_not_called()

    def test_review_layout_geometry_normal_enlarged_maximized_and_details_toggle(self):
        from PySide6.QtWidgets import QApplication, QDialog

        app = QApplication.instance() or QApplication([])
        sources = [_make_jpeg(self.root / f"rev_{i}.jpg") for i in range(4)]
        out_dir = self.root / "out_rev"
        out_dir.mkdir()
        excluded = [{
            "source": str(self.root / "blocked.heic"),
            "target": "",
            "status": "error",
            "error": "HEIC is not supported for compression.",
            "note": "HEIC is not supported for compression.",
        }]
        plan = preview.build_compression_plan(
            "create",
            str(out_dir),
            "compressed",
            "suffix",
            self.OPT_ARGS,
            [str(p) for p in sources],
            excluded_entries=excluded,
            check_eligibility=True,
        )
        opts = kca.CompressionOptions.from_args(*self.OPT_ARGS)
        measurements = {}

        def inspect_layout(dlg):
            dlg.show()
            app.processEvents()

            # Verify excluded row is visible and inspectable in Review table.
            statuses = [dlg.table.item(r, 2).text() for r in range(dlg.table.rowCount())]
            measurements["statuses"] = statuses

            for label, w, h in (("normal", 780, 620), ("enlarged", 1100, 900), ("maximized", 1500, 1080)):
                dlg.resize(w, h)
                app.processEvents()
                dlg.layout().activate()
                app.processEvents()
                measurements[label] = {
                    "table_h": dlg.table.height(),
                    "btn_h": dlg.details_button.height(),
                    "btn_hint_h": dlg.details_button.sizeHint().height(),
                    "gap": dlg.details_button.geometry().top() - dlg.table.geometry().bottom(),
                    "details_visible": dlg.details.isVisible(),
                    "canvas_h": dlg.canvases[0].height(),
                }

            # Toggle Show details on and off.
            dlg.details_button.click()
            app.processEvents()
            measurements["details_open"] = {
                "visible": dlg.details.isVisible(),
                "btn_h": dlg.details_button.height(),
                "btn_text": dlg.details_button.text(),
            }
            dlg.details_button.click()
            app.processEvents()
            measurements["details_closed"] = {
                "visible": dlg.details.isVisible(),
                "btn_text": dlg.details_button.text(),
            }

            # Splitter adjustment works.
            dlg.review_splitter.setSizes([500, 260])
            app.processEvents()
            measurements["splitter_sizes"] = dlg.review_splitter.sizes()
            return QDialog.Rejected

        with patch.object(kcr.CompressionReview, "exec", inspect_layout):
            kcr.run_compression_review(
                plan,
                sources=[str(p) for p in sources],
                affix="compressed",
                position="suffix",
                option_args=self.OPT_ARGS,
                policy="create",
                destination=str(out_dir),
                interactive=True,
                options=opts,
                cache_dir=self.root / "cache",
                artifact_dir=self.root / "artifacts",
            )

        self.assertEqual(measurements["statuses"].count("Ready"), 4)
        self.assertEqual(measurements["statuses"].count("Excluded"), 1)

        # Inventory absorbs vertical space as dialog grows.
        self.assertGreater(measurements["enlarged"]["table_h"], measurements["normal"]["table_h"])
        self.assertGreater(measurements["maximized"]["table_h"], measurements["enlarged"]["table_h"])

        # Show details stays compact and adjacent to inventory; collapsed details consume no space.
        for label in ("normal", "enlarged", "maximized"):
            m = measurements[label]
            self.assertLessEqual(m["btn_h"], m["btn_hint_h"] + 4, label)
            self.assertLessEqual(m["gap"], 14, label)
            self.assertFalse(m["details_visible"], label)
            self.assertGreaterEqual(m["canvas_h"], 145, label)

        self.assertTrue(measurements["details_open"]["visible"])
        self.assertEqual(measurements["details_open"]["btn_text"], "Hide details")
        self.assertFalse(measurements["details_closed"]["visible"])
        self.assertEqual(measurements["details_closed"]["btn_text"], "Show details")
        self.assertGreater(measurements["splitter_sizes"][0], measurements["splitter_sizes"][1])

    def test_settings_layout_and_unsupported_heic_has_no_encoder_tab(self):
        from PySide6.QtWidgets import QApplication
        import time
        from kim_action_dialog import ActionDialog

        app = QApplication.instance() or QApplication([])
        jpg = _make_jpeg(self.root / "ok.jpg")
        heic = self.root / "unsupported.heic"
        heic.write_bytes(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00heic")

        dialog = ActionDialog("compress", files=[str(jpg), str(heic)], preset="custom")
        try:
            dialog.show()
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                app.processEvents()
                if dialog.worker is None and (
                    dialog.compression_type.count() > 0 or dialog.header_errors
                ):
                    break
                time.sleep(0.02)

            dialog.resize(680, 520)
            app.processEvents()
            h_small = dialog.compress_table.height()

            dialog.resize(1000, 860)
            app.processEvents()
            h_large = dialog.compress_table.height()

            self.assertGreater(h_large, h_small)
            tab_values = [
                dialog.compression_type.tabData(i)
                for i in range(dialog.compression_type.count())
            ]
            self.assertIn("ALL", tab_values)
            self.assertIn("JPEG", tab_values)
            self.assertNotIn("HEIC", tab_values)
            self.assertNotIn("HEIF", tab_values)
            self.assertEqual(dialog.compress_table.rowCount(), 2)
        finally:
            dialog.close()
            dialog.deleteLater()
            app.processEvents()

    def test_back_navigation_and_destination_replan_preserve_excluded_entries(self):
        from kim_compress import (
            CompressionSettingsOutcome,
            run_compression_workflow,
        )
        from kim_compress_core import CompressionOptions
        from kim_compress_review import ReviewOutcome
        from kim_job import CompletionPreferences

        jpg = _make_jpeg(self.root / "eligible.jpg")
        st = os.stat(jpg)
        jpg_token = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        heic = self.root / "blocked.heic"
        heic.write_bytes(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00heic")
        alt_dir = self.root / "alt_out"
        alt_dir.mkdir()

        options = CompressionOptions(
            jpeg_quality=80,
            png_level=6,
            webp_quality=80,
            avif_quality=35,
            jpeg_scan="Plane",
            jpeg_optimize=False,
        )
        excluded = (
            {
                "source": str(heic),
                "status": "error",
                "reason": "Unsupported image format for compression: HEIC",
            },
        )
        settings_calls = 0

        def fake_settings(*_args, **_kwargs):
            nonlocal settings_calls
            settings_calls += 1
            return CompressionSettingsOutcome(
                options=options,
                approved_files=(str(jpg),),
                expected_identities={str(jpg): jpg_token},
                preset_adjusted=False,
                excluded_entries=excluded,
            )

        seen_plans = []
        review_calls = 0

        def fake_review(plan, *_args, replan_destination=None, **_kwargs):
            nonlocal review_calls
            review_calls += 1
            seen_plans.append(plan)
            if review_calls == 1:
                return ReviewOutcome(
                    action="back", value="", draft_plan=plan
                )
            replanned = replan_destination(str(alt_dir), plan)
            seen_plans.append(replanned)
            return ReviewOutcome(
                action="apply", value=str(alt_dir), approved_plan=replanned
            )

        presented = {}

        def fake_present(result, **kwargs):
            presented["result"] = result
            presented["kwargs"] = kwargs

        def fail_on_error(title, msg):
            raise AssertionError(f"Unexpected error dialog: {title}: {msg}")

        argv = ["--interactive", "--custom", "--", str(jpg), str(heic)]

        with (
            patch("kim_compress.run_compression_settings", side_effect=fake_settings),
            patch("kim_compress_review.run_compression_review", side_effect=fake_review),
            patch("kim_compress.present_batch_completion", side_effect=fake_present),
            patch("kim_compress._show_error", side_effect=fail_on_error),
            patch(
                "kim_job.load_completion_preferences",
                return_value=CompletionPreferences(report_mode="always"),
            ),
        ):
            rc = run_compression_workflow(argv)

        self.assertEqual(rc, 0)
        self.assertEqual(settings_calls, 2)
        self.assertEqual(review_calls, 2)
        # Initial plan, second plan after Back, and replanned destination all
        # retain the blocked HEIC in excluded_entries and NEVER in executable entries.
        self.assertEqual(len(seen_plans), 3)
        for plan in seen_plans:
            self.assertEqual([e["source"] for e in plan["entries"]], [str(jpg)])
            self.assertEqual(
                [e["source"] for e in plan["excluded_entries"]], [str(heic)]
            )
        # Completion report accounts for both the published JPEG and excluded HEIC.
        report = presented["result"]
        total = sum(
            report[k]
            for k in (
                "succeeded",
                "failed",
                "excluded",
                "skipped",
                "cancelled",
                "unprocessed",
            )
        )
        self.assertEqual(total, 2)
        self.assertEqual(report["succeeded"], 1)
        self.assertEqual(report["excluded"], 1)
        self.assertEqual(report["failed"], 0)
        self.assertTrue((alt_dir / "eligible_compressed.jpg").is_file())
        self.assertFalse((alt_dir / "blocked_compressed.heic").exists())

    def test_im01_cancellation_before_admission_and_unreached_collision_skip_accounting(self):
        import kim_preview

        # Build a real plan with:
        # - a.jpg (change)
        # - b.jpg (collision-skipped in plan: status='skip')
        # - c.jpg (change)
        # - d.heic (excluded during Settings/Review)
        a = _make_jpeg(self.root / "a.jpg")
        b = _make_jpeg(self.root / "b.jpg")
        c = _make_jpeg(self.root / "c.jpg")
        d = self.root / "d.heic"
        d.write_bytes(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00heic")
        # Occupy b_compressed.jpg so collision_policy='skip' marks b.jpg as status='skip'.
        (self.root / "b_compressed.jpg").write_bytes(b"existing")

        plan = kim_preview.build_compression_plan(
            "create",
            "",
            "compressed",
            "suffix",
            self.OPT_ARGS,
            [str(a), str(b), str(c)],
            excluded_entries=[
                {
                    "source": str(d),
                    "status": "error",
                    "error": "Unsupported format for compression",
                }
            ],
            check_eligibility=True,
            collision_policy="skip",
        )
        statuses = {Path(e["source"]).name: e["status"] for e in plan["entries"]}
        self.assertEqual(statuses, {"a.jpg": "change", "b.jpg": "skip", "c.jpg": "change"})

        # Case 1: Actual IM01 cancellation BEFORE admission (_finish_cancelled).
        # None of a/b/c were reached, so all 3 must be unprocessed, d excluded, 0 skipped.
        batch_before = kcc.execute_compression(plan, cancelled=lambda: True)
        self.assertTrue(batch_before.stopped)
        self.assertTrue(all(item.unprocessed for item in batch_before.results))
        report_before = kc.build_compression_batch_report(plan, batch_before)
        self.assertEqual(report_before["unprocessed"], 3)
        self.assertEqual(report_before["excluded"], 1)
        self.assertEqual(report_before["skipped"], 0)
        self.assertEqual(report_before["succeeded"], 0)
        self.assertEqual(report_before["failed"], 0)
        self.assertEqual(report_before["cancelled"], 0)
        self.assertEqual(
            sum(
                report_before[k]
                for k in ("succeeded", "failed", "skipped", "cancelled", "unprocessed", "excluded")
            ),
            4,
        )

        # Case 2: Mid-batch cancellation BEFORE reaching collision-skipped b.jpg.
        opts = kca.CompressionOptions.from_args(*self.OPT_ARGS)
        mid_before_skip = kcc.CompressionBatchResult(
            policy="create",
            options=opts,
            results=[
                kcc.CompressionItemResult(
                    source=str(a), target=plan["entries"][0]["target"], status="cancelled"
                ),
                kcc.CompressionItemResult(
                    source=str(b),
                    target="",
                    status="skipped",
                    error=plan["entries"][1].get("skip_reason", ""),
                    unprocessed=True,
                ),
                kcc.CompressionItemResult(
                    source=str(c),
                    target=plan["entries"][2]["target"],
                    status="skipped",
                    unprocessed=True,
                ),
            ],
            cancelled=1,
            skipped=2,
            stopped=True,
        )
        report_mid_before = kc.build_compression_batch_report(plan, mid_before_skip)
        self.assertEqual(report_mid_before["cancelled"], 1)
        self.assertEqual(report_mid_before["unprocessed"], 2)
        self.assertEqual(report_mid_before["skipped"], 0)
        self.assertEqual(report_mid_before["excluded"], 1)
        self.assertEqual(
            sum(
                report_mid_before[k]
                for k in ("succeeded", "failed", "skipped", "cancelled", "unprocessed", "excluded")
            ),
            4,
        )

        # Case 3: Mid-batch cancellation AFTER reaching collision-skipped b.jpg.
        mid_after_skip = kcc.CompressionBatchResult(
            policy="create",
            options=opts,
            results=[
                kcc.CompressionItemResult(
                    source=str(a),
                    target=plan["entries"][0]["target"],
                    status="ok",
                    format_name="JPEG",
                    original_bytes=100,
                    output_bytes=80,
                ),
                kcc.CompressionItemResult(
                    source=str(b),
                    target="",
                    status="skipped",
                    error=plan["entries"][1].get("skip_reason", ""),
                    unprocessed=False,
                ),
                kcc.CompressionItemResult(
                    source=str(c),
                    target=plan["entries"][2]["target"],
                    status="cancelled",
                ),
            ],
            ok=1,
            skipped=1,
            cancelled=1,
            original_bytes=100,
            output_bytes=80,
            measured=1,
            stopped=True,
        )
        report_mid_after = kc.build_compression_batch_report(plan, mid_after_skip)
        self.assertEqual(report_mid_after["succeeded"], 1)
        self.assertEqual(report_mid_after["skipped"], 1)
        self.assertEqual(report_mid_after["cancelled"], 1)
        self.assertEqual(report_mid_after["unprocessed"], 0)
        self.assertEqual(report_mid_after["excluded"], 1)
        self.assertEqual(
            sum(
                report_mid_after[k]
                for k in ("succeeded", "failed", "skipped", "cancelled", "unprocessed", "excluded")
            ),
            4,
        )

        # Case 4: Shared build_batch_result() boundary for ordinary derivative workflows
        # (e.g. Convert/Resize) when cancelled before reaching a status='skip' plan entry.
        generic_report = kim_job.build_batch_result(
            "Convert",
            plan["entries"] + plan["excluded_entries"],
            [e["source"] for e in plan["entries"]],
            [{"source": str(a), "cancelled": True}],
            stopped=True,
        )
        self.assertEqual(generic_report["cancelled"], 1)
        self.assertEqual(generic_report["unprocessed"], 2)  # b.jpg + c.jpg
        self.assertEqual(generic_report["excluded"], 1)     # d.heic ONLY (b.jpg not double-counted!)
        self.assertEqual(generic_report["skipped"], 0)

    def test_real_mixed_selection_settings_review_apply_without_mocking_approval(self):
        import time
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QPushButton
        from kim_action_dialog import ActionDialog
        from kim_compress_review import CompressionReview

        app = QApplication.instance() or QApplication([])
        good = _make_jpeg(self.root / "good.jpg")
        heic = self.root / "unsupported.heic"
        heic.write_bytes(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00heic")
        corrupt = self.root / "corrupt.jpg"
        corrupt.write_bytes(b"not a valid jpeg payload")

        real_action_exec = ActionDialog.exec
        real_review_exec = CompressionReview.exec
        captured_review_plan = {}

        def _auto_accept_settings(dialog):
            def _poll():
                if dialog.worker is None and (
                    dialog.compression_type.count() > 0 or dialog.header_errors
                ):
                    dialog.accept()
                    return
                QTimer.singleShot(20, _poll)

            QTimer.singleShot(20, _poll)
            return real_action_exec(dialog)

        def _auto_approve_review(dialog):
            def _poll_apply():
                apply_btn = next(
                    (
                        btn
                        for btn in dialog.findChildren(QPushButton)
                        if "Apply" in btn.text() or "Compress" in btn.text()
                    ),
                    None,
                )
                if apply_btn is not None and apply_btn.isEnabled():
                    apply_btn.click()
                    return
                QTimer.singleShot(20, _poll_apply)

            QTimer.singleShot(20, _poll_apply)
            return real_review_exec(dialog)

        presented = {}

        def _capture_present(report, **kwargs):
            presented["report"] = report
            presented["kwargs"] = kwargs

        def _fail_on_error(title, msg):
            raise AssertionError(f"Unexpected error dialog: {title}: {msg}")

        normalize_calls = 0
        real_normalize = kc._normalize_compression_results

        def _counting_normalize(approved_plan, batch):
            nonlocal normalize_calls
            normalize_calls += 1
            captured_review_plan["plan"] = approved_plan
            return real_normalize(approved_plan, batch)

        with (
            patch.object(ActionDialog, "exec", _auto_accept_settings),
            patch.object(CompressionReview, "exec", _auto_approve_review),
            patch.object(kc, "present_batch_completion", side_effect=_capture_present),
            patch.object(kc, "_show_error", side_effect=_fail_on_error),
            patch.object(kc, "_normalize_compression_results", side_effect=_counting_normalize),
            patch.object(kc, "has_display", return_value=True),
        ):
            rc = kc.run_compression_workflow(
                ["--interactive", "--custom", "--", str(good), str(heic), str(corrupt)]
            )

        self.assertEqual(rc, 0)
        # Results normalized exactly once and reused for report + published outputs.
        self.assertEqual(normalize_calls, 1)

        # Approved plan keeps excluded sources strictly non-executable.
        plan = captured_review_plan["plan"]
        self.assertEqual([e["source"] for e in plan["entries"]], [str(good)])
        excluded_sources = {e["source"] for e in plan["excluded_entries"]}
        self.assertEqual(excluded_sources, {str(heic), str(corrupt)})

        # Only the eligible JPEG was published; excluded files never published.
        published_target = Path(plan["entries"][0]["target"])
        self.assertTrue(published_target.is_file())
        self.assertEqual(
            [p for p in published_target.parent.iterdir() if "unsupported" in p.name and p != heic],
            [],
        )
        self.assertEqual(
            [p for p in published_target.parent.iterdir() if "corrupt" in p.name and p != corrupt],
            [],
        )

        # Completion report accounts for all 3 selected files exactly once with specific reasons.
        report = presented["report"]
        self.assertEqual(report["succeeded"], 1)
        self.assertEqual(report["excluded"], 2)
        self.assertEqual(report["failed"], 0)
        self.assertEqual(report["skipped"], 0)
        self.assertEqual(report["cancelled"], 0)
        self.assertEqual(report["unprocessed"], 0)
        self.assertEqual(presented["kwargs"]["outputs"], (str(published_target),))

        excluded_details = "\n".join(report["groups"]["excluded"])
        self.assertIn(str(heic), excluded_details)
        self.assertIn(str(corrupt), excluded_details)
        # Confirm actual inspection reasons survived (not generic placeholder).
        for entry_text in report["groups"]["excluded"]:
            self.assertNotIn("Excluded during review", entry_text)


if __name__ == "__main__":
    unittest.main()
