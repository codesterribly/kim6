"""Focused tests for shared preservation classifications."""

import sys
from pathlib import Path
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1] / "src" / "bin"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kim_review_classification import (
    classify_row,
    classification_counts,
)


def row(*, warnings=None, problems=None, cancelled=False):
    return SimpleNamespace(
        warnings=list(warnings or []),
        problems=list(problems or []),
        properties={"_cancelled": cancelled},
    )


class PreservationClassificationTests(unittest.TestCase):
    def test_full(self):
        self.assertEqual(classify_row(row()), "Ready")

    def test_partial(self):
        self.assertEqual(
            classify_row(row(warnings=["Gain map re-encoded"])),
            "Partial",
        )

    def test_multiple_warnings_remain_one_partial(self):
        self.assertEqual(
            classify_row(row(warnings=["C2PA removed", "Gain map re-encoded"])),
            "Partial",
        )

    def test_blocked_overrides_warnings(self):
        self.assertEqual(
            classify_row(row(
                warnings=["Metadata change"],
                problems=["Invalid MPF references"],
            )),
            "Blocked",
        )

    def test_cancelled_excluded(self):
        self.assertIsNone(classify_row(row(cancelled=True)))

    def test_batch(self):
        counts = classification_counts([
            row(),
            row(warnings=["C2PA removed"]),
            row(warnings=["C2PA removed", "Gain map re-encoded"]),
            row(problems=["Invalid MPF"]),
            row(cancelled=True),
        ])

        self.assertEqual(
            (counts["Ready"], counts["Partial"], counts["Blocked"]),
            (1, 2, 1),
        )


if __name__ == "__main__":
    unittest.main()
