"""Focused regression and scalability tests for shared destination allocation (I03)."""

import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "bin"))

from kim_destination import (
    CollisionBlockedError,
    CollisionSkippedError,
    DestinationReservations,
    reserve_numbered_destination,
    allocate,
    allocate_derivative,
    physical_target_key,
    publish_reviewed_derivative,
    verify_entry,
)
from kim_preview import replan_review_destinations
from kim_process import ProcessCancelled, identity, inspection_context
from kim_recipe_core import (
    ApprovedOutput,
    PreviewRow,
    ReviewOutputAllocator,
    recipe_directory_binding,
)


class DestinationAllocationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="kimng-i03-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source.jpg"
        self.source.write_bytes(b"source-image-bytes")
        self.dest = self.root / "out"
        self.dest.mkdir()

    def test_colliding_allocations_scale_and_preserve_exact_names(self):
        for count in (100, 1000, 2000, 5000, 10000):
            with self.subTest(count=count):
                sub = self.root / f"col_{count}"
                sub.mkdir()
                reserved = DestinationReservations()
                names = []
                for _ in range(count):
                    target, snapshot = allocate_derivative(
                        str(self.source), "photo.jpg", str(sub), reserved
                    )
                    names.append(Path(target).name)
                    self.assertIsNone(snapshot["entry"])
                expected = ["photo.jpg"] + [
                    f"photo_{i}.jpg" for i in range(1, count)
                ]
                self.assertEqual(names, expected)
                self.assertEqual(len(reserved), count)

    def test_unique_10000_allocations_exact_and_no_extra_run_state(self):
        reserved = DestinationReservations()
        names = []
        for i in range(10000):
            seed = f"item_{i:05d}.jpg"
            target, snapshot = allocate_derivative(
                str(self.source), seed, str(self.dest), reserved
            )
            names.append(Path(target).name)
            self.assertIsNone(snapshot["entry"])
        self.assertEqual(names, [f"item_{i:05d}.jpg" for i in range(10000)])
        self.assertEqual(len(reserved), 10000)
        self.assertEqual(reserved._reserved_runs, {})

    def test_existing_numbered_files_and_gaps(self):
        for existing in ("photo.jpg", "photo_1.jpg", "photo_3.jpg", "photo_4.jpg"):
            (self.dest / existing).write_bytes(b"occupied")

        reserved = DestinationReservations()
        allocated = [
            Path(
                allocate_derivative(
                    str(self.source), "photo.jpg", str(self.dest), reserved
                )[0]
            ).name
            for _ in range(5)
        ]
        self.assertEqual(
            allocated,
            ["photo_2.jpg", "photo_5.jpg", "photo_6.jpg", "photo_7.jpg", "photo_8.jpg"],
        )

    def test_interleaved_naming_families(self):
        reserved = DestinationReservations()
        seeds = [
            "photo_1.jpg",
            "photo.jpg",
            "photo.jpg",
            "photo_2.jpg",
            "photo.jpg",
            "photo_1.jpg",
            "photo.png",
            "photo.jpg",
            "photo_1_1.jpg",
            "photo_1.jpg",
        ]
        allocated = [
            Path(
                allocate_derivative(
                    str(self.source), seed, str(self.dest), reserved
                )[0]
            ).name
            for seed in seeds
        ]
        self.assertEqual(
            allocated,
            [
                "photo_1.jpg",
                "photo.jpg",
                "photo_2.jpg",
                "photo_2_1.jpg",
                "photo_3.jpg",
                "photo_1_1.jpg",
                "photo.png",
                "photo_4.jpg",
                "photo_1_1_1.jpg",
                "photo_1_2.jpg",
            ],
        )

    def test_distinct_unnumbered_names_can_share_numbered_candidates(self):
        for preserve_alias in (False, True):
            reserved = DestinationReservations()
            names = [
                Path(allocate(
                    str(self.source), str(self.dest / seed), "create", reserved,
                    preserve_alias=preserve_alias,
                )).name
                for seed in ("item.", "item.", "item", "item")
            ]
            self.assertEqual(names, ["item.", "item_1", "item", "item_2"])

    def test_alias_change_during_allocation_rejects_and_releases_reservation(self):
        alias = self.root / "moving_alias"
        alias.symlink_to(self.dest)
        reserved = DestinationReservations()

        def redirect():
            alias.unlink()
            alias.symlink_to(self.root)
            return False

        with inspection_context(cancelled=redirect):
            with self.assertRaisesRegex(ValueError, "directory changed"):
                allocate_derivative(str(self.source), "photo.jpg", str(alias), reserved)

        target, _ = allocate_derivative(
            str(self.source), "photo.jpg", str(self.dest), reserved
        )
        self.assertEqual(target, str(self.dest / "photo.jpg"))

    def test_equivalent_directory_aliases_share_physical_reservations(self):
        alias_a = self.root / "alias_a"
        alias_b = self.root / "alias_b"
        alias_a.symlink_to(self.dest, target_is_directory=True)
        alias_b.symlink_to(self.dest, target_is_directory=True)

        reserved = DestinationReservations()
        results = []
        for i in range(6):
            chosen = alias_a if i % 2 == 0 else alias_b
            target, _ = allocate_derivative(
                str(self.source), "photo.jpg", str(chosen), reserved
            )
            results.append(target)

        self.assertEqual(
            results,
            [
                str(alias_a / "photo.jpg"),
                str(alias_b / "photo_1.jpg"),
                str(alias_a / "photo_2.jpg"),
                str(alias_b / "photo_3.jpg"),
                str(alias_a / "photo_4.jpg"),
                str(alias_b / "photo_5.jpg"),
            ],
        )

    def test_directory_alias_retargeting_not_cached_across_calls(self):
        dir_one = self.root / "dir_one"
        dir_two = self.root / "dir_two"
        dir_one.mkdir()
        dir_two.mkdir()
        alias = self.root / "moving_alias"
        alias.symlink_to(dir_one, target_is_directory=True)

        reserved = DestinationReservations()
        first, snap1 = allocate_derivative(
            str(self.source), "photo.jpg", str(alias), reserved
        )
        second, _ = allocate_derivative(
            str(self.source), "photo.jpg", str(alias), reserved
        )
        self.assertEqual(first, str(alias / "photo.jpg"))
        self.assertEqual(second, str(alias / "photo_1.jpg"))

        # Retarget alias to dir_two: must start fresh in dir_two's physical identity.
        alias.unlink()
        alias.symlink_to(dir_two, target_is_directory=True)
        third, snap3 = allocate_derivative(
            str(self.source), "photo.jpg", str(alias), reserved
        )
        self.assertEqual(third, str(alias / "photo.jpg"))
        self.assertNotEqual(snap1["parent"], snap3["parent"])

        # Retarget back to dir_one: must resume dir_one's reserved sequence.
        alias.unlink()
        alias.symlink_to(dir_one, target_is_directory=True)
        fourth, snap4 = allocate_derivative(
            str(self.source), "photo.jpg", str(alias), reserved
        )
        self.assertEqual(fourth, str(alias / "photo_2.jpg"))
        self.assertEqual(snap1["parent"], snap4["parent"])

    def test_dangling_symlinks_treated_as_occupied(self):
        (self.dest / "photo.jpg").symlink_to(self.root / "missing_target_0")
        (self.dest / "photo_2.jpg").symlink_to(self.root / "missing_target_2")

        reserved = DestinationReservations()
        allocated = [
            Path(
                allocate_derivative(
                    str(self.source), "photo.jpg", str(self.dest), reserved
                )[0]
            ).name
            for _ in range(4)
        ]
        self.assertEqual(
            allocated,
            ["photo_1.jpg", "photo_3.jpg", "photo_4.jpg", "photo_5.jpg"],
        )

    def test_filesystem_occupancy_change_reclaims_freed_candidate(self):
        blocker = self.dest / "photo_1.jpg"
        blocker.write_bytes(b"temporary-file")

        reserved = DestinationReservations()
        t0, _ = allocate_derivative(
            str(self.source), "photo.jpg", str(self.dest), reserved
        )
        t1, _ = allocate_derivative(
            str(self.source), "photo.jpg", str(self.dest), reserved
        )
        self.assertEqual(Path(t0).name, "photo.jpg")
        self.assertEqual(Path(t1).name, "photo_2.jpg")

        # Removing the filesystem-only blocker makes photo_1.jpg eligible again.
        blocker.unlink()
        t2, _ = allocate_derivative(
            str(self.source), "photo.jpg", str(self.dest), reserved
        )
        t3, _ = allocate_derivative(
            str(self.source), "photo.jpg", str(self.dest), reserved
        )
        self.assertEqual(Path(t2).name, "photo_1.jpg")
        self.assertEqual(Path(t3).name, "photo_3.jpg")

    def test_recipe_allocator_reclaims_freed_disk_candidate(self):
        blocker = self.dest / "recipe_1.jpg"
        blocker.write_bytes(b"temporary-file")
        binding = recipe_directory_binding(self.dest)
        src_id = tuple(identity(self.source))

        def make_row():
            out = str(self.dest / "recipe.jpg")
            approved = ApprovedOutput(
                str(self.source), src_id, out, binding, "{}", "{}"
            )
            return PreviewRow(str(self.source), output=out, approved=approved)

        allocator = ReviewOutputAllocator()
        r0 = allocator.allocate(make_row())
        r1 = allocator.allocate(make_row())
        self.assertEqual(Path(r0.output).name, "recipe.jpg")
        self.assertEqual(Path(r1.output).name, "recipe_2.jpg")

        blocker.unlink()
        r2 = allocator.allocate(make_row())
        r3 = allocator.allocate(make_row())
        self.assertEqual(Path(r2.output).name, "recipe_1.jpg")
        self.assertEqual(Path(r3.output).name, "recipe_3.jpg")

    def test_separate_plan_lifetimes_and_mutation_invalidation(self):
        plan_a = DestinationReservations()
        plan_b = DestinationReservations()

        a_names = [
            Path(
                allocate_derivative(
                    str(self.source), "photo.jpg", str(self.dest), plan_a
                )[0]
            ).name
            for _ in range(3)
        ]
        b_names = [
            Path(
                allocate_derivative(
                    str(self.source), "photo.jpg", str(self.dest), plan_b
                )[0]
            ).name
            for _ in range(3)
        ]
        self.assertEqual(a_names, ["photo.jpg", "photo_1.jpg", "photo_2.jpg"])
        self.assertEqual(b_names, ["photo.jpg", "photo_1.jpg", "photo_2.jpg"])

        # Removing an entry from plan_a invalidates skip runs cleanly.
        plan_a.discard(physical_target_key(str(self.dest / "photo_1.jpg")))
        reclaimed, _ = allocate_derivative(
            str(self.source), "photo.jpg", str(self.dest), plan_a
        )
        self.assertEqual(Path(reclaimed).name, "photo_1.jpg")

    def test_skip_and_block_collision_policies(self):
        (self.dest / "existing.jpg").write_bytes(b"disk")

        for policy, expected_exc in (
            ("skip", CollisionSkippedError),
            ("block", CollisionBlockedError),
        ):
            with self.subTest(policy=policy):
                reserved = DestinationReservations()
                with self.assertRaises(expected_exc):
                    allocate_derivative(
                        str(self.source),
                        "existing.jpg",
                        str(self.dest),
                        reserved,
                        collision_policy=policy,
                    )
                first, _ = allocate_derivative(
                    str(self.source),
                    "fresh.jpg",
                    str(self.dest),
                    reserved,
                    collision_policy=policy,
                )
                self.assertEqual(Path(first).name, "fresh.jpg")
                with self.assertRaises(expected_exc):
                    allocate_derivative(
                        str(self.source),
                        "fresh.jpg",
                        str(self.dest),
                        reserved,
                        collision_policy=policy,
                    )

    def test_cancellation_checkpoints_and_maximum_limit(self):
        reserved = DestinationReservations()
        for expected_n in range(3):
            target, number = reserve_numbered_destination(
                lambda n: str(self.dest / (f"p.jpg" if n == 0 else f"p_{n}.jpg")),
                physical_target_key,
                reserved,
                maximum=2,
                family=("max-test",),
            )
            self.assertEqual(number, expected_n)

        with self.assertRaises(ValueError):
            reserve_numbered_destination(
                lambda n: str(self.dest / (f"p.jpg" if n == 0 else f"p_{n}.jpg")),
                physical_target_key,
                reserved,
                maximum=2,
                family=("max-test",),
            )

        # Cancellation must still fire even when runs would skip past maximum.
        with inspection_context(cancelled=lambda: True):
            with self.assertRaises(ProcessCancelled):
                reserve_numbered_destination(
                    lambda n: str(self.dest / (f"p.jpg" if n == 0 else f"p_{n}.jpg")),
                    physical_target_key,
                    reserved,
                    maximum=2,
                    family=("max-test",),
                )

    def test_numbered_original_rename_stops_at_own_existing_name(self):
        seed = str(self.dest / "date.jpg")
        reserved = DestinationReservations()
        other = self.dest / "other.jpg"
        own = self.dest / "date_1.jpg"
        other.touch()
        own.touch()
        self.assertEqual(allocate(str(other), seed, "overwrite", reserved, "_", rename=True), seed)
        self.assertEqual(allocate(str(own), seed, "overwrite", reserved, "_", rename=True), str(own))
        with self.assertRaisesRegex(ValueError, "same destination"):
            allocate(str(own), seed, "overwrite", reserved, "_", rename=True)

    def test_sequential_numbering_contract_preserved(self):
        (self.dest / "seq_002.jpg").write_bytes(b"occupied")
        reserved = DestinationReservations()
        seq = [1, "seq_", 3]
        outputs = []
        for _ in range(4):
            cand = str(self.dest / f"{seq[1]}{str(seq[0]).zfill(seq[2])}.jpg")
            target = allocate(
                str(self.source), cand, "create", reserved, "_", seq, rename=True
            )
            outputs.append(Path(target).name)
            seq[0] += 1
        self.assertEqual(
            outputs, ["seq_001.jpg", "seq_003.jpg", "seq_004.jpg", "seq_005.jpg"]
        )

    def test_late_publication_collision_rejected_without_renaming(self):
        reserved = DestinationReservations()
        target, snapshot = allocate_derivative(
            str(self.source), "photo.jpg", str(self.dest), reserved
        )
        entry = {
            "source": str(self.source),
            "identity": identity(str(self.source)),
            "target": target,
            "destination": snapshot,
            "status": "change",
            "publication": "create",
        }
        verify_entry(entry)

        # Late collision appears on disk after approval.
        Path(target).write_bytes(b"late-competing-file")
        staged = self.root / "staged.jpg"
        staged.write_bytes(b"new-output")

        with self.assertRaises((OSError, ValueError)):
            publish_reviewed_derivative(entry, str(staged))

        # Competing file is intact and no silently numbered file was created.
        self.assertEqual(Path(target).read_bytes(), b"late-competing-file")
        self.assertFalse((self.dest / "photo_1.jpg").exists())

    def test_destination_replanning_uses_fresh_reservations(self):
        src_a = self.root / "a" / "photo.jpg"
        src_b = self.root / "b" / "photo.jpg"
        src_a.parent.mkdir()
        src_b.parent.mkdir()
        src_a.write_bytes(b"img-a")
        src_b.write_bytes(b"img-b")

        records = [
            (str(src_a), "", "Ready", ""),
            (str(src_b), "", "Ready", ""),
        ]
        identities = {
            str(src_a): identity(str(src_a)),
            str(src_b): identity(str(src_b)),
        }
        seeds = {
            str(src_a): ("photo_resized.jpg", "jpg"),
            str(src_b): ("photo_resized.jpg", "jpg"),
        }

        updated, snapshots = replan_review_destinations(
            records, identities, seeds, str(self.dest)
        )
        self.assertEqual(
            [Path(row[1]).name for row in updated],
            ["photo_resized.jpg", "photo_resized_1.jpg"],
        )
        self.assertEqual(len(snapshots), 2)


if __name__ == "__main__":
    unittest.main()
