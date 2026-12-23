"""Focused regression tests for DA01 destination allocation scalability and safety."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC_BIN = str(Path(__file__).resolve().parent.parent / "src" / "bin")
if SRC_BIN not in sys.path:
    sys.path.insert(0, SRC_BIN)

import kim_destination as kd


class DestinationScalabilityDA01Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="kim-da01-test-")
        self.root = Path(self._tmp.name)

    def tearDown(self):
        # Ensure any read-only dirs created by permission tests are restored for cleanup.
        for p in self.root.rglob("*"):
            if p.is_dir():
                try:
                    p.chmod(0o755)
                except OSError:
                    pass
        self._tmp.cleanup()

    def test_dense_existing_collisions_exact_numbering_and_linear_probes(self):
        d = self.root / "dense"
        d.mkdir()
        (d / "photo.jpg").write_bytes(b"")
        for i in range(1, 501):
            if i == 250:
                continue  # Leave a gap at 250 to verify exact gap-filling semantics.
            (d / f"photo_{i}.jpg").write_bytes(b"")

        src = str(d / "src.jpg")
        res = kd.DestinationReservations()

        lexists_calls = 0
        scandir_calls = 0
        real_lexists = os.path.lexists
        real_scandir = os.scandir

        def count_lexists(p):
            nonlocal lexists_calls
            lexists_calls += 1
            return real_lexists(p)

        def count_scandir(p="."):
            nonlocal scandir_calls
            scandir_calls += 1
            return real_scandir(p)

        with (
            mock.patch("os.path.lexists", side_effect=count_lexists),
            mock.patch("os.scandir", side_effect=count_scandir),
        ):
            allocated = [
                Path(kd.allocate_derivative(src, "photo.jpg", str(d), res)[0]).name
                for _ in range(50)
            ]

        expected = ["photo_250.jpg"] + [f"photo_{i}.jpg" for i in range(501, 550)]
        self.assertEqual(allocated, expected)
        # Live-probed contiguous watermarks need ZERO os.scandir() calls!
        self.assertEqual(scandir_calls, 0)
        # 500 existing collisions probed once + 50 allocations * 2 live lexists <= 620
        # (vs ~25,000+ under O(N*K) quadratic probing).
        self.assertLessEqual(lexists_calls, 620)

    def test_canonical_allocator_reuses_live_collision_watermarks(self):
        folder = self.root / "canonical"
        folder.mkdir()
        seed = str(folder / "photo.jpg")
        for i in range(100):
            (folder / ("photo.jpg" if i == 0 else f"photo_{i}.jpg")).touch()
        reserved = kd.DestinationReservations()
        with mock.patch("os.path.lexists", wraps=os.path.lexists) as probes:
            outputs = [kd.allocate("/tmp/input.jpg", seed, "create", reserved)
                       for _ in range(20)]
        self.assertEqual(outputs, [str(folder / f"photo_{i}.jpg")
                                  for i in range(100, 120)])
        self.assertLessEqual(probes.call_count, 140)
        (folder / "photo_15.jpg").unlink()
        self.assertEqual(kd.allocate("/tmp/input.jpg", seed, "create", reserved),
                         str(folder / "photo_15.jpg"))

    def test_freed_disk_slot_becomes_eligible_when_directory_changes(self):
        d = self.root / "freed"
        d.mkdir()
        (d / "item.jpg").write_bytes(b"")
        (d / "item_1.jpg").write_bytes(b"")
        (d / "item_2.jpg").write_bytes(b"")

        src = str(d / "src.jpg")
        res = kd.DestinationReservations()

        t1, _ = kd.allocate_derivative(src, "item.jpg", str(d), res)
        self.assertEqual(Path(t1).name, "item_3.jpg")

        # Delete item_1.jpg on disk; directory mtime/ctime changes -> cache invalidates.
        (d / "item_1.jpg").unlink()
        # Advance directory mtime explicitly in case filesystem has coarse tick.
        st = os.stat(d)
        os.utime(d, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))

        t2, _ = kd.allocate_derivative(src, "item.jpg", str(d), res)
        self.assertEqual(Path(t2).name, "item_1.jpg")

    def test_dangling_symlink_is_treated_as_occupied(self):
        d = self.root / "dangling"
        d.mkdir()
        (d / "pic.jpg").symlink_to(d / "does_not_exist_1")
        (d / "pic_1.jpg").symlink_to(d / "does_not_exist_2")

        src = str(d / "src.jpg")
        res = kd.DestinationReservations()
        t, _ = kd.allocate_derivative(src, "pic.jpg", str(d), res)
        self.assertEqual(Path(t).name, "pic_2.jpg")

    def test_directory_alias_shares_physical_reservations_and_entries(self):
        real_dir = self.root / "real"
        real_dir.mkdir()
        (real_dir / "shot.jpg").write_bytes(b"")
        alias_dir = self.root / "alias"
        alias_dir.symlink_to(real_dir)

        res = kd.DestinationReservations()
        t1, _ = kd.allocate_derivative(str(real_dir / "s.jpg"), "shot.jpg", str(real_dir), res)
        t2, _ = kd.allocate_derivative(str(alias_dir / "s.jpg"), "shot.jpg", str(alias_dir), res)
        self.assertEqual(Path(t1).name, "shot_1.jpg")
        self.assertEqual(Path(t2).name, "shot_2.jpg")
        self.assertTrue(t2.startswith(str(alias_dir) + "/"))

    def test_symlink_retargeting_and_permission_loss_invalidate_parent_cache(self):
        dir_a = self.root / "dir_a"
        dir_b = self.root / "dir_b"
        dir_a.mkdir()
        dir_b.mkdir()
        link = self.root / "target_link"
        link.symlink_to(dir_a)

        res = kd.DestinationReservations()
        t1, snap1 = kd.allocate_derivative(str(dir_a / "s.jpg"), "a.jpg", str(link), res)
        self.assertEqual(snap1["parent"], [os.stat(dir_a).st_dev, os.stat(dir_a).st_ino])

        # Retarget symlink to dir_b mid-plan.
        link.unlink()
        link.symlink_to(dir_b)
        t2, snap2 = kd.allocate_derivative(str(dir_b / "s.jpg"), "a.jpg", str(link), res)
        self.assertEqual(snap2["parent"], [os.stat(dir_b).st_dev, os.stat(dir_b).st_ino])
        self.assertEqual(Path(t2).name, "a.jpg")

        # Permission loss on dir_b updates st_ctime_ns -> must fail closed (unless root).
        if os.geteuid() != 0:
            dir_b.chmod(0o555)
            try:
                with self.assertRaises(ValueError):
                    kd.allocate_derivative(str(dir_b / "s.jpg"), "b.jpg", str(link), res)
            finally:
                dir_b.chmod(0o755)

    def test_discard_and_clear_reset_watermarks_and_skip_block_policies(self):
        d = self.root / "policies"
        d.mkdir()
        (d / "x.jpg").write_bytes(b"")
        src = str(d / "src.jpg")
        res = kd.DestinationReservations()

        with self.assertRaises(kd.CollisionSkippedError):
            kd.allocate_derivative(src, "x.jpg", str(d), res, collision_policy="skip")
        with self.assertRaises(kd.CollisionBlockedError):
            kd.allocate_derivative(src, "x.jpg", str(d), res, collision_policy="block")

        t1, snap1 = kd.allocate_derivative(src, "x.jpg", str(d), res)
        self.assertEqual(Path(t1).name, "x_1.jpg")
        res.discard((snap1["parent"][0], snap1["parent"][1], "x_1.jpg"))
        t2, _ = kd.allocate_derivative(src, "x.jpg", str(d), res)
        self.assertEqual(Path(t2).name, "x_1.jpg")

    def test_metadata_editor_build_plan_allocates_lazily_and_once_per_image(self):
        import kim_metadata_editor as kme

        d = self.root / "meta"
        d.mkdir()
        files = []
        records = {}
        for i in range(40):
            p = d / f"img_{i:02d}.jpg"
            p.write_bytes(b"\xff\xd8\xff\xd9")
            resolved = str(p.resolve())
            files.append(str(p))
            records[resolved] = kme.MetadataRecord(
                resolved,
                [
                    kme.MetadataEntry(
                        "FileType", ("File",), "FileType", "JPEG", resolved, "File:FileType"
                    )
                ],
            )

        real_alloc = kd.allocate_derivative
        alloc_calls = 0

        def count_alloc(*args, **kwargs):
            nonlocal alloc_calls
            alloc_calls += 1
            return real_alloc(*args, **kwargs)

        # 1. Zero active drafts -> 0 allocate_derivative calls!
        with mock.patch("kim_destination.allocate_derivative", side_effect=count_alloc):
            rows_empty = kme.build_plan(files, records, {}, "Individual")
        self.assertEqual(alloc_calls, 0)
        self.assertTrue(all(r["result"] == "No output planned" for r in rows_empty))

        # 2. 10 images with 3 active fields each -> exactly 10 allocate_derivative calls (not 30 or 40)!
        drafts = {}
        for i in range(10):
            resolved = str((d / f"img_{i:02d}.jpg").resolve())
            drafts[resolved] = {
                "title": kme.Draft("Replace", "Sunset"),
                "caption": kme.Draft("Replace", "Evening sky"),
                "copyright": kme.Draft("Replace", "2026 Studio"),
            }

        with mock.patch("kim_destination.allocate_derivative", side_effect=count_alloc):
            rows_active = kme.build_plan(files, records, drafts, "Individual")
        self.assertEqual(alloc_calls, 10)
        valid_rows = [r for r in rows_active if r["status"] == "valid"]
        self.assertEqual(len(valid_rows), 30)
        self.assertEqual(len({r["result"] for r in valid_rows}), 10)

        # 3. Mixed valid/blocked proposals & physical alias independence:
        # blocked/excluded or aliased proposals must NOT consume destinations for other rows.
        alias_dir = self.root / "meta_alias"
        alias_dir.symlink_to(d)
        alias_p0 = str(alias_dir / "img_00.jpg")
        mixed_files = [files[0], alias_p0]
        mixed_drafts = {
            str((d / "img_00.jpg").resolve()): {
                "title": kme.Draft("Replace", "Valid title"),
                "caption": kme.Draft("Replace", ""),  # blocked (blank Replace)
            }
        }
        rows_mixed = kme.build_plan(mixed_files, records, mixed_drafts, "Individual")
        valid_mixed = [r for r in rows_mixed if r["status"] == "valid"]
        blocked_mixed = [r for r in rows_mixed if r["status"] == "blocked"]
        self.assertEqual(len(valid_mixed), 2)
        self.assertEqual(len(blocked_mixed), 2)
        self.assertTrue(all(r["result"] == "No output planned" for r in blocked_mixed))
        # Neither alias consumes the other's -metadata filename in view-only build_plan().
        self.assertEqual(Path(valid_mixed[0]["result"]).name, "img_00-metadata.jpg")
        self.assertEqual(Path(valid_mixed[1]["result"]).name, "img_00-metadata.jpg")

    def test_ancestor_renamed_with_line_break_rejected_even_with_same_dest_inode(self):
        ancestor = self.root / "ancestor_ok"
        dest = ancestor / "leaf"
        dest.mkdir(parents=True)
        alias = self.root / "alias_leaf"
        alias.symlink_to(dest)

        res = kd.DestinationReservations()
        t1, snap1 = kd.allocate_derivative(str(dest / "s.jpg"), "a.jpg", str(alias), res)
        self.assertEqual(Path(t1).name, "a.jpg")

        # Rename ancestor to include a prohibited line break; destination inode is UNCHANGED.
        bad_ancestor = self.root / "ancestor\nbad"
        ancestor.rename(bad_ancestor)
        alias.unlink()
        alias.symlink_to(bad_ancestor / "leaf")
        self.assertEqual(
            [os.stat(alias).st_dev, os.stat(alias).st_ino],
            snap1["parent"],
        )

        try:
            with self.assertRaises(ValueError):
                kd.allocate_derivative(str(alias / "s.jpg"), "b.jpg", str(alias), res)
        finally:
            # Restore clean name for tearDown.
            bad_ancestor.rename(ancestor)

    def test_directory_mutation_during_collision_probing_is_not_retained(self):
        d = self.root / "mut_probe"
        d.mkdir()
        (d / "f.jpg").write_bytes(b"")
        (d / "f_1.jpg").write_bytes(b"")
        (d / "f_2.jpg").write_bytes(b"")

        res = kd.DestinationReservations()
        real_lexists = os.path.lexists
        mutated = [False]

        def mutating_lexists(p):
            if not mutated[0] and Path(p).name == "f_3.jpg":
                mutated[0] = True
                (d / "f_1.jpg").unlink()
                st = os.stat(d)
                os.utime(d, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
            return real_lexists(p)

        with mock.patch("os.path.lexists", side_effect=mutating_lexists):
            target, _ = kd.allocate_derivative(str(d / "s.jpg"), "f.jpg", str(d), res)

        # Must reclaim freed f_1.jpg and NOT retain the stale watermark.
        self.assertEqual(Path(target).name, "f_1.jpg")
        self.assertEqual(res._fs_watermark_count, 0)

    def test_directory_mutation_during_candidate_selection_reclaims_freed_number(self):
        d = self.root / "mut_cand"
        d.mkdir()
        (d / "g.jpg").write_bytes(b"")
        (d / "g_1.jpg").write_bytes(b"")
        (d / "g_2.jpg").write_bytes(b"")

        res = kd.DestinationReservations()
        t1, _ = kd.allocate_derivative(str(d / "s.jpg"), "g.jpg", str(d), res)
        self.assertEqual(Path(t1).name, "g_3.jpg")
        self.assertEqual(res._fs_watermark_count, 1)

        # Mutate directory (delete g_1.jpg + advance mtime) right when live lexists
        # checks g_4.jpg after watermark skipping.
        real_lexists = os.path.lexists
        mutated = [False]

        def mutating_lexists(p):
            if not mutated[0] and Path(p).name == "g_4.jpg":
                mutated[0] = True
                (d / "g_1.jpg").unlink()
                st = os.stat(d)
                os.utime(d, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
            return real_lexists(p)

        with mock.patch("os.path.lexists", side_effect=mutating_lexists):
            t2, _ = kd.allocate_derivative(str(d / "s.jpg"), "g.jpg", str(d), res)

        self.assertEqual(Path(t2).name, "g_1.jpg")

    def test_large_unrelated_directory_isolated_collisions_and_aggregate_cache_bounds(self):
        from kim_process import ProcessCancelled, inspection_context

        # 1. Large directory with 2,000 unrelated files + 2 isolated collisions:
        # must NEVER enumerate the directory (scandir=0) and probe only the 2 collisions.
        d_unrelated = self.root / "unrelated_2000"
        d_unrelated.mkdir()
        for i in range(2000):
            (d_unrelated / f"other_{i:04d}.txt").write_bytes(b"")
        (d_unrelated / "solo.jpg").write_bytes(b"")
        (d_unrelated / "solo_1.jpg").write_bytes(b"")

        res = kd.DestinationReservations()
        scandir_calls = 0
        lexists_calls = 0
        real_scandir = os.scandir
        real_lexists = os.path.lexists

        def count_scandir(p="."):
            nonlocal scandir_calls
            scandir_calls += 1
            return real_scandir(p)

        def count_lexists(p):
            nonlocal lexists_calls
            lexists_calls += 1
            return real_lexists(p)

        with (
            mock.patch("os.scandir", side_effect=count_scandir),
            mock.patch("os.path.lexists", side_effect=count_lexists),
        ):
            t1, _ = kd.allocate_derivative(str(d_unrelated / "s.jpg"), "solo.jpg", str(d_unrelated), res)
            t2, _ = kd.allocate_derivative(str(d_unrelated / "s.jpg"), "solo.jpg", str(d_unrelated), res)

        self.assertEqual(Path(t1).name, "solo_2.jpg")
        self.assertEqual(Path(t2).name, "solo_3.jpg")
        self.assertEqual(scandir_calls, 0)
        # Call 1: 3 lexists (solo, solo_1, solo_2) + 1 snapshot; Call 2: 1 lexists (solo_3) + 1 snapshot = 6.
        self.assertEqual(lexists_calls, 6)

        # 2. Aggregate watermark cache budget enforced incrementally across multiple directories.
        res_budget = kd.DestinationReservations()
        with (
            mock.patch.object(kd, "_MAX_WATERMARK_DIRECTORIES", 3),
            mock.patch.object(kd, "_MAX_WATERMARK_ENTRIES", 5),
        ):
            for k in range(6):
                dk = self.root / f"budget_{k}"
                dk.mkdir()
                for fam in ("a.jpg", "b.jpg"):
                    (dk / fam).write_bytes(b"")
                    kd.allocate_derivative(str(dk / "s.jpg"), fam, str(dk), res_budget)

        self.assertLessEqual(len(res_budget._fs_watermarks), 3)
        self.assertLessEqual(res_budget._fs_watermark_count, 5)
        self.assertEqual(
            res_budget._fs_watermark_count,
            sum(len(fams) for _, fams in res_budget._fs_watermarks.values()),
        )

        # 3. Cancellation is checked during dense collision probing.
        d_cancel = self.root / "cancel_probe"
        d_cancel.mkdir()
        (d_cancel / "c.jpg").write_bytes(b"")
        for i in range(1, 50):
            (d_cancel / f"c_{i}.jpg").write_bytes(b"")

        res_cancel = kd.DestinationReservations()
        calls = [0]

        def cancel_after_start():
            calls[0] += 1
            return calls[0] > 5

        with inspection_context(cancelled=cancel_after_start):
            with self.assertRaises(ProcessCancelled):
                kd.allocate_derivative(
                    str(d_cancel / "s.jpg"), "c.jpg", str(d_cancel), res_cancel
                )


if __name__ == "__main__":
    unittest.main()
