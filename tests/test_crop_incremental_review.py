"""Incremental Crop inspection and reviewed visual geometry."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import os
import unittest
from unittest.mock import patch

from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QTableWidget, QTableWidgetItem

import kim_crop_standalone as crop
from kim_recipe_core import PreviewRow
from kim_process import source_token
from kim_review_ui import style_skipped_values


class CropIncrementalReviewTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_reviewed_geometry_controls_preview(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "source.png"

            image = QImage(
                400, 300, QImage.Format_RGB32
            )
            image.fill(QColor("blue"))

            self.assertTrue(image.save(str(path)))

            approved = SimpleNamespace(
                identity=source_token(path.lstat()),
                state_json=json.dumps({
                    "properties": {
                        "original_display_width": 400,
                        "original_display_height": 300,
                        "display_width": 200,
                        "display_height": 150,
                    },
                    "pixel_args": [
                        "-auto-orient",
                        "-crop", "200x150+100+75",
                        "+repage",
                    ],
                }),
            )

            original, planned, before, after = (
                crop.crop_review_images(
                    str(path), approved, 1024
                )
            )

            self.assertEqual(
                original.size(), QSize(400, 300)
            )

            self.assertEqual(
                planned.size(), QSize(200, 150)
            )

            self.assertEqual(before, (400, 300))
            self.assertEqual(after, (200, 150))

            self.assertEqual(
                planned.pixelColor(50, 50),
                QColor("blue"),
            )

            self.assertNotEqual(
                original.pixelColor(20, 20),
                QColor("blue"),
            )

    def test_changed_source_rejects_preview(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "source.png"
            path.write_bytes(b"fixture")

            approved = SimpleNamespace(
                identity=source_token(path.lstat()),
                state_json="{}",
            )

            path.write_bytes(b"changed fixture")

            with self.assertRaisesRegex(
                ValueError, "changed"
            ):
                crop.crop_review_images(
                    str(path), approved, 1024
                )

    def test_shared_blocked_style_uses_italics_and_shading(self):
        table = QTableWidget(1, 5)

        for column in range(5):
            table.setItem(
                0, column,
                QTableWidgetItem("Blocked"),
            )

        style_skipped_values(
            table, 0,
            first_column=0,
            shade=True,
        )

        for column in range(5):
            item = table.item(0, column)

            self.assertTrue(item.font().italic())
            self.assertTrue(
                item.background().color().isValid()
            )

        table.close()

    def test_preflight_reuses_corresponding_rows(self):
        files = [
            "/fixture/first.jpg",
            "/fixture/second.jpg",
            "/fixture/third.jpg",
        ]

        previous = [
            PreviewRow(path)
            for path in files
        ]

        seen = []

        def inspect(recipe, source, *, index, previous):
            seen.append((source, index, previous))
            return PreviewRow(source), True

        worker = crop.CropPreflight(
            {"id": "fixture"},
            files,
            previous=previous,
        )

        with patch.object(
            crop, "inspect_review_source",
            side_effect=inspect,
        ):
            worker.run()

        self.assertFalse(worker.error)
        self.assertEqual(worker.reused, 3)

        self.assertEqual(
            sorted(seen, key=lambda item: item[1]),
            [
                (path, index + 1, previous[index])
                for index, path in enumerate(files)
            ],
        )

        self.assertEqual(
            [row.source for row in worker.rows],
            files,
        )


if __name__ == "__main__":
    unittest.main()
