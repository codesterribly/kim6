"""Focused F09 regression tests for XMP language alternatives and compliance auditing."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from kim_metadata_editor import Draft, FIELD_SPECS
from kim_metadata_execution import verify_metadata_scope
from kim_metadata_execution_plan import (
    _snapshot, build_execution_contract, execute_approved_image,
)
from kim_metadata_profiles import (
    CompiledProfile, FAIL, MISSING, PASS,
    metadata_profile_audit, validate_metadata_profile,
)
from kim_metadata_reader import read_metadata
from kim_metadata_sources import (
    SOURCE_PRIORITY_DEFAULT, TargetIdentity, metadata_representations,
)


@unittest.skipUnless(
    shutil.which("magick") and shutil.which("exiftool"),
    "ImageMagick and ExifTool are required",
)
class F09LanguageAndComplianceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.title_spec = next(s for s in FIELD_SPECS if s.key == "title")

    def make_image(self, name, coder="JPEG"):
        path = self.root / name
        subprocess.run(
            ["magick", "-size", "24x16", "gradient:red-blue", f"{coder}:{path}"],
            check=True, capture_output=True, timeout=15,
        )
        return str(path)

    def seed(self, path, *assignments):
        subprocess.run(
            ["exiftool", "-overwrite_original", *assignments, "--", path],
            check=True, capture_output=True, timeout=15,
        )

    def lang_map(self, path, spec):
        record = read_metadata([str(path)])[str(path)]
        return {
            rep.language: rep.value
            for rep in metadata_representations(record, spec)
            if rep.source == "Embedded XMP"
        }

    def test_named_language_update_add_clear_preserve_others(self):
        for name, coder in (("lang.jpg", "JPEG"), ("lang.png", "PNG24")):
            with self.subTest(container=coder):
                src = self.make_image(name, coder)
                self.seed(
                    src,
                    "-XMP-dc:Title-x-default=Default Title",
                    "-XMP-dc:Title-fr=Titre FR",
                    "-IFD0:Artist=Keep Artist",
                )
                before_snapshot = _snapshot(src)
                records = read_metadata([src])
                reps = metadata_representations(records[src], self.title_spec)

                # 1. Update existing named language (fr) without touching x-default.
                fr_rep = next(r for r in reps if r.language == "fr")
                plan = build_execution_contract(
                    [src], records,
                    {src: {"title": Draft("Replace", "Nouveau FR", fr_rep.target)}},
                    (), (), {}, SOURCE_PRIORITY_DEFAULT,
                )
                self.assertFalse(plan.blocked, plan)
                execute_approved_image(plan, src, approved_seal=plan.seal)
                self.assertEqual(before_snapshot, _snapshot(src))
                out = plan.images[0].output.path
                self.assertEqual(
                    self.lang_map(out, self.title_spec),
                    {"x-default": "Default Title", "fr": "Nouveau FR"},
                )

                # 2. Missing explicit language requires authorization.
                de_target = TargetIdentity("Embedded XMP", src, "XMP-dc:Title", "de", (), True)
                blocked = build_execution_contract(
                    [src], records,
                    {src: {"title": Draft("Replace", "Titel DE", de_target, authorize_new_target=False)}},
                    (), (), {}, SOURCE_PRIORITY_DEFAULT,
                )
                self.assertTrue(blocked.blocked)
                self.assertIn("authorization", blocked.images[0].changes[0].reason)

                # 3. Create new explicit named language (de) with consent.
                plan_de = build_execution_contract(
                    [src], records,
                    {src: {"title": Draft("Replace", "Titel DE", de_target, authorize_new_target=True)}},
                    (), (), {}, SOURCE_PRIORITY_DEFAULT,
                )
                self.assertFalse(plan_de.blocked, plan_de)
                execute_approved_image(plan_de, src, approved_seal=plan_de.seal)
                self.assertEqual(before_snapshot, _snapshot(src))
                out_de = plan_de.images[0].output.path
                self.assertEqual(
                    self.lang_map(out_de, self.title_spec),
                    {"x-default": "Default Title", "fr": "Titre FR", "de": "Titel DE"},
                )

                # 4. Clear named language (fr) while preserving x-default.
                plan_clr = build_execution_contract(
                    [src], records,
                    {src: {"title": Draft("Clear", "", fr_rep.target)}},
                    (), (), {}, SOURCE_PRIORITY_DEFAULT,
                )
                self.assertFalse(plan_clr.blocked, plan_clr)
                execute_approved_image(plan_clr, src, approved_seal=plan_clr.seal)
                self.assertEqual(before_snapshot, _snapshot(src))
                out_clr = plan_clr.images[0].output.path
                self.assertEqual(
                    self.lang_map(out_clr, self.title_spec),
                    {"x-default": "Default Title"},
                )

    def test_first_named_language_does_not_redirect_to_x_default(self):
        src = self.make_image("empty.jpg", "JPEG")
        records = read_metadata([src])
        target = TargetIdentity("Embedded XMP", src, "XMP-dc:Title", "en-US", (), True)
        plan = build_execution_contract(
            [src], records,
            {src: {"title": Draft("Replace", "US Title", target, authorize_new_target=True)}},
            (), (), {}, SOURCE_PRIORITY_DEFAULT,
        )
        self.assertFalse(plan.blocked, plan)
        execute_approved_image(plan, src, approved_seal=plan.seal)
        out = plan.images[0].output.path
        self.assertEqual(self.lang_map(out, self.title_spec), {"en-US": "US Title"})

    def test_validator_rejects_unauthorized_other_language_change(self):
        src = Path(self.make_image("guard.jpg", "JPEG"))
        self.seed(
            str(src),
            "-XMP-dc:Title-x-default=Default Title",
            "-XMP-dc:Title-fr=Titre FR",
        )
        tampered = self.root / "guard_tampered.jpg"
        shutil.copy2(src, tampered)
        self.seed(
            str(tampered),
            "-XMP-dc:Title-fr=Nouveau FR",
            "-XMP-dc:Title-x-default=Hijacked",
        )
        with self.assertRaisesRegex(ValueError, "Unapproved embedded metadata change"):
            verify_metadata_scope(
                src, tampered, [("XMP-dc:Title-fr", "Nouveau FR")], encoded_format="JPEG",
            )

    def test_compliance_audit_explicit_language_and_exact_exif(self):
        src = self.make_image("audit.jpg", "JPEG")
        self.seed(
            src,
            "-XMP-dc:Title-x-default=Default Title",
            "-XMP-dc:Title-fr=Titre FR",
            "-IFD0:Artist=Jane Doe",
        )
        before = _snapshot(src)
        record = read_metadata([src])[src]
        profile = validate_metadata_profile({
            "name": "Delivery check",
            "description": "Explicit exact-source and language checks.",
            "fields": [
                {"selector": "IFD0:Artist", "value": "Jane Doe"},
                {"selector": "XMP-dc:Title-x-default", "value": "Default Title"},
                {"selector": "XMP-dc:Title-fr", "value": "Titre FR"},
                {"selector": "XMP-dc:Title-de", "value": "Titel DE"},
                {"selector": "IFD0:Copyright", "value": "Wrong"},
            ],
        })
        compiled = CompiledProfile(metadata_profile_audit(profile, "Check fields and values"))
        result = compiled.evaluate(record)
        statuses = {finding.rule: finding.status for finding in result.findings}
        self.assertEqual(statuses, {
            "IFD0:Artist": PASS,
            "XMP-dc:Title-x-default": PASS,
            "XMP-dc:Title-fr": PASS,
            "XMP-dc:Title-de": MISSING,
            "IFD0:Copyright": MISSING,
        })

        # Mismatched expected value fails.
        mismatch = validate_metadata_profile({
            "name": "Mismatch",
            "description": "",
            "fields": [{"selector": "XMP-dc:Title-x-default", "value": "Other Title"}],
        })
        mismatch_result = CompiledProfile(
            metadata_profile_audit(mismatch, "Check fields and values")
        ).evaluate(record)
        self.assertEqual(mismatch_result.findings[0].status, FAIL)

        # Compliance auditing never modifies the source.
        self.assertEqual(before, _snapshot(src))


if __name__ == "__main__":
    unittest.main()
