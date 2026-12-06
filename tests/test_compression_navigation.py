"""Drive native Compress settings and review through the installed dispatcher contract."""
import inspect
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from support import Workspace


def is_publication_encode(call):
    if call['tool'] != 'magick':
        return False
    path = Path(call['argv'][-1].partition(':')[2])
    preview = (path.name == 'encoded' and path.parent.name.startswith('render-')
               and path.parent.parent.name == 'compress-previews')
    return not preview


def drive_compression_dialogs():
    """Test-only Qt event driver installed as sitecustomize in an isolated runtime."""
    import json
    import os
    from pathlib import Path
    import sys
    import traceback

    leaf = Path(sys.argv[0]).name
    if leaf != 'kim_compress.py':
        return

    from kim_photo_selection import ImageCanvas
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import (
        QDialog, QFileDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QRadioButton, QTableWidget,
    )

    config = Path(os.environ['KIMNG_TEST_COMPRESS_DIALOGS'])
    scenario = json.loads(config.read_text())
    events = config.with_suffix('.jsonl')
    original_exec = QDialog.exec
    names = ('jpeg_quality', 'webp_quality', 'avif_quality', 'png', 'progressive', 'optimize')

    def record(value):
        with events.open('a') as stream:
            print(json.dumps(value), file=stream)

    def drive(dialog):
        if type(dialog).__name__ not in ('ActionDialog', 'CompressionReview'):
            return original_exec(dialog)
        settings = type(dialog).__name__ == 'ActionDialog'

        def button(label):
            return next(widget for widget in dialog.findChildren(QPushButton)
                        if widget.text().replace('&', '').casefold().rstrip('….') == label
                        and widget.isVisible())

        def operate():
            try:
                screens = ([json.loads(line) for line in events.read_text().splitlines()]
                           if events.exists() else [])
                step = scenario['steps'][len(screens)]
                assert settings == (step == 'settings'), (leaf, step)
                if settings and not button('review changes').isEnabled():
                    QTimer.singleShot(15, operate)
                    return

                needs_preview = step in ('create', 'apply changes') or (
                    step == 'back' and len(scenario['steps']) == 4
                )
                if not settings and needs_preview:
                    canvases = dialog.findChildren(ImageCanvas)
                    table = dialog.findChild(QTableWidget)

                    if table is not None:
                        for row in range(table.rowCount()):
                            item = table.item(row, 2)

                            if (
                                item is not None
                                and item.text() == 'Blocked'
                            ):
                                raise AssertionError(
                                    'Review preview blocked: '
                                    + item.toolTip()
                                )

                    worker = getattr(
                        dialog, 'preview_worker', None
                    )

                    preview_ready = bool(canvases) and all(
                        not canvas.image.isNull()
                        for canvas in canvases
                    )

                    if (
                        not button('apply changes').isEnabled()
                        or not preview_ready
                    ):
                        if worker is None:
                            messages = [
                                getattr(canvas, 'message', '')
                                for canvas in canvases
                            ]

                            raise AssertionError(
                                'Preview incomplete without active worker: '
                                + repr(messages)
                            )

                        QTimer.singleShot(15, operate)
                        return
                calls = config.with_name('calls.jsonl').read_text().splitlines()
                assert not any(is_publication_encode(json.loads(line)) for line in calls)
                table = dialog.findChild(QTableWidget)
                rows = [[table.item(row, col).text() for col in range(table.columnCount())]
                        for row in range(table.rowCount())]
                if settings:
                    fields = [dialog.fields[name] for name in names]
                    if not screens:
                        for widget, value in zip(fields[:4], scenario['settings'][:4]):
                            widget.setValue(value)
                        scan = 'Plane' if scenario['settings'][4] else 'None'
                        scan_index = fields[4].findData(scan)
                        assert scan_index >= 0, scan
                        fields[4].setCurrentIndex(scan_index)
                        fields[5].setChecked(scenario['settings'][5])
                    values = [widget.value() for widget in fields[:4]]
                    scan = fields[4].currentData()
                    assert scan in ('Plane', 'None'), scan
                    values += [scan == 'Plane', fields[5].isChecked()]
                    review, cancel = button('review changes'), button('cancel')
                    record({
                        'step': step, 'files': [row[0] for row in rows], 'values': values,
                        'tabs': [dialog.compression_type.tabText(index)
                                 for index in range(dialog.compression_type.count())],
                        'review': review.text().replace('&', ''),
                        'icons': not review.icon().isNull() and not cancel.icon().isNull(),
                    })
                    button('review changes').click()
                else:
                    radios = dialog.findChildren(QRadioButton)
                    policy = next(widget.text() for widget in radios if widget.isChecked())
                    overwrite_radio = next(widget for widget in radios if widget.text().startswith('Overwrite'))
                    destination = dialog.findChild(QLineEdit)
                    back, apply, cancel = button('back'), button('apply changes'), button('cancel')
                    change = button('change destination') if policy.startswith('Create') else None
                    record({
                        'step': step, 'rows': rows, 'policy': policy.split()[0],
                        'overwrite_visible': not overwrite_radio.isHidden(),
                        'overwrite_enabled': overwrite_radio.isEnabled(),
                        'overwrite_tooltip': overwrite_radio.toolTip(),
                        'columns': [table.horizontalHeaderItem(index).text()
                                    for index in range(table.columnCount())],
                        'labels': [label.text() for label in dialog.findChildren(QLabel)],
                        'path': destination.text() if destination else '',
                        'placeholder': destination.placeholderText() if destination else '',
                        'apply': apply.text().replace('&', ''),
                        'change': change.text().replace('&', '') if change else '',
                        'icons': all(not widget.icon().isNull() for widget in (back, apply, cancel)),
                        'back_on_left': back.geometry().left() < apply.parentWidget().geometry().left(),
                        'height': dialog.height(),
                        'preview_height': max(canvas.height() for canvas in dialog.findChildren(ImageCanvas)),
                        'preview_ready': all(not canvas.image.isNull() for canvas in dialog.findChildren(ImageCanvas)),
                    })
                    if step == 'directory':
                        chooser = QFileDialog.getExistingDirectory
                        try:
                            QFileDialog.getExistingDirectory = lambda *args: scenario['directory']
                            button('change destination').click()
                            QTimer.singleShot(0, operate)
                        finally:
                            QFileDialog.getExistingDirectory = chooser
                    elif step in ('overwrite', 'create'):
                        if step == 'create':
                            warning = QMessageBox.warning
                            confirmations = []

                            def decline(*args):
                                confirmations.append(args[1])
                                return QMessageBox.Cancel

                            try:
                                QMessageBox.warning = decline
                                button('apply changes').click()
                                assert confirmations == ['Confirm overwriting originals']
                                assert dialog.isVisible(), 'Declining overwrite closed the review'
                            finally:
                                QMessageBox.warning = warning
                        next(widget for widget in dialog.findChildren(QRadioButton)
                             if widget.text().casefold().startswith(step)).click()
                    elif step == 'apply without previews':
                        assert apply.isEnabled()
                        apply.click()
                    else:
                        button(step).click()
            except Exception:
                record({'error': traceback.format_exc()})
                dialog.reject()

        timer = QTimer(dialog)
        timer.setSingleShot(True)
        timer.timeout.connect(dialog.reject)
        timer.start(6000)
        QTimer.singleShot(0, operate)
        return original_exec(dialog)

    QDialog.exec = drive


class CompressionNavigationTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Workspace()
        self.addCleanup(self.workspace.close)
        for tool in ('exiftool', 'identify'):
            executable = shutil.which(tool)
            if executable is None:
                self.skipTest(f'{tool} is required for protected Compression inspection')
            path = self.workspace.bin / tool
            path.unlink()
            path.symlink_to(executable)
        self.workspace.env.update({
            'KIM_POLICY': 'create',
            'PYTHONPATH': str(self.workspace.control),
            'QT_QPA_PLATFORMTHEME': 'none',
            'QT_STYLE_OVERRIDE': 'Fusion',
            'QT_ACCESSIBILITY': '0',
        })
        self.workspace.subprocess_timeout = 35
        self.config = self.workspace.control / 'compress-dialogs.json'
        self.workspace.env['KIMNG_TEST_COMPRESS_DIALOGS'] = str(self.config)
        (self.workspace.control / 'sitecustomize.py').write_text(
            'from pathlib import Path\n'
            + inspect.getsource(is_publication_encode)
            + inspect.getsource(drive_compression_dialogs) + '\ndrive_compression_dialogs()\n'
        )
        self.sources = [self.workspace.jpeg('input/photo 雪.jpg')]
        self.settings = [47, 61, 68, 2, False, True]

    def run_cycle(self, steps, directory=''):
        self.config.write_text(json.dumps({
            'steps': steps, 'settings': self.settings, 'directory': str(directory),
        }))
        before = {source: self.workspace.observe(source) for source in self.sources}
        result = self.workspace.python_action("kim_compress.py", '--custom', '--', *self.sources)
        events = self.config.with_suffix('.jsonl')
        screens = [json.loads(line) for line in events.read_text().splitlines()] if events.exists() else []
        self.assertFalse([screen['error'] for screen in screens if 'error' in screen], screens)
        self.assertEqual([screen['step'] for screen in screens], steps, result.stderr)
        for screen in screens:
            if screen['step'] == 'settings':
                self.assertEqual(screen['values'], self.settings)
                self.assertEqual(screen['files'], [source.name for source in self.sources])
        self.assertEqual({source: self.workspace.observe(source) for source in self.sources}, before)
        return result, screens

    def test_back_restores_all_format_settings_and_review_destination_and_policy(self):
        self.sources.extend([
            self.workspace.png('other/graphic.png'),
            self.workspace.png('input/second.png'),
        ])
        magick = shutil.which('magick')
        if magick is None:
            self.skipTest('ImageMagick is required for the mixed-format fixtures')
        for leaf in ('graphic.webp', 'graphic.avif'):
            path = self.workspace.path(f'other/{leaf}')
            subprocess.run([magick, '-size', '12x8', 'gradient:blue-red', str(path)],
                           capture_output=True, check=True, timeout=10)
            self.sources.append(path)
        directory = self.workspace.path('export')
        directory.mkdir()
        result, screens = self.run_cycle(
            ['settings', 'directory', 'back', 'settings', 'cancel'],
            directory,
        )

        self.assertEqual([screen['policy'] for screen in screens if 'policy' in screen],
                         ['Create', 'Create', 'Create'])
        for review_screen in (screens[1], screens[2], screens[4]):
            self.assertTrue(review_screen['overwrite_visible'])
            self.assertFalse(review_screen['overwrite_enabled'])
            self.assertEqual(
                review_screen['overwrite_tooltip'],
                'Temporarily unavailable pending safe overwrite publication support.',
            )
        self.assertEqual(screens[2]['path'], str(directory))
        self.assertEqual(
            [row[:2] for row in screens[2]['rows']],
            [row[:2] for row in screens[4]['rows']],
        )
        self.assertEqual(screens[4]['path'], str(directory))
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(map(is_publication_encode, result.calls)))
        self.assertFalse(result.outputs)
        heading = screens[0]
        self.assertEqual(heading['tabs'], [
            'JPEG (1 image)', 'PNG (2 images)', 'WebP (1 image)', 'AVIF (1 image)',
        ])
        self.assertEqual(heading['review'], 'Review Changes')
        self.assertTrue(heading['icons'])
        self.assertIn('5 eligible images', screens[1]['labels'])
        self.assertEqual(screens[1]['columns'], ['Original', 'Planned', 'Status'])
        self.assertEqual(screens[1]['change'], 'Change Destination…')
        self.assertEqual(screens[1]['apply'], 'Apply Changes')
        self.assertIn('Destination: Beside each source', screens[1]['labels'])
        self.assertEqual(screens[1]['path'], '')
        self.assertEqual(screens[1]['placeholder'], '')
        self.assertEqual(screens[2]['path'], str(directory))
        self.assertTrue(all(screen['icons'] and screen['back_on_left']
                            for screen in screens if 'back_on_left' in screen))

    def test_only_apply_in_a_fresh_review_authorizes_compression(self):
        self.workspace.use_real_compression()
        result, screens = self.run_cycle(['settings', 'back', 'settings', 'apply changes'])
        self.assertIn('1 eligible image', screens[1]['labels'])
        self.assertLess(screens[1]['height'] - screens[1]['preview_height'], 410)
        self.assertTrue(screens[1]['preview_ready'])
        self.assertTrue(screens[-1]['preview_ready'])
        [preview] = [call for call in result.calls
                     if call['tool'] == 'magick' and not is_publication_encode(call)]
        self.assertEqual(preview['argv'][preview['argv'].index('-quality') + 1], '47')
        self.assertIn('None', preview['argv'])
        self.assertIn('jpeg:optimize-coding=true', preview['argv'])
        self.assertFalse(list(self.workspace.root.rglob('compress-previews')))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(set(result.outputs), {'input/photo 雪_compressed.jpg'})
        # Artifact reuse avoids a duplicate encode when the verified preview artifact matches.
        self.assertFalse([call for call in result.calls if is_publication_encode(call)])


    def test_unviewed_images_can_be_approved_and_encoded(self):
        self.workspace.use_real_compression()

        self.sources.extend([
            self.workspace.jpeg('input/second.jpg'),
            self.workspace.jpeg('input/third.jpg'),
        ])

        result, screens = self.run_cycle([
            'settings', 'apply without previews',
        ])

        self.assertEqual(
            result.returncode, 0, result.stderr
        )

        self.assertEqual(
            set(result.outputs),
            {
                'input/photo 雪_compressed.jpg',
                'input/second_compressed.jpg',
                'input/third_compressed.jpg',
            },
        )

        encodes = [
            call for call in result.calls
            if call['tool'] == 'magick'
        ]

        # At most one selected preview may be generated
        # before approval. Unviewed images are encoded
        # only during authorized execution.
        preview_encodes = [
            call for call in encodes
            if not is_publication_encode(call)
        ]

        self.assertLessEqual(len(preview_encodes), 1)

        publication_encodes = [
            call for call in encodes
            if is_publication_encode(call)
        ]

        self.assertGreaterEqual(
            len(publication_encodes), 2
        )
