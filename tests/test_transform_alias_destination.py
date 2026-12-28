"""Focused regression tests for logical directory alias preservation in Transform and Destination."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from kim_action_dialog import _shared_transform_validate_destination
from kim_destination import (
    physical_target_key,
    target_snapshot,
    validate_shared_directory,
)


class LogicalAliasDestinationTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.real_dir = self.root / "real_out"
        self.real_dir.mkdir()
        self.alias_a = self.root / "alias_a"
        self.alias_b = self.root / "alias_b"
        self.alias_a.symlink_to(self.real_dir)
        self.alias_b.symlink_to(self.real_dir)
        self.broken = self.root / "broken_alias"
        self.broken.symlink_to(self.root / "does_not_exist")

    def test_transform_validate_destination_preserves_alias(self):
        fake = SimpleNamespace(
            destination_entry=SimpleNamespace(text=lambda: str(self.alias_a))
        )
        value, error = _shared_transform_validate_destination(fake)
        self.assertIsNone(error)
        self.assertEqual(value, str(self.alias_a))

    def test_distinct_aliases_share_physical_identity_for_collision_safety(self):
        key_real = physical_target_key(str(self.real_dir / "photo.jpg"))
        key_a = physical_target_key(str(self.alias_a / "photo.jpg"))
        key_b = physical_target_key(str(self.alias_b / "photo.jpg"))
        self.assertEqual(key_real, key_a)
        self.assertEqual(key_a, key_b)

    def test_broken_directory_symlink_is_rejected(self):
        fake = SimpleNamespace(
            destination_entry=SimpleNamespace(text=lambda: str(self.broken))
        )
        value, error = _shared_transform_validate_destination(fake)
        self.assertIsNone(value)
        self.assertIsNotNone(error)
        with self.assertRaises(ValueError):
            validate_shared_directory(str(self.broken), preserve_alias=True)

    def test_alias_retarget_changes_target_snapshot_parent_inode(self):
        other = self.root / "other_real"
        other.mkdir()
        snap_before = target_snapshot(str(self.alias_a / "out.jpg"))
        self.alias_a.unlink()
        self.alias_a.symlink_to(other)
        snap_after = target_snapshot(str(self.alias_a / "out.jpg"))
        self.assertNotEqual(snap_before["parent"], snap_after["parent"])


if __name__ == "__main__":
    unittest.main()
