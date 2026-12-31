"""Focused regression tests for progressive GPS report inspection."""

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import kim_location as loc


def _fake_record(path, *, lat=None, lon=None, error=None):
    if error:
        return {"identity": (1, hash(path), 100, 0, 0), "error": error}
    raw = {}
    if lat is not None and lon is not None:
        raw = {
            "GPS:GPSLatitude": lat,
            "GPS:GPSLongitude": lon,
            "GPS:GPSLatitudeRef": "N" if lat >= 0 else "S",
            "GPS:GPSLongitudeRef": "E" if lon >= 0 else "W",
        }
    return {"identity": (1, hash(path), 100, 0, 0), "raw": raw}


class ProgressiveGPSInspectionTests(unittest.TestCase):
    def test_selected_image_prioritized_and_delivered_progressively_616(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            files = [str(root / f"img_{i:04d}.jpg") for i in range(616)]
            selected = files[42]
            seen_order = []
            progress_events = []
            entries = []
            first_entry_at = None
            start = time.monotonic()

            def fake_inspect(path, *, complete=True):
                seen_order.append(path)
                if path == files[1]:
                    return _fake_record(path, error="unreadable metadata")
                if path == files[2]:
                    return _fake_record(path)  # missing GPS
                return _fake_record(path, lat=43.65, lon=-79.38)

            def on_entry(entry):
                nonlocal first_entry_at
                if first_entry_at is None:
                    first_entry_at = time.monotonic() - start
                entries.append(entry)

            def on_progress(idx, total, path):
                progress_events.append((idx, total, path))

            with (
                patch.object(loc, "inspect_location_metadata", side_effect=fake_inspect),
                patch("kim_preview.base_entry", side_effect=lambda p: {"source": p, "identity": (1, hash(p), 100, 0, 0), "status": "pending", "warnings": [], "rows": [], "args": []}),
            ):
                plan = loc.build_plan(
                    "report", "create", files, {},
                    progress=on_progress,
                    on_entry=on_entry,
                    priority_paths=(selected,),
                )

            total_elapsed = time.monotonic() - start
            self.assertEqual(len(plan["entries"]), 616)
            # Selected image was inspected FIRST and NOT inspected twice.
            self.assertEqual(seen_order[0], selected)
            self.assertEqual(len(seen_order), 616)
            self.assertEqual(len(set(seen_order)), 616)
            # Progressive entries emitted for every image before final completion.
            self.assertEqual(len(entries), 616)
            self.assertEqual(entries[0]["source"], selected)
            self.assertIsNotNone(entries[0]["location_before"]["position"])
            # Distinct states preserved: failed inspection vs missing GPS.
            by_source = {e["source"]: e for e in entries}
            self.assertEqual(by_source[files[1]]["status"], "error")
            self.assertIn("unreadable", by_source[files[1]]["error"])
            self.assertIsNone(by_source[files[2]]["location_before"]["position"])
            # Live progress events incremented beyond 0.
            self.assertGreater(max(i for i, _, _ in progress_events), 600)
            self.assertLessEqual(first_entry_at, total_elapsed)

    def test_cancellation_stops_progressive_inspection(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            files = [str(root / f"cancel_{i:03d}.jpg") for i in range(20)]
            delivered = []

            def fake_inspect(path, *, complete=True):
                return _fake_record(path, lat=40.0, lon=-74.0)

            with patch.object(loc, "inspect_location_metadata", side_effect=fake_inspect):
                with self.assertRaises(Exception):
                    loc.build_plan(
                        "report", "create", files, {},
                        cancelled=lambda: len(delivered) >= 3,
                        on_entry=delivered.append,
                    )
            self.assertLess(len(delivered), 20)


if __name__ == "__main__":
    unittest.main()
