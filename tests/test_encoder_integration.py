"""Native Compress and schema-4 Recipe encoder contracts."""
from pathlib import Path
import tempfile
import unittest

import kim_compress_core as core
import kim_image_encoding as enc
import kim_recipe_core as recipes
from kim_compress_artifact import CompressionOptions
from kim_preview import build_compression_plan
from kim_process import source_token
from test_png_encoder_depth import magick, pixels
from test_recipes import recipe
from test_tiff_encoder_controls import snapshot


class Integration(unittest.TestCase):
    base = ['85', '100', '85', '6', 'Plane', 'false']

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_options(self):
        original = CompressionOptions.from_args(*self.base)
        self.assertEqual(original.flags('WEBP'), ['-quality', '100'])
        explicit = CompressionOptions.from_args(*self.base, 'lossy', 'lossless', '90', '3')
        self.assertNotEqual(original.encoding_key('WEBP'), explicit.encoding_key('WEBP'))
        self.assertEqual(original.encoding_key('JPEG'), explicit.encoding_key('JPEG'))
        for bad in [('lossy', 'lossy', '100', '3'), ('bad', 'auto', '90', '3'),
                    ('lossy', 'lossless', '90', '10')]:
            with self.assertRaises(ValueError):
                CompressionOptions.from_args(*self.base, *bad)

    def plan(self, paths, *extra):
        return build_compression_plan(
            'create', str(self.root), 'small', 'suffix', self.base + list(extra),
            list(map(str, paths)), check_eligibility=True)

    def rgba(self, depth='8'):
        source = self.root / 'alpha.png'
        magick('-size', '61x37', 'gradient:#ff006611-#1144eeff', '-depth', depth,
               '-profile', enc.find_srgb_profile(), '-define', 'png:bit-depth=' + depth, source)
        return source

    def test_webp_publication(self):
        webp = self.root / 'input.webp'
        magick(self.rgba(), '-define', 'webp:lossless=true', webp)
        before = snapshot(webp)
        for mode in ('lossless', 'lossy'):
            plan = self.plan([webp], mode, 'auto', '90', '3')
            batch = core.execute_compression(plan)
            self.assertEqual(batch.ok, 1, batch.results)
            target = Path(batch.results[0].target)
            enc.verify_still_container(target, source_token(target.stat()), 'WEBP', webp_mode=mode)
            stride = slice(None) if mode == 'lossless' else slice(3, None, 4)
            self.assertEqual(pixels(webp, '8')[stride], pixels(target, '8')[stride])
            self.assertEqual(snapshot(webp), before)

    def jxl(self):
        path = self.root / 'original.jxl'
        source = self.rgba('16')
        enc.encode_verified_conversion(source, path, coder='JXL',
            expected_identity=source_token(source.stat()), expected_dimensions=(61, 37))
        return path

    def test_mixed_jxl(self):
        source = self.jxl()
        before = snapshot(source)
        for mode in ('auto', 'lossless', 'lossy'):
            plan = self.plan([source, self.root / 'alpha.png'], 'auto', mode, '76', '4')
            self.assertTrue(all(e['status'] == 'change' for e in plan['entries']), plan)
            batch = core.execute_compression(plan)
            self.assertEqual(batch.ok, 2, batch.results)
            target = Path(plan['entries'][0]['target'])
            self.assertEqual(enc.inspect_reference_jxl(target, 30), (61, 37, 16, 'RGB+Alpha'))
            a, b = self.decoded(source), self.decoded(target)
            if mode == 'lossy':
                self.assertNotEqual(a, b)
                self.assertEqual(a[6::8], b[6::8])
                self.assertEqual(a[7::8], b[7::8])
            else:
                self.assertEqual(a, b)
            self.assertEqual(snapshot(source), before)

    def decoded(self, source, depth='16'):
        raster = self.root / (source.stem + '.decoded.png')
        enc.decode_reference_jxl(source, source_token(source.stat()), raster, 60)
        return pixels(raster, depth)

    def test_preview(self):
        from kim_compress_preview import PreviewCache
        source = self.jxl()
        before = snapshot(source)
        cache = PreviewCache(self.root / 'preview')
        pair, size = cache.pair_info(source, source_token(source.stat()),
                                     CompressionOptions.from_args(*self.base))
        self.assertGreater(size, 0)
        self.assertTrue(all(Path(p).exists() for p in pair))
        self.assertEqual(snapshot(source), before)

    def run_recipe(self, source, steps, suffix):
        before = snapshot(source)
        result = recipes.execute(recipe(steps + [
            {'op': 'file.rename_output', 'pattern': '{stem}_' + suffix}]), [source])[0]
        self.assertTrue(result['ok'], result)
        self.assertEqual(snapshot(source), before)
        return Path(result['output'])

    def compress(self, **options):
        return dict(op='image.compress', preset='custom', quality=100, png_level=6,
                    jpeg_progressive=False, jpeg_optimize=False, **options)

    def test_webp_recipe(self):
        source = self.rgba()
        for mode in ('lossless', 'lossy'):
            step = dict(op='image.convert', format='webp', quality=100, webp_mode=mode)
            target = self.run_recipe(source, [step], mode)
            second = self.run_recipe(target, [self.compress(webp_mode=mode)], 'second')
            for output in (target, second):
                enc.verify_still_container(output, source_token(output.stat()), 'WEBP', webp_mode=mode)
                self.assertEqual(pixels(output, '8')[3::4], pixels(source, '8')[3::4])
                if mode == 'lossless':
                    self.assertEqual(pixels(output, '8'), pixels(source, '8'))
        legacy = self.run_recipe(source, [dict(op='image.convert', format='webp', quality=100)], 'old')
        enc.verify_still_container(legacy, source_token(legacy.stat()), 'WEBP', webp_mode='lossless')

    def test_jxl_recipe(self):
        source = self.rgba('16')
        steps = [dict(op='image.resize_exact', width=31, height=23),
                 dict(op='image.convert', format='jxl', quality=75, jxl_mode='lossless', jxl_effort=2)]
        target = self.run_recipe(source, steps, 'resized')
        self.assertEqual(enc.inspect_reference_jxl(target, 30), (31, 23, 16, 'RGB+Alpha'))
        self.assertEqual(enc.inspect_protected_icc(target, source_token(target.stat())),
                         enc.inspect_protected_icc(source, source_token(source.stat())))
        compression = self.compress(jxl_mode='lossy', jxl_effort=1)
        compression['quality'] = 76
        lossy = self.run_recipe(target, [compression], 'lossy')
        a, b = self.decoded(target), self.decoded(lossy)
        self.assertNotEqual(a, b)
        self.assertEqual(a[6::8], b[6::8])
        self.assertEqual(a[7::8], b[7::8])

    def test_direct_and_transformed_jpeg(self):
        import subprocess
        from test_tiff_encoder_controls import protected_bytes
        source = self.root / 'camera.jpg'
        magick('-size', '51x37', 'gradient:red-blue', source)
        step = dict(op='image.convert', format='jxl', quality=90, jxl_mode='lossless')
        target = self.run_recipe(source, [step], 'direct')
        restored = self.root / 'rebuilt.jpg'
        subprocess.run(['djxl', str(target), str(restored)], capture_output=True, check=True)
        self.assertEqual(protected_bytes(source), protected_bytes(restored))
        rotated = self.run_recipe(source, [dict(op='image.rotate', degrees=90), step], 'rotated')
        self.assertEqual(enc.inspect_reference_jxl(rotated, 30)[:3], (37, 51, 8))
        self.assertFalse(enc._inspect_reference_jxl_info(rotated, 30).has_jbrd)

    def test_recipe_controls(self):
        import os
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication
        from test_recipe_editor_params import make_editor_dialog, close_editor, settle_editor
        app = QApplication.instance() or QApplication([])
        with patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.root)}):
            dialog = make_editor_dialog(files=[str(self.rgba())])
            try:
                w = dialog.widget
                settle_editor(w)
                w.new()
                w.add_step('image.convert')
                def select(key, value):
                    widget = w.parameter_widgets[key]
                    widget.setCurrentIndex(widget.findData(value))
                def visible(key):
                    return w.form.isRowVisible(w.field_row_widgets.get(key, w.parameter_widgets[key]))
                select('format', 'jxl')
                self.assertFalse(visible('webp_mode'))
                select('jxl_mode', 'lossless')
                self.assertTrue(visible('jxl_effort'))
                self.assertFalse(visible('quality'))
                select('jxl_mode', 'lossy')
                self.assertTrue(visible('quality'))
                select('format', 'webp')
                select('webp_mode', 'lossless')
                self.assertFalse(visible('quality'))
                self.assertFalse(visible('jxl_mode'))
                select('format', 'jxl')
                self.assertEqual(w.parameter_widgets['jxl_mode'].currentData(), 'lossy')
            finally:
                close_editor(dialog)

    def test_overlay_and_parameter_binding(self):
        import kim_recipe_params as params
        from kim_image_ops import OVERLAY_DEFAULTS
        overlay = dict(OVERLAY_DEFAULTS, op='image.overlay', value='Test', size=12.0)
        step = dict(op='image.convert', format='jxl', quality=85, jxl_mode='lossless',
                    jxl_effort=3, bindings={'jxl_effort': 'effort', 'jxl_mode': 'mode'})
        authored = recipe([overlay, step])
        authored['parameters'] = [
            dict(id='effort', label='Effort', type='integer', minimum=1, maximum=9, default=3),
            dict(id='mode', label='Encoding', type='choice', default='lossless',
                 choices=[dict(value=v, label=v.capitalize()) for v in ('lossless', 'lossy')])]
        resolved = params.resolve_recipe(authored, {'effort': 2, 'mode': 'lossless'})
        self.assertEqual(resolved['steps'][1]['jxl_effort'], 2)
        source = self.root / 'overlay.png'
        magick('-size', '211x101', 'gradient:red-blue', 'PNG24:' + str(source))
        output = self.run_recipe(source, resolved['steps'], 'marked')
        self.assertNotEqual(self.decoded(output, '8'), pixels(source, '8'))
        self.assertEqual(enc.inspect_reference_jxl(output, 30)[:3], (211, 101, 8))

    def test_approval_change_and_bounds(self):
        step = dict(op='image.convert', format='jxl', quality=80, jxl_mode='lossy', jxl_effort=3)
        for changes in (dict(quality=100), dict(jxl_effort=0), dict(jxl_effort=10), dict(jxl_mode='other')):
            with self.assertRaises(recipes.RecipeError):
                recipes.validate(recipe([step | changes]))
        source = self.rgba()
        definition = recipe([step])
        approved = recipes.approve_rows(definition, [source], recipes.preview(definition, [source]))
        step['jxl_effort'] = 4
        result = recipes.execute(definition, [source], approved_plan=approved)[0]
        self.assertFalse(result['ok'])
        self.assertFalse(Path(approved[0].output).exists())

    def test_custom_compression_dialog(self):
        import time
        from PySide6.QtWidgets import QApplication
        from kim_action_dialog import ActionDialog
        app = QApplication.instance() or QApplication([])
        jxl = self.jxl()
        webp = self.root / 'original.webp'
        magick(self.root / 'alpha.png', webp)
        files = [str(webp), str(jxl)]
        dialog = ActionDialog('compress', files=files, preset='custom')
        try:
            dialog.show()
            deadline = time.monotonic() + 15
            while dialog.worker and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(.01)
            self.assertIsNone(dialog.worker)
            self.assertEqual(set(dialog.compress_eligible), set(files))
            fields = dialog.fields
            tabs = dialog.compression_type
            for coder in ('WEBP', 'JXL', 'WEBP'):
                tabs.setCurrentIndex(tabs.findData(coder))
                mode = fields[coder.lower() + '_mode']
                layout = dialog.compression_stack.currentWidget().layout()
                for value in ('lossless', 'lossy'):
                    mode.setCurrentIndex(mode.findData(value))
                    dialog.refresh()
                    self.assertEqual(layout.isRowVisible(fields[coder.lower() + '_quality']), value == 'lossy')
            self.assertEqual(dialog.values[7:9], ['lossy', 'lossy'])
        finally:
            dialog.reject()
            dialog.deleteLater()
            app.processEvents()

    def test_jxl_portable_metadata(self):
        import subprocess
        from test_tiff_encoder_controls import protected_bytes
        source = self.jxl()
        subprocess.run(['exiftool', '-overwrite_original', '-EXIF:Artist=KIMng',
                        '-XMP-dc:Title=Proof', str(source)], check=True, capture_output=True)
        before = snapshot(source)
        plan = self.plan([source])
        self.assertEqual(plan['entries'][0]['status'], 'change', plan['entries'][0]['note'])
        batch = core.execute_compression(plan)
        self.assertEqual(batch.ok, 1, batch.results)
        for tag in ('EXIF', 'XMP'):
            def read(path):
                return subprocess.run(['exiftool', '-b', '-' + tag, '-'],
                                      input=protected_bytes(path), capture_output=True, check=True).stdout
            self.assertTrue(read(source))
            self.assertEqual(read(source), read(Path(batch.results[0].target)))
        self.assertEqual(before, snapshot(source))

    def test_changed_options_and_late_collision(self):
        source = self.jxl()
        before = snapshot(source)
        plan = self.plan([source], 'auto', 'lossy', '74', '3')
        target = Path(plan['entries'][0]['target'])
        plan['config']['options'][8] = '25'
        with self.assertRaisesRegex(ValueError, 'settings'):
            core.execute_compression(plan)
        self.assertFalse(target.exists())
        plan = self.plan([source])
        target.write_bytes(b'occupied')
        with self.assertRaises(ValueError):
            core.execute_compression(plan)
        self.assertEqual(target.read_bytes(), b'occupied')
        self.assertEqual(before, snapshot(source))

    def test_wrong_webp_preview_artifact_is_not_published(self):
        from kim_compress_artifact import ArtifactCache
        source = self.root / 'input.webp'
        magick(self.rgba(), '-define', 'webp:lossless=true', source)
        plan = self.plan([source], 'lossy', 'auto', '90', '3')
        cache = ArtifactCache(self.root / 'artifacts')
        wrong = self.root / 'wrong.webp'
        from test_tiff_encoder_controls import protected_bytes
        wrong.write_bytes(protected_bytes(source))
        cache.retain(source, source_token(source.stat()),
                     CompressionOptions.from_args(*plan['config']['options']), wrong, coder='WEBP')
        batch = core.execute_compression(plan, cache)
        self.assertEqual(batch.failed, 1)
        self.assertIn('mode differs', batch.results[0].error)
        self.assertFalse(Path(plan['entries'][0]['target']).exists())

    def test_automatic_webp_checks_preset_payload(self):
        from kim_compress_artifact import ArtifactCache
        from test_tiff_encoder_controls import protected_bytes
        source = self.root / 'photo.webp'
        magick(self.rgba(), '-define', 'webp:lossless=true', source)
        for quality in ('85', '70', '100'):
            self.base = ['85', quality, '85', '6', 'Plane', 'false']
            plan = self.plan([source])
            cache = ArtifactCache(self.root / quality)
            wrong = self.root / 'wrong.webp'
            if quality == '100':
                magick(self.root / 'alpha.png', '-quality', '70', wrong)
            else:
                wrong.write_bytes(protected_bytes(source))
            cache.retain(source, source_token(source.stat()),
                         CompressionOptions.from_args(*self.base), wrong, coder='WEBP')
            batch = core.execute_compression(plan, cache)
            self.assertEqual(batch.failed, 1)
            self.assertIn('mode differs', batch.results[0].error)
            self.assertFalse(Path(plan['entries'][0]['target']).exists())

    def opaque_jpeg(self, orientation=1):
        import struct
        source = self.root / 'camera.jpg'
        magick('-size', '53x37', 'gradient:red-blue', '-profile', enc.find_srgb_profile(), source)
        notes = b'UnknownMaker\0' + bytes(range(64))
        exif = (b'Exif\0\0II*\0' + struct.pack('<IH', 8, 2)
                + struct.pack('<HHII', 0x112, 3, 1, orientation)
                + struct.pack('<HHII', 0x8769, 4, 1, 38)
                + struct.pack('<IH', 0, 1)
                + struct.pack('<HHII', 0x927c, 7, len(notes), 56)
                + struct.pack('<I', 0) + notes)
        data = source.read_bytes()
        source.write_bytes(data[:2] + b'\xff\xe1' + struct.pack('>H', len(exif) + 2) + exif + data[2:])
        return source

    def test_reviewed_webp_preserves_opaque_exif(self):
        from kim_metadata_reader import embedded_fields
        from kim_review_classification import classify_row
        source = self.opaque_jpeg()
        before = snapshot(source)
        for orient in (False, True):
            steps = [dict(op='image.auto_orient', enabled=orient),
                     dict(op='image.convert', format='webp', quality=95, webp_mode='auto'),
                     dict(op='metadata.strip_all', enabled=False),
                     dict(op='file.rename_output', pattern='{stem}_' + str(orient))]
            definition = recipe(steps)
            row, _ = recipes.inspect_review_source(definition, source)
            self.assertFalse(row.problems, row.problems)
            self.assertEqual(classify_row(row), 'Partial')
            self.assertIn('Unrecognized MakerNotes', ' '.join(row.warnings))
            approved = recipes.approve_rows(definition, [source], [row])
            result = recipes.execute(definition, [source], approved_plan=approved)[0]
            self.assertTrue(result['ok'], result)
            target = Path(row.output)
            enc.verify_still_container(target, source_token(target.stat()), 'WEBP', webp_mode='lossy')
            def metadata(path):
                return embedded_fields(path, ['-EXIF', '-ICC_Profile', '-b'], warnings=[])
            self.assertTrue(metadata(source))
            self.assertEqual(metadata(target), metadata(source))
            self.assertEqual(snapshot(source), before)

    def test_opaque_exif_never_bypasses_orientation_or_metadata_edits(self):
        convert = dict(op='image.convert', format='webp', quality=95, webp_mode='auto')
        source = self.opaque_jpeg(6)
        before = snapshot(source)
        # Convert alone retains orientation 6. Auto-orient requires a real edit.
        preserved = self.run_recipe(source, [convert], 'retained')
        from kim_recipe_image import inspect
        self.assertEqual(inspect(preserved, output=True)[0]['Orientation'], 6)
        row = recipes.preview(recipe([dict(op='image.auto_orient'), convert]), [source])[0]
        self.assertIn('orientation', ' '.join(row.problems))
        self.assertIsNone(row.approved)
        self.assertEqual(snapshot(source), before)
        source = self.opaque_jpeg()
        row = recipes.preview(recipe([convert, dict(op='metadata.strip_all')]), [source])[0]
        import json
        self.assertFalse(row.problems)
        state = json.loads(row.approved.state_json)
        self.assertTrue(state['strip_all'])
        self.assertFalse(state.get('direct_webp'))

    def test_opaque_exif_webp_publication_guards(self):
        from unittest.mock import patch
        from kim_process import inspection_context
        source = self.opaque_jpeg()
        before = snapshot(source)
        convert = dict(op='image.convert', format='webp', quality=95, webp_mode='auto')
        definition = recipe([convert])
        rows = recipes.preview(definition, [source])
        approved = recipes.approve_rows(definition, [source], rows)
        target = Path(rows[0].output)

        def execute():
            return recipes.execute(definition, [source], approved_plan=approved)[0]

        convert['quality'] = 85
        self.assertFalse(execute()['ok'])
        convert['quality'] = 95
        stages = []
        with inspection_context(progress=stages.append,
                                cancelled=lambda: 'Verifying output' in stages):
            self.assertTrue(execute()['cancelled'])
        self.assertFalse(target.exists())
        encode = enc.encode_verified_conversion

        def damaged(original, output, **kwargs):
            encode(original, output, **kwargs)
            data = output.read_bytes()
            self.assertIn(b'UnknownMaker', data)
            output.write_bytes(data.replace(b'UnknownMaker', b'ChangedMaker'))

        with patch.object(enc, 'encode_verified_conversion', damaged):
            self.assertIn('metadata differs', execute()['error'])
        self.assertFalse(target.exists())
        target.write_bytes(b'occupied')
        self.assertFalse(execute()['ok'])
        self.assertEqual(target.read_bytes(), b'occupied')
        self.assertEqual(snapshot(source), before)
