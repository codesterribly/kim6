"""Preservation contracts for selective structured XMP removal."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from kim_metadata_execution import verify_metadata_scope


@unittest.skipUnless(
    shutil.which("exiftool") and shutil.which("magick"),
    "ExifTool and ImageMagick are required",
)
class StructuredMetadataRemovalTests(unittest.TestCase):

    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory()
        self.addCleanup(self.workspace.cleanup)
        self.root = Path(self.workspace.name)
        self.source = self.root / "source.jpg"
        self.output = self.root / "output.jpg"

        self.command(
            "magick", "-size", "64x48",
            "gradient:", self.source,
        )

    def command(self, *args):
        return subprocess.run(
            list(map(str, args)),
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        ).stdout

    def assign(self, *assignments):
        self.command(
            "exiftool", "-overwrite_original",
            *assignments, self.source,
        )

    def produce(self, *assignments):
        self.output.unlink(missing_ok=True)
        self.command(
            "exiftool", *assignments,
            "-o", self.output, self.source,
        )

    def verify(self, *assignments):
        verify_metadata_scope(
            self.source,
            self.output,
            assignments,
            removal=True,
            encoded_format="JPEG",
        )

    def assert_rejected(self, *assignments):
        with self.assertRaisesRegex(
            ValueError, "Unapproved embedded metadata change"
        ):
            self.verify(*assignments)

    def test_final_xmp_packet_can_disappear(self):
        self.assign(
            "-XMP-iptcExt:AIPromptInformation=Example prompt",
        )
        removal = "-XMP-iptcExt:AIPromptInformation="
        self.produce(removal)
        self.verify(removal)

    def test_final_packet_exception_does_not_authorize_caption_loss(self):
        self.assign(
            "-XMP-iptcExt:AIPromptInformation=Example prompt",
            "-XMP-dc:Description=Preserve this caption",
        )
        removal = "-XMP-iptcExt:AIPromptInformation="
        self.produce(
            removal,
            "-XMP-dc:Description=",
        )
        self.assert_rejected(removal)

    def test_empty_rating_region_can_disappear(self):
        self.assign(
            "-XMP-iptcExt:RatingRegionGPSLatitude=42.5",
            "-XMP-iptcExt:RatingRegionGPSLongitude=3.25",
            "-XMP-dc:Description=Retained caption",
        )
        removals = (
            "-XMP-iptcExt:RatingRegionGPSLatitude=",
            "-XMP-iptcExt:RatingRegionGPSLongitude=",
        )
        self.produce(*removals)
        self.verify(*removals)

    def test_location_text_survives_coordinate_removal(self):
        self.assign(
            "-XMP-iptcExt:LocationShownCity=Example City",
            "-XMP-iptcExt:LocationShownGPSLatitude=42.5",
            "-XMP-iptcExt:LocationShownGPSLongitude=3.25",
        )
        removals = (
            "-XMP-iptcExt:LocationShownGPSLatitude=",
            "-XMP-iptcExt:LocationShownGPSLongitude=",
        )
        self.produce(*removals)
        self.verify(*removals)

        self.produce(
            *removals,
            "-XMP-iptcExt:LocationShownCity=",
        )
        self.assert_rejected(*removals)

        self.produce(
            *removals,
            "-XMP-iptcExt:LocationShownCity=Wrong City",
        )
        self.assert_rejected(*removals)

    def test_unapproved_coordinate_removal_is_rejected(self):
        self.assign(
            "-XMP-iptcExt:LocationShownCity=Example City",
            "-XMP-iptcExt:LocationShownGPSLatitude=42.5",
            "-XMP-iptcExt:LocationShownGPSLongitude=3.25",
        )
        removal = "-XMP-iptcExt:LocationShownGPSLatitude="

        self.produce(removal)
        self.verify(removal)

        self.produce(
            removal,
            "-XMP-iptcExt:LocationShownGPSLongitude=",
        )
        self.assert_rejected(removal)

    def test_unrelated_rating_value_is_preserved(self):
        self.assign(
            "-XMP-xmp:Rating=4",
            "-XMP-iptcExt:RatingRegionGPSLatitude=42.5",
            "-XMP-iptcExt:RatingRegionGPSLongitude=3.25",
        )
        removals = (
            "-XMP-iptcExt:RatingRegionGPSLatitude=",
            "-XMP-iptcExt:RatingRegionGPSLongitude=",
        )

        self.produce(*removals)
        self.verify(*removals)

        for assignment in (
            "-XMP-xmp:Rating=",
            "-XMP-xmp:Rating=1",
        ):
            with self.subTest(assignment=assignment):
                self.produce(*removals, assignment)
                self.assert_rejected(*removals)

    def test_final_structured_xmp_packet_can_disappear(self):
        self.assign(
            "-XMP-iptcExt:RatingRegionGPSLatitude=42.5",
            "-XMP-iptcExt:RatingRegionGPSLongitude=3.25",
        )
        removals = (
            "-XMP-iptcExt:RatingRegionGPSLatitude=",
            "-XMP-iptcExt:RatingRegionGPSLongitude=",
        )
        self.produce(*removals)
        self.verify(*removals)


if __name__ == "__main__":
    unittest.main()
