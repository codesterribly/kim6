"""Focused filesystem tests for the PDF Pages and PDF Extract publisher."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from kim_pdf_pages import PDFError, identity, pdf_stage_workspace, publish_pdf_output, resolve_pdf_destination


class PDFPublicationSafetyTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / 'source.pdf'
        self.source.write_bytes(b'%PDF-approved-input')
        self.source_info = {'path': str(self.source), 'identity': identity(self.source)}
        self.folder = self.root / 'out'
        self.folder.mkdir()
        info = self.folder.stat()
        self.parent_id = (info.st_dev, info.st_ino)
        self.target = self.folder / 'output.png'
        self.progress = Mock()
        self.progress.cancelled.return_value = False

    def test_progress_poll_cannot_replace_validated_stage_before_publication(self):
        with pdf_stage_workspace(self.folder, self.parent_id) as workspace:
            stage = workspace / 'raster.png'
            stage.write_bytes(b'completed raster')
            substitute = workspace / 'substitute'
            substitute.write_bytes(b'unverified raster')

            def poll():
                if substitute.exists():
                    substitute.replace(stage)
                return False

            self.progress.cancelled.side_effect = poll
            with self.assertRaisesRegex(PDFError, 'Staged output changed'):
                publish_pdf_output(stage, self.target, self.parent_id, self.source_info, self.progress)

        self.assertFalse(self.target.exists())

    def test_pdf_source_replacement_during_sync_blocks_publication(self):
        with pdf_stage_workspace(self.folder, self.parent_id) as workspace:
            stage = workspace / 'raster.png'
            stage.write_bytes(b'completed raster')
            replacement = self.root / 'replacement.pdf'
            replacement.write_bytes(b'%PDF-new-source')
            sync = os.fsync

            def replace_source(fd):
                if os.path.samestat(os.fstat(fd), stage.stat()):
                    replacement.replace(self.source)
                return sync(fd)

            with patch.object(os, 'fsync', replace_source):
                with self.assertRaisesRegex(PDFError, 'Source changed'):
                    publish_pdf_output(stage, self.target, self.parent_id, self.source_info, self.progress)

        self.assertFalse(replacement.exists())
        self.assertFalse(self.target.exists())

    def test_pdf_cancel_or_late_collision_leaves_no_new_output(self):
        for interruption in ('cancel', 'collision'):
            with self.subTest(interruption=interruption):
                self.progress.cancelled.return_value = False
                with pdf_stage_workspace(self.folder, self.parent_id) as workspace:
                    stage = workspace / 'raster.png'
                    stage.write_bytes(b'completed raster')
                    sync = os.fsync

                    def interrupt(fd):
                        if os.path.samestat(os.fstat(fd), self.folder.stat()):
                            if interruption == 'cancel':
                                self.progress.cancelled.return_value = True
                            else:
                                self.target.write_bytes(b'contender')
                        return sync(fd)

                    message = 'cancelled' if interruption == 'cancel' else 'collision'
                    with patch.object(os, 'fsync', interrupt):
                        with self.assertRaisesRegex(PDFError, message):
                            publish_pdf_output(
                                stage, self.target, self.parent_id, self.source_info, self.progress,
                            )

                if interruption == 'cancel':
                    self.assertFalse(self.target.exists())
                else:
                    self.assertEqual(self.target.read_bytes(), b'contender')

    def test_resolved_pdf_target_survives_presentation_alias_retarget(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.folder, target_is_directory=True)
        other = self.root / 'elsewhere'
        other.mkdir()
        selected = resolve_pdf_destination(str(alias), self.source) / self.target.name
        sync = os.fsync

        def redirect(fd):
            if os.path.samestat(os.fstat(fd), self.folder.stat()):
                alias.unlink()
                alias.symlink_to(other, target_is_directory=True)
            return sync(fd)

        with pdf_stage_workspace(self.folder, self.parent_id) as workspace:
            stage = workspace / 'raster.png'
            stage.write_bytes(b'completed raster')
            with patch.object(os, 'fsync', redirect):
                publish_pdf_output(stage, selected, self.parent_id, self.source_info, self.progress)

        self.assertEqual(alias.resolve(), other)
        self.assertEqual(selected, self.target)
        self.assertEqual(self.target.read_bytes(), b'completed raster')
        self.assertEqual(list(other.iterdir()), [])
