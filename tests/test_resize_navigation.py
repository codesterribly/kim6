"""Resize Review cancellation must restore Settings, not exit."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

import kim_resize


class TestResizeNavigation(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_repeated_review_cancel_and_back_restore_settings(self):
        with TemporaryDirectory() as workspace:
            root = Path(workspace)
            source = root / "source.jpg"
            source.write_bytes(b"fixture")

            destination = root / "destination"
            destination.mkdir()

            changed = root / "changed-destination"
            changed.mkdir()

            settings = [
                ("50%", "Lanczos"),
                ("20%", "Cubic"),
                ("1024x1024>", "Point"),
                None,
            ]

            outcomes = [
                {
                    "status": "cancelled",
                    "destination": str(changed),
                },
                {
                    "status": "back",
                    "destination": str(changed),
                },
                {
                    "status": "cancelled",
                    "destination": str(changed),
                },
            ]

            with (
                patch.object(
                    kim_resize, "require_action_dependencies",
                    return_value=None,
                ),
                patch.object(
                    kim_resize, "load_resize_affix",
                    return_value=("resized", "suffix"),
                ),
                patch.object(
                    kim_resize, "filter_image_selection",
                    return_value=([str(source)], 0),
                ),
                patch.object(
                    kim_resize,
                    "initial_derivative_destination",
                    return_value=str(destination),
                ),
                patch.object(
                    kim_resize, "_inspect_apng_records",
                    return_value=[
                        (str(source), "", "Ready", ""),
                    ],
                ),
                patch.object(
                    kim_resize, "build_resize_records",
                    return_value=([], {}),
                ),
                patch.object(
                    kim_resize, "_open_resize_settings",
                    side_effect=settings,
                ) as configure,
                patch(
                    "kim_action_dialog.resize_output_review",
                    side_effect=outcomes,
                ) as review,
                patch.object(
                    kim_resize, "run_reviewed_image_batch",
                ) as execute,
                patch.object(
                    kim_resize, "show_action_error",
                    side_effect=AssertionError(
                        "Unexpected controller error"
                    ),
                ),
            ):
                result = kim_resize.run_resize_controller([
                    "--custom",
                    "--output-dir", str(destination),
                    "--", str(source),
                ])

            self.assertEqual(result, 130)
            self.assertEqual(configure.call_count, 4)
            self.assertEqual(review.call_count, 3)

            for call, previous in zip(
                configure.call_args_list[1:],
                settings[:3],
            ):
                self.assertEqual(
                    call.args[0], [str(source)]
                )
                self.assertEqual(
                    call.kwargs["resume_geometry"],
                    previous[0],
                )
                self.assertEqual(
                    call.kwargs["resume_filter"],
                    previous[1],
                )

            for call, expected in zip(
                review.call_args_list,
                settings[:3],
            ):
                self.assertEqual(call.args[4], expected[0])
                self.assertEqual(call.args[5], expected[1])

            self.assertEqual(
                review.call_args_list[0].args[3],
                str(destination),
            )

            for call in review.call_args_list[1:]:
                self.assertEqual(call.args[3], str(changed))

            execute.assert_not_called()

            self.assertEqual(source.read_bytes(), b"fixture")
            self.assertEqual(list(destination.iterdir()), [])
            self.assertEqual(list(changed.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
