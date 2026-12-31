"""Focused F09 regression tests for exact-source IFD0 container qualification."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from kim_metadata_editor import Draft, FIELD_SPECS, new_destination
from kim_metadata_execution import verify_encoded_data, verify_metadata_scope
from kim_metadata_execution_plan import (
    QUALIFIED_EXACT_EXIF_CONTAINERS,
    QUALIFIED_EXACT_EXIF_TAGS, _snapshot, build_execution_contract,
    execute_approved_image,
)
from kim_metadata_reader import read_metadata
from kim_metadata_sources import SOURCE_PRIORITY_DEFAULT, metadata_representations


class ExactContainerMetadataTests(unittest.TestCase):
    def setUp(self):
        for tool in ("magick", "exiftool"):
            if not shutil.which(tool):
                self.skipTest(tool + " is required")
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def make_image(self, name, coder, args):
        path = self.root / name
        subprocess.run(["magick", "-size", "24x16", "gradient:red-blue", *args, f"{coder}:{path}"],
                       check=True, capture_output=True)
        return str(path)

    def seed(self, path, *assignments):
        subprocess.run(
            ["exiftool", "-overwrite_original", *assignments, "--", path],
            check=True, capture_output=True,
        )

    def contract(self, path, spec, operation, value, consent=False):
        records = read_metadata([path])
        reps = metadata_representations(records[path], spec)
        target = reps[0].target if reps else new_destination(path, spec)
        return build_execution_contract(
            [path], records,
            {path: {spec.key: Draft(operation, value, target, authorize_new_target=consent)}},
            (), (), {}, SOURCE_PRIORITY_DEFAULT,
        )

    def values(self, path, selector):
        record = read_metadata([str(path)])[str(path)]
        group, name = selector.split(":")
        return [
            entry.value for entry in record.entries
            if entry.name == name and group in entry.groups
        ]

    def test_tiff_exact_ifd0_roundtrip(self):
        from kim_image_encoding import find_srgb_profile, inspect_protected_icc
        from kim_process import source_token

        icc = find_srgb_profile()
        spec = next(s for s in FIELD_SPECS if s.key == "ifd0_document_name")
        cases = (
            ("sample.tiff", "TIFF", "TIFF", ["-depth", "8", "-compress", "Zip", "-profile", icc]),
            ("alpha16.tiff", "TIFF", "TIFF", ["-depth", "16", "-compress", "Zstd"]),
        )
        for name, coder, im_coder, args in cases:
            with self.subTest(container=name):
                path = self.make_image(name, im_coder, args)
                self.seed(path, "-XMP-dc:Creator=Keep XMP")
                has_icc = bool(inspect_protected_icc(Path(path), source_token(Path(path).lstat())))
                expected_icc = (
                    inspect_protected_icc(Path(path), source_token(Path(path).lstat()))
                    if has_icc else b""
                )

                # Consent required when target is absent.
                blocked = self.contract(path, spec, "Replace", "Plate 07", consent=False)
                self.assertTrue(blocked.blocked)
                self.assertIn("authorization", blocked.images[0].changes[0].reason)

                # Non-ASCII rejected.
                bad = self.contract(path, spec, "Replace", "Café", consent=True)
                self.assertTrue(bad.blocked)
                self.assertIn("ASCII", bad.images[0].changes[0].reason)

                # Create derivative with consent.
                plan = self.contract(path, spec, "Replace", "Plate 07", consent=True)
                self.assertFalse(plan.blocked, plan)
                before = _snapshot(path)
                execute_approved_image(plan, path, approved_seal=plan.seal)
                self.assertEqual(before, _snapshot(path))
                out = Path(plan.images[0].output.path)
                verify_encoded_data(Path(path), out, coder)
                self.assertEqual(self.values(out, "IFD0:DocumentName"), ["Plate 07"])
                self.assertEqual(self.values(out, "XMP-dc:Creator"), [["Keep XMP"]])
                if has_icc:
                    self.assertEqual(
                        inspect_protected_icc(out, source_token(out.lstat())),
                        expected_icc,
                    )

                # Existing target: Replace and Clear.
                self.seed(path, "-IFD0:DocumentName=Plate 07")
                rep = self.contract(path, spec, "Replace", "Plate 08")
                self.assertFalse(rep.blocked, rep)
                execute_approved_image(rep, path, approved_seal=rep.seal)
                rep_out = Path(rep.images[0].output.path)
                verify_encoded_data(Path(path), rep_out, coder)
                self.assertEqual(self.values(rep_out, "IFD0:DocumentName"), ["Plate 08"])

                clr = self.contract(path, spec, "Clear", "")
                self.assertFalse(clr.blocked, clr)
                execute_approved_image(clr, path, approved_seal=clr.seal)
                clr_out = Path(clr.images[0].output.path)
                verify_encoded_data(Path(path), clr_out, coder)
                self.assertEqual(self.values(clr_out, "IFD0:DocumentName"), [])

    def test_png_webp_avif_heic_exact_ifd0_roundtrip(self):
        spec = next(s for s in FIELD_SPECS if s.key == "ifd0_artist")
        self.assertIn(spec.exact_exif, QUALIFIED_EXACT_EXIF_TAGS)
        for fmt in ("PNG", "WEBP", "AVIF", "HEIC"):
            self.assertIn(fmt, QUALIFIED_EXACT_EXIF_CONTAINERS)

        base = self.make_image("base.png", "PNG24", ["-depth", "8"])
        webp = str(self.root / "sample.webp")
        subprocess.run(["magick", base, webp], check=True, capture_output=True)
        avif = str(self.root / "sample.avif")
        subprocess.run(
            ["heif-enc", "-A", "-e", "aom", "-q", "85", "-p", "speed=6", "-o", avif, base],
            check=True, capture_output=True,
        )
        heic = str(self.root / "sample.heic")
        subprocess.run(
            ["heif-enc", "--hevc", "-e", "x265", "-q", "85", "-p", "preset=medium", "-o", heic, base],
            check=True, capture_output=True,
        )

        cases = (
            (base, "PNG", False),
            (webp, "WEBP", True),
            (avif, "AVIF", True),
            (heic, "HEIC", True),
        )
        for path, coder, decoded_only in cases:
            with self.subTest(container=coder):
                self.seed(path, "-XMP-dc:Creator=Keep XMP")

                # Consent required when target is absent.
                blocked = self.contract(path, spec, "Replace", "Artist One", consent=False)
                self.assertTrue(blocked.blocked)
                self.assertIn("authorization", blocked.images[0].changes[0].reason)

                # Non-ASCII rejected.
                bad = self.contract(path, spec, "Replace", "Caf\u00e9", consent=True)
                self.assertTrue(bad.blocked)
                self.assertIn("ASCII", bad.images[0].changes[0].reason)

                # Create EXIF IFD0 derivative with consent.
                plan = self.contract(path, spec, "Replace", "Artist One", consent=True)
                self.assertFalse(plan.blocked, plan)
                before = _snapshot(path)
                execute_approved_image(plan, path, approved_seal=plan.seal)
                self.assertEqual(before, _snapshot(path))
                out = Path(plan.images[0].output.path)
                if not decoded_only:
                    verify_encoded_data(Path(path), out, coder)
                self.assertEqual(self.values(out, "IFD0:Artist"), ["Artist One"])
                self.assertEqual(self.values(out, "XMP-dc:Creator"), [["Keep XMP"]])

                # Existing target: Replace and Clear.
                self.seed(path, "-IFD0:Artist=Artist One")
                rep = self.contract(path, spec, "Replace", "Artist Two")
                self.assertFalse(rep.blocked, rep)
                execute_approved_image(rep, path, approved_seal=rep.seal)
                rep_out = Path(rep.images[0].output.path)
                if not decoded_only:
                    verify_encoded_data(Path(path), rep_out, coder)
                self.assertEqual(self.values(rep_out, "IFD0:Artist"), ["Artist Two"])
                self.assertEqual(self.values(rep_out, "XMP-dc:Creator"), [["Keep XMP"]])

                clr = self.contract(path, spec, "Clear", "")
                self.assertFalse(clr.blocked, clr)
                execute_approved_image(clr, path, approved_seal=clr.seal)
                clr_out = Path(clr.images[0].output.path)
                if not decoded_only:
                    verify_encoded_data(Path(path), clr_out, coder)
                self.assertEqual(self.values(clr_out, "IFD0:Artist"), [])
                self.assertEqual(self.values(clr_out, "XMP-dc:Creator"), [["Keep XMP"]])

    def test_validator_rejects_unauthorized_side_effects(self):
        # 1. Extra unauthorized modification alongside authorized exact IFD0 creation on PNG.
        src = Path(self.make_image("guard.png", "PNG24", ["-depth", "8"]))
        self.seed(str(src), "-XMP-dc:Creator=Original")
        tampered = self.root / "guard_tampered.png"
        shutil.copy2(src, tampered)
        self.seed(str(tampered), "-IFD0:Artist=Allowed", "-XMP-dc:Creator=Tampered")
        with self.assertRaisesRegex(ValueError, "Unapproved embedded metadata change"):
            verify_metadata_scope(src, tampered, [("IFD0:Artist", "Allowed")], encoded_format="PNG")

        # 2. XMP-only edit must not authorize introducing File:ExifByteOrder.
        xmp_only = self.root / "guard_xmp_exif.png"
        shutil.copy2(src, xmp_only)
        self.seed(str(xmp_only), "-XMP-dc:Creator=Updated", "-IFD0:Artist=Sneaky")
        with self.assertRaisesRegex(ValueError, "Unapproved embedded metadata change"):
            verify_metadata_scope(src, xmp_only, [("XMP-dc:Creator", ("Updated",))], encoded_format="PNG")

        # 3. Unsupported container (GIF) remains blocked.
        gif = self.make_image("unsupported.gif", "GIF", [])
        spec = next(s for s in FIELD_SPECS if s.key == "ifd0_artist")
        blocked = self.contract(gif, spec, "Replace", "Artist", consent=True)
        self.assertTrue(blocked.blocked, blocked)
        self.assertIn("qualified", blocked.images[0].changes[0].reason)

    def test_picexamples_real_fixtures(self):
        fixtures_root = Path("/home/coolian/tmp/picexamples")
        if not fixtures_root.exists():
            self.skipTest("picexamples directory not available")

        artist_spec = next(s for s in FIELD_SPECS if s.key == "ifd0_artist")
        software_spec = next(s for s in FIELD_SPECS if s.key == "ifd0_software")

        # WebP, AVIF real fixtures (create EXIF IFD0:Artist)
        for name in ("webp sample1.webp", "avif blue-avif-8bit.avif"):
            origin = fixtures_root / name
            if not origin.exists():
                continue
            with self.subTest(fixture=name):
                copy = str(self.root / name)
                shutil.copy2(origin, copy)
                before = _snapshot(copy)
                plan = self.contract(copy, artist_spec, "Replace", "KIMng Artist", consent=True)
                self.assertFalse(plan.blocked, plan)
                execute_approved_image(plan, copy, approved_seal=plan.seal)
                self.assertEqual(before, _snapshot(copy))
                out = Path(plan.images[0].output.path)
                self.assertEqual(self.values(out, "IFD0:Artist"), ["KIMng Artist"])

        # HEIC with existing EXIF (iphone IMG_1382.HEIC): replace existing IFD0:Software
        heic_origin = fixtures_root / "iphone IMG_1382.HEIC"
        if heic_origin.exists():
            with self.subTest(fixture=heic_origin.name):
                copy = str(self.root / heic_origin.name)
                shutil.copy2(heic_origin, copy)
                before = _snapshot(copy)
                plan = self.contract(copy, software_spec, "Replace", "KIMng 1.0")
                self.assertFalse(plan.blocked, plan)
                execute_approved_image(plan, copy, approved_seal=plan.seal)
                self.assertEqual(before, _snapshot(copy))
                out = Path(plan.images[0].output.path)
                self.assertEqual(self.values(out, "IFD0:Software"), ["KIMng 1.0"])

        # PNG with JUMBF/C2PA conflict must fail closed.
        jumbf_origin = fixtures_root / "ChatGPT Image Oct 14, 2026, 05_03_34 PM-3-metadata.png"
        if jumbf_origin.exists():
            with self.subTest(fixture=jumbf_origin.name):
                copy = str(self.root / jumbf_origin.name)
                shutil.copy2(jumbf_origin, copy)
                plan = self.contract(copy, artist_spec, "Replace", "KIMng Artist", consent=True)
                self.assertFalse(plan.blocked, plan)
                with self.assertRaisesRegex(ValueError, "Metadata inspection warning"):
                    execute_approved_image(plan, copy, approved_seal=plan.seal)


if __name__ == "__main__":
    unittest.main()
