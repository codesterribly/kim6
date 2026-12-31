"""Focused regression tests for Image Health decoder warning classification."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_BIN = Path(__file__).resolve().parents[1] / "src" / "bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))

import kim_health_cache as hc
import kim_health_findings as hf
import kim_health_inspection as hi
import kim_health_policy as hp


def _base_row(path: Path, fmt="JPEG"):
    row = hi.inspect_file(str(path))
    row["format"] = fmt
    row["integrity"] = "structural"
    return row


class HealthDecoderWarningTests(unittest.TestCase):
    def _make_jpeg(self, path: Path):
        subprocess.run(
            ["magick", "-size", "32x24", "xc:#336699", str(path)],
            check=True,
        )
        return path

    def test_sanitize_and_recoverable_warning_helpers(self):
        raw = (
            "identify: Invalid SOS parameters for sequential JPEG "
            "`/tmp/magick-abc123XYZ' @ warning/jpeg.c/JPEGWarningHandler/669."
        )
        cleaned = hi._sanitize_decoder_diagnostic(raw, "photo (1).jpg")
        self.assertIn("`photo (1).jpg'", cleaned)
        self.assertNotIn("/tmp/magick-", cleaned)
        self.assertTrue(hi._is_recoverable_decoder_warning(cleaned))

        # Fatal / truncation / corruption / unknown / mixed diagnostics fail closed.
        for bad in (
            "identify: Premature end of JPEG file `/tmp/magick-1' @ warning/jpeg.c/JPEGWarningHandler/669.",
            "identify: Corrupt JPEG data: bad Huffman code `/tmp/magick-1' @ warning/jpeg.c/JPEGWarningHandler/669.",
            "identify: truncated image `/tmp/magick-1' @ warning/jpeg.c/JPEGWarningHandler/669.",
            "identify: Some unknown warning `/tmp/magick-1' @ warning/jpeg.c/JPEGWarningHandler/999.",
            "identify: no decode delegate `/tmp/magick-1' @ error/constitute.c/ReadImage/746.",
            raw + "\nidentify: bad data @ error/jpeg.c/JPEGErrorHandler/352.",
            raw + "\n" + (" " * 1100) + "identify: Premature end of JPEG file `/tmp/magick-1' @ warning/jpeg.c/JPEGWarningHandler/669.",
            "",
        ):
            self.assertFalse(hi._is_recoverable_decoder_warning(bad), bad)
        # Non-JPEG format must not accept the JPEG SOS warning allowlist.
        self.assertFalse(hi._is_recoverable_decoder_warning(raw, "PNG"))

    def test_source_filename_does_not_influence_classification(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = self._make_jpeg(Path(tmp) / "corrupt_truncated_photo.jpg")
            row = _base_row(src)
            fake_proc = subprocess.CompletedProcess(
                args=["magick", "identify"],
                returncode=1,
                stdout=b"JPEG|32|24\n",
                stderr=(
                    b"identify: Invalid SOS parameters for sequential JPEG "
                    b"`/tmp/magick-safe' @ warning/jpeg.c/JPEGWarningHandler/669.\n"
                ),
            )
            with patch("kim_image_encoding.inspect_image_source", return_value=fake_proc):
                row = hi.inspect_decoding(row)
            self.assertEqual(row["decode_status"], "warning")
            self.assertIn("`corrupt_truncated_photo.jpg'", row["decode_findings"])

    def test_fatal_diagnostic_past_1000_chars_stays_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = self._make_jpeg(Path(tmp) / "late_fatal.jpg")
            row = _base_row(src)
            stderr = (
                b"identify: Invalid SOS parameters for sequential JPEG "
                b"`/tmp/magick-a' @ warning/jpeg.c/JPEGWarningHandler/669.\n"
                + (b" " * 1100)
                + b"identify: Premature end of JPEG file `/tmp/magick-a' @ error/jpeg.c/JPEGErrorHandler/352.\n"
            )
            fake_proc = subprocess.CompletedProcess(
                args=["magick", "identify"],
                returncode=1,
                stdout=b"JPEG|32|24\n",
                stderr=stderr,
            )
            with patch("kim_image_encoding.inspect_image_source", return_value=fake_proc):
                row = hi.inspect_decoding(row)
            self.assertEqual(row["decode_status"], "failed")

    def test_genuine_truncated_jpeg_fixture_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            full = self._make_jpeg(Path(tmp) / "full.jpg")
            data = full.read_bytes()
            trunc = Path(tmp) / "truncated.jpg"
            trunc.write_bytes(data[: max(100, len(data) // 2)])
            row = _base_row(trunc)
            row = hi.inspect_decoding(row)
            self.assertEqual(row["decode_status"], "failed")

    def test_clean_jpeg_passes_and_source_is_immutable(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = self._make_jpeg(Path(tmp) / "clean.jpg")
            before = src.read_bytes()
            before_stat = src.stat()

            row = hi.inspect_decoding(_base_row(src))
            self.assertEqual(row["decode_status"], "passed")
            self.assertEqual(row["dimensions"], "32 × 24")
            self.assertEqual(row["frames"], "1")
            self.assertEqual(src.read_bytes(), before)
            self.assertEqual(src.stat().st_mtime_ns, before_stat.st_mtime_ns)

    def test_recoverable_sos_warning_propagates_as_warning_not_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = self._make_jpeg(Path(tmp) / "sos_warn.jpg")
            row = _base_row(src)
            stderr = (
                b"identify: Invalid SOS parameters for sequential JPEG "
                b"`/tmp/magick-temp999' @ warning/jpeg.c/JPEGWarningHandler/669.\n"
            )
            fake_proc = subprocess.CompletedProcess(
                args=["magick", "identify"],
                returncode=1,  # -regard-warnings escalates warnings to exit 1
                stdout=b"JPEG|32|24\n",
                stderr=stderr,
            )
            with patch("kim_image_encoding.inspect_image_source", return_value=fake_proc):
                row = hi.inspect_decoding(row)

            self.assertEqual(row["decode_status"], "warning")
            self.assertIn("`sos_warn.jpg'", row["decode_findings"])
            self.assertNotIn("/tmp/magick-", row["decode_findings"])
            self.assertEqual(row["dimensions"], "32 × 24")
            self.assertEqual(row["frames"], "1")

            checks = hi.named_health_checks(row)
            self.assertEqual(checks["decoding"]["status"], "warning")
            projected = hi.project_image_health(
                row, ("extensions", "integrity", "decoding"), checks=checks
            )
            self.assertEqual(projected, "diagnostic_warning")
            self.assertNotIn(projected, hp.HEALTH_STATUS_GROUPS["failed"])
            self.assertIn(projected, hp.HEALTH_STATUS_GROUPS["warnings"])

            summary = hf.summarize_health_checks(checks)
            self.assertEqual(summary["warnings"], 1)
            self.assertEqual(summary["failed"], 0)

            groups = hf.group_health_findings([{"path": str(src), "checks": checks}])
            self.assertEqual(len(groups), 1)
            self.assertEqual(groups[0]["check"], "decoding")
            self.assertEqual(groups[0]["severity"], "warning")

            # Warning observations must not be cached as clean passes.
            self.assertIsNone(hc.qualified_observation(row))

    def test_genuine_failure_and_truncated_warning_stay_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = self._make_jpeg(Path(tmp) / "damaged.jpg")

            cases = [
                # Real decoder error with exit 1
                (1, b"", b"identify: Not a JPEG file @ error/jpeg.c/JPEGErrorHandler/352.\n"),
                # Truncation warning even when exit code is 0
                (0, b"JPEG|32|24\n", b"identify: Premature end of JPEG file `/tmp/magick-x' @ warning/jpeg.c/JPEGWarningHandler/669.\n"),
                # Recoverable warning text but empty stdout (incomplete decode)
                (1, b"", b"identify: Invalid SOS parameters for sequential JPEG `/tmp/magick-x' @ warning/jpeg.c/JPEGWarningHandler/669.\n"),
                # Fatal returncode > 1 even with warning text and stdout
                (2, b"JPEG|32|24\n", b"identify: Invalid SOS parameters for sequential JPEG `/tmp/magick-x' @ warning/jpeg.c/JPEGWarningHandler/669.\n"),
            ]
            for rc, stdout, stderr in cases:
                with self.subTest(rc=rc, stdout=stdout, stderr=stderr):
                    row = _base_row(src)
                    fake_proc = subprocess.CompletedProcess(
                        args=["magick", "identify"],
                        returncode=rc,
                        stdout=stdout,
                        stderr=stderr,
                    )
                    with patch("kim_image_encoding.inspect_image_source", return_value=fake_proc):
                        row = hi.inspect_decoding(row)
                    self.assertEqual(row["decode_status"], "failed")
                    checks = hi.named_health_checks(row)
                    projected = hi.project_image_health(
                        row, ("extensions", "integrity", "decoding"), checks=checks
                    )
                    self.assertEqual(projected, "decode_failed")
                    self.assertIn(projected, hp.HEALTH_STATUS_GROUPS["failed"])


if __name__ == "__main__":
    unittest.main()
