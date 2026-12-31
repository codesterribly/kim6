"""Regression tests for unchanged-destination revalidation (REVIEW-01)."""

import inspect
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_BIN = Path(__file__).resolve().parents[1] / "src" / "bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))


class ReviewDestinationRevalidationTests(unittest.TestCase):
    def test_pdf_extract_clears_signature_and_replans_on_unchanged_submit(self):
        from kim_pdf_extract import ExtractDialog

        fake = types.SimpleNamespace(
            stack=MagicMock(currentIndex=MagicMock(return_value=1)),
            signature=("orig", "/tmp/out"),
            plan=[("entry",)],
            primary=MagicMock(),
            settings_destination_controls=MagicMock(),
            populate_review=MagicMock(),
        )

        ExtractDialog.invalidate_review_destination(fake)
        self.assertIsNone(fake.signature)
        fake.primary.setEnabled.assert_called_with(False)

        fake.signature = ("orig", "/tmp/out")
        self.assertIsNone(ExtractDialog.restore_review_destination(fake))
        self.assertEqual(fake.populate_review.call_count, 1)
        self.assertNotIn(
            (True,),
            [call.args for call in fake.primary.setEnabled.call_args_list],
        )

        self.assertIsNone(
            ExtractDialog.submit_review_destination(fake, "/tmp/out")
        )
        self.assertEqual(fake.populate_review.call_count, 2)
        fake.settings_destination_controls.set_current.assert_called_with(
            "/tmp/out"
        )

    def test_convert_restore_destination_delegates_to_replan(self):
        import kim_preview_ui

        source = inspect.getsource(kim_preview_ui)
        block = source.split("def restore_convert_destination", 1)[1].split(
            "def apply_convert_destination", 1
        )[0]
        self.assertIn("self.apply_convert_destination(", block)
        self.assertNotIn("self.refresh_approval()", block)


if __name__ == "__main__":
    unittest.main()
