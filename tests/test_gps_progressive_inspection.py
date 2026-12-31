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

    def test_report_admits_10000_images_while_editing_keeps_max_files(self):
        self.assertEqual(loc.MAX_FILES, 1000)
        self.assertGreaterEqual(loc.MAX_REPORT_FILES, 10000)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            files = [str(root / f"img_{i:05d}.jpg") for i in range(10000)]

            # Executable editing remains strictly capped at MAX_FILES = 1000.
            with self.assertRaises(ValueError):
                loc.build_plan("apply", "create", files[: loc.MAX_FILES + 1], {"method": "manual", "latitude": "1", "longitude": "2"})

            # Read-only GPS report admits 10,000 images with throttled progress
            # and prioritized selected-image delivery.
            selected = files[5432]
            progress_events = []
            first_entries = []

            def fake_inspect(path, *, complete=True):
                return _fake_record(path, lat=43.65, lon=-79.38)

            def on_entry(entry):
                if len(first_entries) < 3:
                    first_entries.append(entry["source"])

            with (
                patch.object(loc, "inspect_location_metadata", side_effect=fake_inspect),
                patch("kim_preview.base_entry", side_effect=lambda p: {"source": p, "identity": (1, hash(p), 100, 0, 0), "status": "pending", "warnings": [], "rows": [], "args": []}),
            ):
                plan = loc.build_plan(
                    "report", "create", files, {},
                    progress=lambda idx, total, path: progress_events.append((idx, total, path)),
                    on_entry=on_entry,
                    priority_paths=(selected,),
                )

            self.assertEqual(len(plan["entries"]), 10000)
            self.assertEqual(first_entries[0], selected)
            # Progress emissions are throttled far below 20,000.
            self.assertLess(len(progress_events), 500)
            self.assertEqual(progress_events[-1][0], 9999)

    def test_on_location_entry_ready_updates_in_o1_index(self):
        from unittest.mock import MagicMock
        from kim_location_dialog import LocationDialog

        fake = type("FakeDialog", (), {})()
        fake.closing = False
        fake.kind = "report"
        fake.display_entries = []
        fake._display_entry_indices = {}
        fake.image_list = MagicMock(current_path=MagicMock(return_value=""))
        fake.update_visual = MagicMock()
        fake.refresh_inspector = MagicMock()

        for i in range(1000):
            src = f"/tmp/fake_{i:04d}.jpg"
            LocationDialog.on_location_entry_ready(fake, {"source": src, "status": "skip"})
        self.assertEqual(len(fake.display_entries), 1000)
        LocationDialog.on_location_entry_ready(fake, {"source": "/tmp/fake_0500.jpg", "status": "error"})
        self.assertEqual(len(fake.display_entries), 1000)
        self.assertEqual(
            LocationDialog._lookup_display_entry(fake, "/tmp/fake_0500.jpg")["status"],
            "error",
        )

    def test_cumulative_cache_growth_across_batches_enforces_limit(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            f1 = str(root / "batch1.jpg")
            f2 = str(root / "batch2.jpg")
            id1 = (1, 101, 100, 0, 0)
            id2 = (1, 102, 100, 0, 0)
            cache = {}

            # Each individual batch is ~40 MiB (< 64 MiB), but together they
            # exceed MAX_BATCH_METADATA (64 MiB).
            payload = "x" * (40 * 1024 * 1024)

            def fake_inspect(path, *, complete=True):
                ident = id1 if path == f1 else id2
                return {"identity": ident, "raw": {"Blob": payload}}

            with (
                patch.object(loc, "inspect_location_metadata", side_effect=fake_inspect),
                patch.object(loc, "identity", side_effect=lambda p: id1 if p == f1 else id2),
                patch(
                    "kim_preview.base_entry",
                    side_effect=lambda p: {
                        "source": p,
                        "identity": id1 if p == f1 else id2,
                        "status": "pending",
                        "warnings": [],
                        "rows": [],
                        "args": [],
                    },
                ),
            ):
                # Batch 1 fits under 64 MiB.
                loc.build_plan("report", "create", [f1], {}, cache=cache)
                self.assertIn(f1, cache)
                # Batch 2 pushes cumulative retained cache past 64 MiB -> rejected.
                with self.assertRaisesRegex(ValueError, "64 MiB"):
                    loc.build_plan("report", "create", [f1, f2], {}, cache=cache)
                self.assertEqual(cache, {})


if __name__ == "__main__":
    unittest.main()
