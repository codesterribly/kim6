"""Regression coverage for proportional JPEG preservation authority."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from kim_jpeg_gainmap import (
    GainMapError,
    hdr_resize_gain_dimensions,
    require_proportional_thumbnail_resize,
)

from kim_image_encoding import planned_geometry


class TestResizePreservationAuthority(unittest.TestCase):
    def test_proportional_geometry_accepts_normal_rounding(self):
        cases = (
            ((5568, 4872), (2784, 2436)),
            ((7808, 4416), (3904, 2208)),
            ((4080, 3072), (1200, 904)),
            ((3072, 4080), (614, 816)),
        )

        for original, target in cases:
            with self.subTest(
                original=original,
                target=target,
            ):
                require_proportional_thumbnail_resize(
                    original, target
                )

    def test_proportional_geometry_refuses_distortion(self):
        with self.assertRaises(GainMapError):
            require_proportional_thumbnail_resize(
                (5568, 4872),
                (1000, 1000),
            )

    def test_proportional_geometry_refuses_empty_dimensions(self):
        with self.assertRaises(GainMapError):
            require_proportional_thumbnail_resize(
                (4080, 3072),
                (0, 100),
            )

    def test_gain_map_preserves_sampling_density(self):
        observed = SimpleNamespace(
            base_header=SimpleNamespace(
                width=3072,
                height=4080,
            ),
            gain_header=SimpleNamespace(
                width=767,
                height=1019,
            ),
        )

        self.assertEqual(
            hdr_resize_gain_dimensions(
                observed, (1536, 2040)
            ),
            (384, 510),
        )

        self.assertEqual(
            hdr_resize_gain_dimensions(
                observed, (614, 816)
            ),
            (153, 204),
        )

    def test_ordinary_jpeg_classification_reuses_observation(self):
        from kim_image_encoding import (
            inspect_jpeg_resize_auxiliary,
        )

        data = b"\xff\xd8\xff\xd9"

        with (
            patch(
                "kim_jpeg_gainmap.protected_read",
                return_value=data,
            ) as reader,
            patch(
                "kim_jpeg_gainmap.scan",
                return_value=(len(data), []),
            ) as scanner,
            patch(
                "kim_samsung_sef.qualify_descriptive_sef_data",
                return_value=b"",
            ) as qualify,
        ):
            result = inspect_jpeg_resize_auxiliary(
                "unused.jpg",
                "50%",
            )

        self.assertEqual(
            result,
            ("ordinary", None, b""),
        )

        reader.assert_called_once()
        scanner.assert_called_once_with(data)

        qualify.assert_called_once_with(
            data,
            end=len(data),
            segments=[],
        )

    def test_authoritative_resize_geometry(self):
        self.assertEqual(
            tuple(planned_geometry(
                3072, 4080, "50%"
            )),
            (1536, 2040),
        )

        self.assertEqual(
            tuple(planned_geometry(
                4080, 3072, "1200x1200"
            )),
            (1200, 904),
        )

    def test_resize_partial_review_binds_loss_and_publishes_only_actionable_outputs(self):
        import copy
        import os
        from pathlib import Path
        import subprocess
        import tempfile
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QTableWidget
        from kim_action_dialog import resize_output_review
        from kim_image_encoding import execute_reviewed_image_batch, verify_image_approval_against_request
        from kim_jpeg_gainmap import scan
        from kim_preview import replan_review_destinations
        from test_compress_py01 import _observe

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ready, partial, blocked = (root / f"{name}.jpg" for name in ("ready", "partial", "blocked"))
            subprocess.run(["magick", "-size", "24x20", "gradient:red-blue", str(ready)],
                           check=True, timeout=5)
            fixture = Path(__file__).resolve().parent / "fixtures/hdr/dual.jpg"
            partial.write_bytes(fixture.read_bytes())
            blocked.write_bytes(b"unreadable")
            sources = [ready, partial, blocked]
            for path in sources:
                os.utime(path, ns=(1_600_000_000_000_000_000, path.stat().st_mtime_ns))
            before = list(map(_observe, sources))
            targets = [path.with_stem(path.stem + "_resized") for path in sources]
            chosen = {str(path): (target.name, "jpg") for path, target in zip(sources, targets)}
            captured = []
            timer = QTimer()
            timeout = QTimer()
            timeout.setSingleShot(True)

            def interact():
                dialog = app.activeModalWidget()
                if not isinstance(dialog, QDialog):
                    return
                table = dialog.findChild(QTableWidget)
                box = dialog.findChild(QDialogButtonBox)
                if table is None or box is None:
                    return
                apply = box.button(QDialogButtonBox.Ok)
                if not apply.isEnabled():
                    return
                captured.extend(table.item(i, 4).text() for i in range(table.rowCount()))
                apply.click()

            def reject():
                dialog = app.activeModalWidget()
                if isinstance(dialog, QDialog):
                    dialog.reject()

            timer.timeout.connect(interact)
            timeout.timeout.connect(reject)
            timer.start(10)
            timeout.start(3000)
            try:
                outcome = resize_output_review(
                    [(str(path), str(target), "Ready", "") for path, target in zip(sources, targets)],
                    chosen, None, str(root), "160x100!", "auto",
                )
            finally:
                timer.stop()
                timeout.stop()

            self.assertEqual(outcome["status"], "approved")
            self.assertEqual(captured, ["Ready", "Partial", "Blocked"])
            plan = outcome["plan"]
            self.assertEqual([entry["source"] for entry in plan["excluded_entries"]], [str(blocked)])
            self.assertEqual([entry["target"] for entry in plan["entries"]], list(map(str, targets[:2])))
            self.assertIn("HDR gain map will not be retained", plan["entries"][1]["warnings"][0])
            request = dict(operation="resize", policy="create", sources=list(map(str, sources)),
                           destination=str(root), config=dict(geometry="160x100!", resize_filter="auto",
                                                               auto_orient=False))
            for warnings, classification in (([], "Ready"), (["Different loss"], "Partial")):
                altered = copy.deepcopy(plan)
                altered["entries"][1].update(warnings=warnings, preservation_class=classification)
                with self.assertRaisesRegex(ValueError, "preservation disclosures"):
                    verify_image_approval_against_request(altered, request)

            shared = root / "new destination"
            shared.mkdir()
            revised, _ = replan_review_destinations(
                [(entry["source"], entry["target"], entry["preservation_class"],
                  " ".join(entry["warnings"])) for entry in plan["entries"]]
                + [(str(blocked), "", "Blocked", "Unreadable")],
                {entry["source"]: entry["identity"] for entry in plan["entries"]},
                chosen, str(shared),
            )
            self.assertEqual([row[2] for row in revised], ["Ready", "Partial", "Blocked"])
            self.assertEqual(revised[1][1], str(shared / targets[1].name))
            self.assertEqual(revised[1][3], plan["entries"][1]["warnings"][0])
            altered = copy.deepcopy(plan)
            altered.pop("preservation_digest")
            with self.assertRaisesRegex(ValueError, "preservation disclosures"):
                verify_image_approval_against_request(altered, request)
            results = execute_reviewed_image_batch(plan, expected_request=request)
            self.assertEqual(sum(bool(item.get("ok")) for item in results), 2)
            self.assertFalse(targets[2].exists())
            for path in targets[:2]:
                self.assertEqual(subprocess.check_output(
                    ["magick", str(path), "-format", "%m %wx%h", "info:"], timeout=5),
                    b"JPEG 160x100")
            data = targets[1].read_bytes()
            self.assertEqual(scan(data)[0], len(data))
            self.assertEqual(list(map(_observe, sources)), before)


if __name__ == "__main__":
    unittest.main()
