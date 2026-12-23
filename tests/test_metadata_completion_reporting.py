"""Shared completion reports must present each diagnostic once."""

import unittest

from kim_job import (
    build_batch_result,
    batch_result_details,
    batch_result_report_text,
)
from kim_jpeg_descriptive import (
    CREDENTIAL_DISCLOSURE,
    CREDENTIAL_COMPLETION_NOTICE,
)


class MetadataCompletionReportingTests(unittest.TestCase):

    def report(self):
        return build_batch_result(
            "Write metadata",
            [],
            ["/images/pixel.jpg", "/images/gopro.jpg"],
            [
                {
                    "source": "/images/pixel.jpg",
                    "ok": True,
                    "warning": CREDENTIAL_COMPLETION_NOTICE,
                },
                {
                    "source": "/images/gopro.jpg",
                    "ok": False,
                    "error": "Metadata verification failed",
                },
            ],
        )

    def test_partial_report_contains_each_section_once(self):
        report = self.report()

        text = batch_result_report_text(
            report,
            outputs=("/images/pixel-metadata.jpg",),
        )

        for value in (
            "Failed files (up to first 10)",
            "Additional diagnostics",
            "Saved results retained",
            "Metadata verification failed",
            CREDENTIAL_COMPLETION_NOTICE,
            "1 successfully saved image.",
        ):
            self.assertEqual(text.count(value), 1, value)

        self.assertIn("Succeeded: 1", text)
        self.assertIn("Failed: 1", text)
        self.assertIn("/images/pixel-metadata.jpg", text)
        self.assertNotIn(CREDENTIAL_DISCLOSURE, text)

    def test_details_match_full_report(self):
        report = self.report()
        details = batch_result_details(report)
        full = batch_result_report_text(report)

        self.assertEqual(full.count(details), 1)

    def test_shared_metadata_completion_retains_outputs_and_pending_sources(self):
        from unittest.mock import patch
        from kim_metadata_workflow import finish_metadata_batch

        entries = [
            {"source": "/images/a.jpg", "target": "/images/a-copy.jpg", "status": "change"},
            {"source": "/images/b.jpg", "target": "/images/b-copy.jpg", "status": "change"},
            {"source": "/images/c.jpg", "target": "/images/c-copy.jpg", "status": "change"},
            {"source": "/images/d.jpg", "target": "/images/d-copy.jpg", "status": "change"},
        ]
        results = [
            {"source": "/images/a.jpg", "output": "/images/a-copy.jpg", "ok": True,
             "warning": CREDENTIAL_COMPLETION_NOTICE},
            {"source": "/images/b.jpg", "ok": False, "error": "Verification failed"},
            {"source": "/images/c.jpg", "ok": False, "cancelled": True},
        ]
        excluded = [{"source": "/images/blocked.jpg", "status": "error", "error": "Blocked"}]
        from tempfile import TemporaryDirectory
        from pathlib import Path
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        output = str(Path(directory.name) / "a-copy.jpg")
        Path(output).touch()
        entries[0]["target"] = results[0]["output"] = output
        with patch("kim_job.present_batch_completion") as present:
            report = finish_metadata_batch(
                "Write metadata", {"entries": entries}, excluded,
                results, None, True,
            )
        self.assertEqual([report[key] for key in
                          ("succeeded", "failed", "cancelled", "unprocessed", "excluded")],
                         [1, 1, 1, 1, 1])
        self.assertTrue(report["stopped"])
        self.assertEqual(list(present.call_args.kwargs["outputs"]), [output])
        self.assertIn(CREDENTIAL_COMPLETION_NOTICE, str(report["groups"]["diagnostic"]))

    def test_review_and_completion_use_correct_tense(self):
        self.assertIn("will be removed", CREDENTIAL_DISCLOSURE)
        self.assertIn("were removed", CREDENTIAL_COMPLETION_NOTICE)


if __name__ == "__main__":
    unittest.main()
