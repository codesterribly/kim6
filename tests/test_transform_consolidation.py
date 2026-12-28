"""Consolidated Rotate, Flip and Flop workflow verification."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QInputDialog

import kim_action_dialog as kad
import kim_image_encoding as encoding
import kim_transform as kt
from kim_process import identity


def _make_asymmetric_png(path: Path, width: int = 24, height: int = 16, *, red_quadrant: str = "TL") -> Path:
    """Create an asymmetric PNG with four distinct quadrant colors."""
    image = QImage(width, height, QImage.Format_RGB32)
    colors = {
        "TL": QColor(255, 0, 0),
        "TR": QColor(0, 255, 0),
        "BL": QColor(0, 0, 255),
        "BR": QColor(255, 255, 0),
    }
    if red_quadrant == "TR":
        colors = {"TL": QColor(0, 255, 0), "TR": QColor(255, 0, 0), "BL": QColor(255, 255, 0), "BR": QColor(0, 0, 255)}
    mx, my = width // 2, height // 2
    for y in range(height):
        for x in range(width):
            q = ("T" if y < my else "B") + ("L" if x < mx else "R")
            image.setPixelColor(x, y, colors[q])
    assert image.save(str(path), "PNG")
    return path


def _quadrant_rgb(path: Path) -> dict[str, tuple[int, int, int]]:
    image = QImage(str(path))
    assert not image.isNull(), f"Cannot read {path}"
    w, h = image.width(), image.height()
    points = {
        "TL": (w // 4, h // 4),
        "TR": (3 * w // 4, h // 4),
        "BL": (w // 4, 3 * h // 4),
        "BR": (3 * w // 4, 3 * h // 4),
    }
    out = {}
    for key, (x, y) in points.items():
        c = image.pixelColor(x, y)
        out[key] = (c.red(), c.green(), c.blue())
    return out


def _dominant(rgb: tuple[int, int, int]) -> str:
    r, g, b = rgb
    if r > 180 and g > 180 and b < 80:
        return "Y"
    if r > 180 and g < 80 and b < 80:
        return "R"
    if g > 180 and r < 80 and b < 80:
        return "G"
    if b > 180 and r < 80 and g < 80:
        return "B"
    return f"({r},{g},{b})"


def _wait_ready(app, dialog, timeout=15.0):
    deadline = time.monotonic() + timeout
    while (dialog.queue or dialog.tasks) and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert not dialog.queue and not dialog.tasks, f"Inspection timed out: {dialog.counts}"


class TransformConsolidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_all_presets_and_destination_controls(self):
        with tempfile.TemporaryDirectory(prefix="kimng-transform-ui-") as tmp:
            root = Path(tmp)
            src = _make_asymmetric_png(root / "photo.png")
            alt_dir = root / "out"
            alt_dir.mkdir()

            expected_order = ("270", "90", "180", "custom", "EXIF", "flip", "flop", "SKIP")
            for preset in ("90", "270", "180", "EXIF", "custom", "flip", "flop"):
                with self.subTest(preset=preset):
                    dialog = kad.TransformBatchDialog([str(src)], preset, naming={})
                    try:
                        self.assertEqual(
                            tuple(c[1] for c in dialog.CHOICES),
                            expected_order,
                        )
                        self.assertEqual(dialog.rows[0]["mode"], preset)
                        self.assertFalse(dialog.beside_button.isEnabled())
                        dialog.destination_entry.setText(str(alt_dir))
                        self.assertTrue(dialog.beside_button.isEnabled())
                        dialog.beside_button.click()
                        self.assertEqual(dialog.destination_entry.text(), "")
                        self.assertFalse(dialog.beside_button.isEnabled())
                    finally:
                        dialog.reject()
                        self.app.processEvents()

    def test_apply_custom_to_all_prompts_once(self):
        with tempfile.TemporaryDirectory(prefix="kimng-transform-custom-") as tmp:
            root = Path(tmp)
            files = [str(_make_asymmetric_png(root / f"img{i}.png")) for i in range(3)]
            dialog = kad.TransformBatchDialog(files, "90", naming={})
            try:
                with patch.object(QInputDialog, "getDouble", return_value=(33.5, True)) as prompt:
                    dialog._apply_all_clicked("custom")
                self.assertEqual(prompt.call_count, 1)
                for row in dialog.rows:
                    self.assertEqual(row["mode"], "custom")
                    self.assertEqual(dialog.action(row), "33.5")
            finally:
                dialog.reject()
                self.app.processEvents()

    def test_mixed_batch_pixel_orientation_affixes_and_approval_binding(self):
        naming = {
            "position": "suffix",
            "rotate": "rotated",
            "EXIF": "auto_rotated",
            "flip": "flipped_vertical",
            "flop": "flopped_horizontal",
        }
        actions = [
            ("r90.png", "90", None),
            ("r180.png", "180", None),
            ("rcustom.png", "custom", 37.5),
            ("rexif.png", "EXIF", None),
            ("vflip.png", "flip", None),
            ("hflop.png", "flop", None),
            ("skip.png", "SKIP", None),
        ]
        with tempfile.TemporaryDirectory(prefix="kimng-transform-mixed-") as tmp:
            root = Path(tmp)
            out_dir = root / "out"
            out_dir.mkdir()
            sources = []
            originals = {}
            for name, _, _ in actions:
                p = _make_asymmetric_png(root / name)
                sources.append(str(p))
                originals[name] = (identity(p), p.read_bytes())

            dialog = kad.TransformBatchDialog(sources, "90", destination=str(out_dir), naming=naming)
            try:
                for idx, (_name, mode, custom) in enumerate(actions):
                    dialog.set_row_action(idx, mode, custom)
                _wait_ready(self.app, dialog)

                request = kad._capture_transform_request(dialog)
                plan, review_rows, errors = dialog.build_review_plan()
                kad._bind_transform_outputs(request, plan)

                self.assertFalse(errors, errors)
                self.assertEqual(plan["operation"], "transform")
                self.assertEqual(plan["policy"], "create")
                self.assertEqual(len(plan["entries"]), 6)
                self.assertEqual(len(plan["excluded_entries"]), 1)
                self.assertEqual(len(review_rows), 6)

                # Mutating an approved action must invalidate approval.
                tampered = dict(plan)
                tampered["entries"] = [dict(e) for e in plan["entries"]]
                tampered["entries"][0]["action"] = "270"
                with self.assertRaises(ValueError):
                    encoding.verify_image_approval_against_request(tampered, request)

                results = encoding.execute_reviewed_image_batch(
                    plan, expected_request=request
                )
                self.assertEqual(len(results), 6)
                self.assertTrue(all(r.get("ok") for r in results), results)

                targets = {Path(e["source"]).name: Path(e["target"]) for e in plan["entries"]}
                self.assertEqual(targets["r90.png"].name, "r90_rotated.png")
                self.assertEqual(targets["r180.png"].name, "r180_rotated.png")
                self.assertEqual(targets["rcustom.png"].name, "rcustom_rotated.png")
                self.assertEqual(targets["rexif.png"].name, "rexif_auto_rotated.png")
                self.assertEqual(targets["vflip.png"].name, "vflip_flipped_vertical.png")
                self.assertEqual(targets["hflop.png"].name, "hflop_flopped_horizontal.png")
                self.assertNotIn("skip.png", targets)
                self.assertFalse((out_dir / "skip.png").exists())

                # Verify actual pixel orientations (TL=R, TR=G, BL=B, BR=Y).
                r90 = {k: _dominant(v) for k, v in _quadrant_rgb(targets["r90.png"]).items()}
                self.assertEqual(r90, {"TL": "B", "TR": "R", "BL": "Y", "BR": "G"})

                r180 = {k: _dominant(v) for k, v in _quadrant_rgb(targets["r180.png"]).items()}
                self.assertEqual(r180, {"TL": "Y", "TR": "B", "BL": "G", "BR": "R"})

                rexif = {k: _dominant(v) for k, v in _quadrant_rgb(targets["rexif.png"]).items()}
                self.assertEqual(rexif, {"TL": "R", "TR": "G", "BL": "B", "BR": "Y"})

                vflip = {k: _dominant(v) for k, v in _quadrant_rgb(targets["vflip.png"]).items()}
                self.assertEqual(vflip, {"TL": "B", "TR": "Y", "BL": "R", "BR": "G"})

                hflop = {k: _dominant(v) for k, v in _quadrant_rgb(targets["hflop.png"]).items()}
                self.assertEqual(hflop, {"TL": "G", "TR": "R", "BL": "Y", "BR": "B"})

                # Custom angle expands bounding box.
                custom_img = QImage(str(targets["rcustom.png"]))
                self.assertGreater(custom_img.width(), 24)
                self.assertGreater(custom_img.height(), 16)

                # Originals completely untouched.
                for name, (before_id, before_bytes) in originals.items():
                    p = root / name
                    self.assertEqual(identity(p), before_id)
                    self.assertEqual(p.read_bytes(), before_bytes)
            finally:
                dialog.reject()
                self.app.processEvents()

    def test_cli_arg_parsing_covers_all_routes(self):
        cases = [
            (["rotate", "--preview", "--exif", "--", "a.jpg"], {"mode": "rotate", "preset": "EXIF", "files": ["a.jpg"]}),
            (["rotate", "--preview", "--angle", "90", "--", "a.jpg"], {"mode": "rotate", "preset": "90", "files": ["a.jpg"]}),
            (["rotate", "--preview", "--angle", "270", "--", "a.jpg"], {"mode": "rotate", "preset": "270", "files": ["a.jpg"]}),
            (["rotate", "--preview", "--angle", "180", "--", "a.jpg"], {"mode": "rotate", "preset": "180", "files": ["a.jpg"]}),
            (["rotate", "--custom", "--", "a.jpg"], {"mode": "rotate", "preset": "custom", "files": ["a.jpg"]}),
            (["flipflop", "flop", "--", "a.jpg"], {"mode": "flipflop", "operation": "flop", "files": ["a.jpg"]}),
            (["flipflop", "flip", "--", "a.jpg"], {"mode": "flipflop", "operation": "flip", "files": ["a.jpg"]}),
            (["rotatewithexif", "--", "a.jpg"], {"mode": "rotate", "preset": "EXIF", "files": ["a.jpg"]}),
        ]
        for argv, expected in cases:
            with self.subTest(argv=argv):
                self.assertEqual(kt.parse_transform_args(argv), expected)


if __name__ == "__main__":
    unittest.main()
