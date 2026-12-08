"""Regression coverage for authoritative Python filename preferences and allocation."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
SRC_BIN = ROOT / "src/bin"

sys.path.insert(0, str(SRC_BIN))

from kim_preview import (
    allocate_derivative,
    derivative_filename_seed,
)
from kim_settings_dialog import (
    AFFIX_ITEMS,
    DEFAULTS,
    load_settings,
    save_settings,
)
from kim_settings_file import (
    affix_position,
    read_affix_preferences,
    validated_affix,
)


class OutputFilenameTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(
            prefix="kimng-filename-test-"
        )
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)
        self.config = self.root / "config"

        self.settings_path = (
            self.config / "kimng/settings.conf"
        )

        self.defaults = {
            "KIM_AFFIX_" + tag.upper().replace("-", "_"):
                DEFAULTS["KIM_AFFIX_" + tag.upper().replace("-", "_")]
            for tag, _, _, _ in AFFIX_ITEMS
        }

    def preferences(self, **overrides):
        return read_affix_preferences(
            self.defaults,
            env={
                "XDG_CONFIG_HOME": str(self.config),
                **overrides,
            },
        )

    def save_preferences(self, **overrides):
        values = {
            **DEFAULTS,
            **overrides,
        }

        self.settings_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        save_settings(
            self.settings_path,
            values,
        )

    def allocate(self, source, seed, reserved=None, **kwargs):
        if reserved is None:
            reserved = set()

        return allocate_derivative(
            str(source),
            seed,
            str(source.parent),
            reserved,
            **kwargs,
        )

    def test_all_defaults_and_positions(self):
        self.assertEqual(len(AFFIX_ITEMS), 21)

        preferences = self.preferences()

        self.assertEqual(preferences["KIM_NAME_AFFIX_POSITION"], "suffix",)

        for tag, _, extension, separator in AFFIX_ITEMS:
            key = (
                "KIM_AFFIX_"
                + tag.upper().replace("-", "_")
            )

            with self.subTest(tag=tag):
                expected_affix = (
                    "flopped_horizontal"
                    if tag == "flipped_horizontal"
                    else tag
                )

                self.assertEqual(DEFAULTS[key], expected_affix)
                self.assertEqual(preferences[key], expected_affix)

                for position in ("prefix", "suffix"):
                    selected = self.preferences(
                        **{
                            key: expected_affix,
                            "KIM_NAME_AFFIX_POSITION": position,
                        }
                    )

                    self.assertEqual(selected[key], expected_affix,)

                    self.assertEqual(selected["KIM_NAME_AFFIX_POSITION"], position,)

                    # Ordinary image derivatives use the shared
                    # underscore naming helper. Video separators
                    # are exercised through their real planners.
                    if separator != "_":
                        continue

                    source = (
                        self.root
                        / f"photo.{extension}"
                    )

                    expected = (
                        f"{expected_affix}_photo.{extension}"
                        if position == "prefix"
                        else f"photo_{expected_affix}.{extension}"
                    )

                    self.assertEqual(
                        derivative_filename_seed(
                            str(source),
                            selected[key],
                            position,
                        ),
                        expected,
                    )

    def test_flop_filename_default_and_custom_override(self):
        preferences = self.preferences()

        self.assertEqual(
            preferences["KIM_AFFIX_FLIPPED_HORIZONTAL"],
            "flopped_horizontal",
        )

        self.assertEqual(
            derivative_filename_seed(
                str(self.root / "photo.jpg"),
                preferences["KIM_AFFIX_FLIPPED_HORIZONTAL"],
                "suffix",
            ),
            "photo_flopped_horizontal.jpg",
        )

        custom = self.preferences(
            KIM_AFFIX_FLIPPED_HORIZONTAL="mirrored",
        )

        self.assertEqual(
            derivative_filename_seed(
                str(self.root / "photo.jpg"),
                custom["KIM_AFFIX_FLIPPED_HORIZONTAL"],
                "prefix",
            ),
            "mirrored_photo.jpg",
        )

    def test_custom_numbers_and_positions(self):
        source = self.root / "photo.jpg"
        source.write_bytes(b"original")

        for position, expected in (
            ("suffix", "photo_com_2.jpg"),
            ("prefix", "com_photo_2.jpg"),
        ):
            with self.subTest(position=position):
                preferences = self.preferences(
                    KIM_AFFIX_COMPRESSED="com",
                    KIM_NAME_AFFIX_POSITION=position,
                )

                seed = derivative_filename_seed(
                    str(source),
                    preferences["KIM_AFFIX_COMPRESSED"],
                    position,
                )

                occupied = source.with_name(seed)

                first_numbered = source.with_name(
                    occupied.stem
                    + "_1"
                    + occupied.suffix
                )

                occupied.write_bytes(b"existing")
                first_numbered.write_bytes(b"existing one")

                target, snapshot = self.allocate(
                    source,
                    seed,
                )

                self.assertEqual(
                    Path(target).name,
                    expected,
                )

                self.assertIsNone(snapshot["entry"])

                self.assertEqual(
                    occupied.read_bytes(),
                    b"existing",
                )

                self.assertEqual(
                    first_numbered.read_bytes(),
                    b"existing one",
                )

                self.assertEqual(
                    source.read_bytes(),
                    b"original",
                )

    def test_rejects_unicode_and_unsafe_labels(self):
        for value in (
            "é",
            "../evil",
            "/tmp",
            "a.b",
            "a b",
            "",
            "x" * 33,
            "$(false)",
            "line\nbreak",
        ):
            with self.subTest(value=value):
                preferences = self.preferences(
                    KIM_AFFIX_COMPRESSED=value,
                )

                self.assertEqual(preferences["KIM_AFFIX_COMPRESSED"], "compressed",)

                self.assertEqual(
                    validated_affix(value, "compressed"),
                    "compressed",
                )

                self.assertEqual(
                    derivative_filename_seed(
                        str(self.root / "photo.jpg"),
                        preferences["KIM_AFFIX_COMPRESSED"],
                        "suffix",
                    ),
                    "photo_compressed.jpg",
                )

                with self.assertRaises(ValueError):
                    derivative_filename_seed(
                        str(self.root / "photo.jpg"),
                        value,
                        "suffix",
                    )

    def test_valid_custom_affixes(self):
        for value in (
            "com",
            "sound",
            "web-export",
            "camera_2",
            "x" * 32,
        ):
            with self.subTest(value=value):
                self.assertEqual(
                    validated_affix(value, "default"),
                    value,
                )

    def test_saved_settings_validation_and_precedence(self):
        self.save_preferences(
            KIM_AFFIX_COMPRESSED="com",
            KIM_AFFIX_AUDIO="sound",
            KIM_NAME_AFFIX_POSITION="prefix",
        )

        loaded = load_settings(self.settings_path)

        self.assertEqual(loaded["KIM_AFFIX_COMPRESSED"], "com",)

        self.assertEqual(
            self.settings_path.stat().st_mode & 0o777,
            0o600,
        )

        preferences = self.preferences()

        self.assertEqual(preferences["KIM_AFFIX_COMPRESSED"], "com",)

        self.assertEqual(preferences["KIM_AFFIX_AUDIO"], "sound",)

        self.assertEqual(preferences["KIM_NAME_AFFIX_POSITION"], "prefix",)

        overridden = self.preferences(
            KIM_AFFIX_COMPRESSED="zip",
            KIM_NAME_AFFIX_POSITION="suffix",
        )

        self.assertEqual(overridden["KIM_AFFIX_COMPRESSED"], "zip",)

        self.assertEqual(overridden["KIM_NAME_AFFIX_POSITION"], "suffix",)

        self.assertEqual(overridden["KIM_AFFIX_AUDIO"], "sound",)

        self.assertEqual(
            derivative_filename_seed(
                str(self.root / "photo.jpg"),
                overridden["KIM_AFFIX_COMPRESSED"],
                overridden["KIM_NAME_AFFIX_POSITION"],
            ),
            "photo_zip.jpg",
        )

    def test_invalid_saved_duplicate_values_are_safe(self):
        self.save_preferences(
            KIM_AFFIX_AUDIO="sound",
        )

        marker = self.root / "shell-expression-executed"

        with self.settings_path.open("a") as stream:
            stream.write(
                "KIM_AFFIX_WEB=é\n"
                f"KIM_AFFIX_AUDIO=$(touch {marker})\n"
            )

        preferences = self.preferences()

        # The Python reader validates the final effective value,
        # rather than retaining an earlier valid duplicate.
        self.assertEqual(preferences["KIM_AFFIX_WEB"], "web",)

        self.assertEqual(preferences["KIM_AFFIX_AUDIO"], "audio",)

        self.assertFalse(marker.exists())

    def test_invalid_environment_override_is_safe(self):
        self.save_preferences(
            KIM_AFFIX_COMPRESSED="com",
            KIM_NAME_AFFIX_POSITION="prefix",
        )

        preferences = self.preferences(
            KIM_AFFIX_COMPRESSED="../unsafe",
            KIM_NAME_AFFIX_POSITION="invalid",
        )

        self.assertEqual(preferences["KIM_AFFIX_COMPRESSED"], "compressed",)

        self.assertEqual(preferences["KIM_NAME_AFFIX_POSITION"], "suffix",)

        self.assertEqual(
            affix_position("invalid"),
            "suffix",
        )

    def test_invalid_filename_position_is_rejected(self):
        with self.assertRaises(ValueError):
            derivative_filename_seed(
                str(self.root / "photo.jpg"),
                "compressed",
                "invalid",
            )

    def test_batch_reservations_are_unique(self):
        source = self.root / "photo.jpg"
        source.write_bytes(b"original")

        reserved = set()

        first, first_snapshot = self.allocate(
            source,
            "photo_compressed.jpg",
            reserved,
        )

        second, second_snapshot = self.allocate(
            source,
            "photo_compressed.jpg",
            reserved,
        )

        self.assertEqual(
            Path(first).name,
            "photo_compressed.jpg",
        )

        self.assertEqual(
            Path(second).name,
            "photo_compressed_1.jpg",
        )

        self.assertIsNone(first_snapshot["entry"])
        self.assertIsNone(second_snapshot["entry"])

        self.assertFalse(Path(first).exists())
        self.assertFalse(Path(second).exists())

    def test_dangling_symlink_is_not_an_available_name(self):
        source = self.root / "photo.jpg"
        source.write_bytes(b"original")

        occupied = self.root / "photo_compressed.jpg"

        occupied.symlink_to(
            self.root / "missing-target"
        )

        target, snapshot = self.allocate(
            source,
            occupied.name,
        )

        self.assertEqual(
            Path(target).name,
            "photo_compressed_1.jpg",
        )

        self.assertIsNone(snapshot["entry"])
        self.assertTrue(occupied.is_symlink())

    def test_unsafe_filename_seed_is_rejected(self):
        source = self.root / "photo.jpg"

        for seed in (
            "",
            "../outside.jpg",
            "/tmp/outside.jpg",
            "subfolder/photo.jpg",
        ):
            with self.subTest(seed=seed):
                with self.assertRaises(ValueError):
                    self.allocate(source, seed)

    def test_unicode_source_and_complete_stem_are_preserved(self):
        source = (
            self.root / "family.photo 雪.jpg"
        )

        self.assertEqual(
            derivative_filename_seed(
                str(source),
                "web",
                "suffix",
            ),
            "family.photo 雪_web.jpg",
        )

        self.assertEqual(
            derivative_filename_seed(
                str(source),
                "web",
                "prefix",
            ),
            "web_family.photo 雪.jpg",
        )


    def test_compound_gps_and_ai_affixes(self):
        from kim_metadata_workflow import output_seeds

        sources = [
            str(self.root / "photo.png"),
            str(self.root / "second.jpg"),
        ]

        cases = (
            ("suffix", False, ["photo_loc.png", "second_loc.jpg"]),
            ("suffix", True, ["photo_loc_gen.png", "second_loc_gen.jpg"]),
            ("prefix", False, ["loc_photo.png", "loc_second.jpg"]),
            ("prefix", True, ["loc_gen_photo.png", "loc_gen_second.jpg"]),
        )

        for position, remove_ai, expected in cases:
            with self.subTest(position=position, remove_ai=remove_ai):
                settings = self.preferences(
                    KIM_AFFIX_GPS="loc",
                    KIM_AFFIX_AI="gen",
                    KIM_NAME_AFFIX_POSITION=position,
                )

                result = output_seeds(
                    "stripmeta", sources, settings,
                    remove_ai=remove_ai,
                )

                self.assertEqual(
                    result["strip_seeds"]["gps"],
                    [str(self.root / name) for name in expected],
                )

    def test_web_export_default_name(self):
        preferences = self.preferences()

        self.assertEqual(
            derivative_filename_seed(
                str(self.root / "garden.jpg"),
                preferences["KIM_AFFIX_WEB"],
                "suffix",
            ),
            "garden_web.jpg",
        )


if __name__ == "__main__":
    unittest.main()
