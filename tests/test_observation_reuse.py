"""Focused synthetic tests for identity-bound observation reuse (COLLECTION-06)."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


SRC_BIN = Path(__file__).resolve().parents[1] / "src" / "bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))

import kim_health_cache  # noqa: E402
from kim_metadata_reader import _source_identity  # noqa: E402
from kim_metadata_sources import SOURCE_PRIORITY_DEFAULT  # noqa: E402
import kim_statistics  # noqa: E402
from kim_statistics import Observation, partition_reusable_observations  # noqa: E402


def _make_obs(path: Path, *, sidecars=(), priority=SOURCE_PRIORITY_DEFAULT, error=None) -> Observation:
    identities = [(str(path), _source_identity(os.stat(path, follow_symlinks=False)))]
    for sidecar in sidecars:
        sc = Path(sidecar)
        identities.append((str(sc), _source_identity(os.stat(sc, follow_symlinks=False))))
    return Observation(
        str(path),
        tuple(sorted(identities)),
        {"format": "JPEG", "recognized_image_format": True, "bytes": path.stat().st_size},
        {},
        (),
        error,
        tuple(priority) if priority is not None else None,
        tuple(str(sc) for sc in sidecars),
    )


class ObservationReuseTests(unittest.TestCase):
    def test_valid_observation_is_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "photo.jpg"
            img.write_bytes(b"img-1")
            obs = _make_obs(img)

            reusable, stale = partition_reusable_observations(
                [str(img)], [obs], priority=SOURCE_PRIORITY_DEFAULT,
            )
            self.assertEqual(reusable, [obs])
            self.assertEqual(stale, [])

    def test_source_modification_invalidates_observation(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "photo.jpg"
            img.write_bytes(b"img-1")
            obs = _make_obs(img)

            img.write_bytes(b"img-2-modified")
            self.assertFalse(obs.is_current(priority=SOURCE_PRIORITY_DEFAULT))
            reusable, stale = partition_reusable_observations(
                [str(img)], [obs], priority=SOURCE_PRIORITY_DEFAULT,
            )
            self.assertEqual(reusable, [])
            self.assertEqual(stale, [str(img)])

    def test_added_sidecar_invalidates_observation(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "photo.jpg"
            img.write_bytes(b"img-1")
            obs = _make_obs(img)

            sidecar = Path(tmp) / "photo.xmp"
            sidecar.write_text("<x:xmpmeta/>", encoding="utf-8")

            self.assertFalse(obs.is_current(priority=SOURCE_PRIORITY_DEFAULT))
            reusable, stale = partition_reusable_observations(
                [str(img)], [obs], priority=SOURCE_PRIORITY_DEFAULT,
            )
            self.assertEqual(reusable, [])
            self.assertEqual(stale, [str(img)])

    def test_modified_and_removed_sidecar_invalidate_observation(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "photo.jpg"
            img.write_bytes(b"img-1")
            sidecar = Path(tmp) / "photo.xmp"
            sidecar.write_text("<x:xmpmeta>v1</x:xmpmeta>", encoding="utf-8")
            obs = _make_obs(img, sidecars=[sidecar])

            self.assertTrue(obs.is_current(priority=SOURCE_PRIORITY_DEFAULT))

            sidecar.write_text("<x:xmpmeta>v2-changed</x:xmpmeta>", encoding="utf-8")
            self.assertFalse(obs.is_current(priority=SOURCE_PRIORITY_DEFAULT))

            sidecar.unlink()
            self.assertFalse(obs.is_current(priority=SOURCE_PRIORITY_DEFAULT))

    def test_priority_mismatch_and_missing_priority_invalidate_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "photo.jpg"
            img.write_bytes(b"img-1")
            alt_priority = tuple(reversed(SOURCE_PRIORITY_DEFAULT))
            obs_alt = _make_obs(img, priority=alt_priority)
            obs_none = _make_obs(img, priority=None)

            reusable, stale = partition_reusable_observations(
                [str(img)], [obs_alt], priority=SOURCE_PRIORITY_DEFAULT,
            )
            self.assertEqual(reusable, [])
            self.assertEqual(stale, [str(img)])

            reusable2, stale2 = partition_reusable_observations(
                [str(img)], [obs_none], priority=SOURCE_PRIORITY_DEFAULT,
            )
            self.assertEqual(reusable2, [])
            self.assertEqual(stale2, [str(img)])

    def test_errored_observation_is_not_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "photo.jpg"
            img.write_bytes(b"img-1")
            obs = _make_obs(img, error="Transient read failure")

            reusable, stale = partition_reusable_observations(
                [str(img)], [obs], priority=SOURCE_PRIORITY_DEFAULT,
            )
            self.assertEqual(reusable, [])
            self.assertEqual(stale, [str(img)])

    def test_directory_sidecar_index_is_computed_once_per_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            dir_a = Path(tmp) / "a"
            dir_b = Path(tmp) / "b"
            dir_a.mkdir()
            dir_b.mkdir()
            paths = []
            observations = []
            for d in (dir_a, dir_b):
                for i in range(25):
                    p = d / f"img_{i:03d}.jpg"
                    p.write_bytes(b"x")
                    paths.append(str(p))
                    observations.append(_make_obs(p))

            real_index = kim_statistics._xmp_sidecar_index
            with patch.object(
                kim_statistics, "_xmp_sidecar_index", wraps=real_index
            ) as spy:
                reusable, stale = partition_reusable_observations(
                    paths, observations, priority=SOURCE_PRIORITY_DEFAULT,
                )

            self.assertEqual(len(reusable), 50)
            self.assertEqual(stale, [])
            self.assertEqual(spy.call_count, 2)

    def test_health_cache_rejects_metadata_only_observations(self):
        metadata_only = {
            "format": "JPEG",
            "stamp": "1:2:3:4",
            "integrity": "unchecked",
            "structural_observed": False,
            "decode_status": "unchecked",
            "make": "Canon",
        }
        self.assertIsNone(kim_health_cache.qualified_observation(metadata_only))

    def test_inspect_journey_only_reinspects_stale_subset(self):
        import kim_journey_dialog

        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp) / "a.jpg"
            b = Path(tmp) / "b.jpg"
            c = Path(tmp) / "c.jpg"
            for p in (a, b, c):
                p.write_bytes(b"data")

            obs_a = _make_obs(a)
            obs_b = _make_obs(b)
            obs_c = _make_obs(c)

            # Modify only b.jpg; a and c stay valid.
            b.write_bytes(b"data-changed")
            refreshed_b = _make_obs(b)

            inspected_targets = []

            def fake_inspect(targets, priority, progress=None, snapshot=None):
                inspected_targets.extend(targets)
                return [refreshed_b], []

            with (
                patch.object(
                    kim_journey_dialog,
                    "inspect_collection_observations",
                    side_effect=fake_inspect,
                ),
                patch.object(
                    kim_journey_dialog,
                    "JourneyCollection",
                    side_effect=lambda obs, excl=(): {"observations": obs, "excluded": excl},
                ),
            ):
                result = kim_journey_dialog.inspect_journey(
                    [str(a), str(b), str(c)],
                    SOURCE_PRIORITY_DEFAULT,
                    observations=(obs_a, obs_b, obs_c),
                )

            self.assertEqual(inspected_targets, [str(b)])
            self.assertEqual(len(result["observations"]), 3)
            self.assertEqual(
                {o.path for o in result["observations"]},
                {str(a), str(b), str(c)},
            )


if __name__ == "__main__":
    unittest.main()
