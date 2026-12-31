import dataclasses
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from metadata_integrity import sha256_noatime
from kim_icon_core import Settings, approve, execute, plan


class IconCoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / 'wide.png'
        subprocess.run(['magick', '-size', '80x40', 'xc:red', str(self.source)],
                       check=True, timeout=10)
        os.utime(self.source, ns=(10**18, 15 * 10**17))

    def signature(self):
        info = self.source.stat()
        return (sha256_noatime(self.source), info.st_size, info.st_atime_ns,
                info.st_mtime_ns, info.st_ctime_ns)

    def test_reviewed_icon_preserves_original(self):
        signature = self.signature()
        reviewed = plan(self.source, Settings(platforms=('custom',), custom_png=((32, 32),)))
        self.assertEqual(signature, self.signature())
        self.assertFalse(reviewed.destination.exists())
        with self.assertRaises(dataclasses.FrozenInstanceError):
            reviewed.destination = self.root / 'other'
        with self.assertRaises(ValueError):
            execute(dataclasses.replace(reviewed, destination=self.root / 'other'), approve(reviewed))
        self.assertEqual(execute(reviewed, approve(reviewed)), reviewed.destination)
        self.assertEqual({name.relative_to(reviewed.destination).as_posix() for name in reviewed.destination.rglob('*') if name.is_file()}, {'custom/icon-32x32.png'})
        self.assertEqual(signature, self.signature())

    def test_all_platforms_zip_inventory_and_reused_renders(self):
        import json
        import zipfile
        from unittest.mock import patch
        import kim_icon_core as core
        from kim_svg import PNG_MAGIC

        vector = self.write_svg('<circle cx="16" cy="16" r="14" fill="#ff2000" opacity=".7"/>')
        settings = Settings(platforms=('website', 'linux', 'windows', 'macos', 'pwa', 'apple-touch', 'custom'),
                            linux_hicolor=True, linux_svg=True, website_svg=True, html=True,
                            manifest=True, maskable=True, ico_mode='compact',
                            custom_png=((16, 16), (96, 48)), custom_ico=((24, 18), (256, 128)))
        reviewed = plan(vector, settings, publication='zip')
        unique = {render for out in reviewed.outputs for render in out.renders}
        self.assertEqual(len(unique), 19)
        self.assertLess(len(unique), sum(len(out.renders) for out in reviewed.outputs))
        before = signature(vector)
        with patch.object(core.svg, 'render_batch',
                          wraps=core.svg.render_batch) as renders:
            out = execute(reviewed, approve(reviewed))
        self.assertGreater(renders.call_count, 0)
        submitted = [
            job
            for call in renders.call_args_list
            for job in call.args[1]
        ]
        self.assertEqual(len(submitted), len(unique))
        self.assertEqual(signature(vector), before)
        with zipfile.ZipFile(out) as archive:
            self.assertEqual(set(archive.namelist()), set(reviewed.inventory))
            self.assertIsNone(archive.testzip())
            local = archive.read('website/favicon-16.png')
            self.assertEqual(local, archive.read('linux/hicolor/16x16/apps/icon.png'))
            self.assertEqual(local, archive.read('custom/icon-16x16.png'))
            self.assertEqual(archive.read('website/favicon.svg'), archive.read('linux/hicolor/scalable/apps/icon.svg'))
            manifest = json.loads(archive.read('pwa/site.webmanifest'))
            self.assertEqual([icon['purpose'] for icon in manifest['icons']], ['any', 'any', 'maskable', 'maskable'])
            html = archive.read('website/icons.html')
            for name in (
                    'favicon.ico', 'favicon.svg', 'favicon-16.png',
                    'favicon-32.png', 'favicon-96.png',
                    '../apple-touch/apple-touch-icon.png',
                    '../pwa/site.webmanifest'):
                self.assertIn(f'href="{name}"'.encode(), html)

            self.assertEqual(
                {icon['src'] for icon in manifest['icons']},
                {'pwa-192.png', 'pwa-512.png',
                 'pwa-maskable-192.png', 'pwa-maskable-512.png'}
            )
            mask = self.qt(archive.read('pwa/pwa-maskable-192.png'))
            for y in range(192):
                for x in range(192):
                    pixel = mask.pixelColor(x, y)
                    self.assertEqual(pixel.alpha(), 255)
                    if (x + .5 - 96)**2 + (y + .5 - 96)**2 > (.4 * 192)**2:
                        self.assertEqual(pixel.getRgb(), (255, 255, 255, 255))
            self.assertNotEqual(mask.pixelColor(96, 96).getRgb(), (255, 255, 255, 255))
            self.assertTrue(archive.read('apple-touch/apple-touch-icon.png').startswith(PNG_MAGIC))
            self.assertEqual(self.qt(archive.read('apple-touch/apple-touch-icon.png')).pixelColor(0, 0).alpha(), 255)

    def test_geometry_alignment_padding_and_enlargement(self):
        background = '#00ff00'
        for fit, name, options, points in (
            ('fit', 'fit', {}, [(0, 0, background), (12, 12, '#ff0000')]),
            ('fit', 'top', {'align_y': 'start'}, [(12, 0, '#ff0000'), (12, 23, background)]),
            ('fill', 'fill', {}, [(0, 0, '#ff0000'), (23, 23, '#ff0000')]),
            ('stretch', 'stretch', {'padding': 25}, [(0, 0, background), (6, 6, '#ff0000'), (18, 18, background)]),
        ):
            with self.subTest(name=name):
                settings = Settings(platforms=('custom',), custom_png=((24, 24),),
                                    fit=fit, background=background, **options)
                path = self.root / name
                p = plan(self.source, settings, path)
                execute(p, approve(p))
                img = self.qt((path / 'custom/icon-24x24.png').read_bytes())
                for x, y, color in points:
                    self.assertEqual(img.pixelColor(x, y).name(), color)
        p = plan(self.source, Settings(platforms=('custom',), custom_png=((120, 120),),
                                      allow_enlarge=False), self.root / 'no-enlarge')
        self.assertIn('Enlargement is disabled', p.warnings[0])
        execute(p, approve(p))
        img = self.qt((p.destination / 'custom/icon-120x120.png').read_bytes())
        self.assertEqual(img.pixelColor(19, 60).alpha(), 0)
        self.assertEqual(img.pixelColor(20, 60).getRgb(), (255, 0, 0, 255))
        self.assertEqual(img.pixelColor(99, 60).alpha(), 255)
        self.assertEqual(img.pixelColor(100, 60).alpha(), 0)

    def test_resampling_filters_and_original_reuse(self):
        subprocess.run(['magick', '-size', '2x1', 'xc:black', '-fill', 'white',
                        '-draw', 'point 1,0', str(self.source)], check=True, timeout=10)
        values = {}
        for filt in ('automatic', 'lanczos', 'bicubic', 'nearest'):
            settings = Settings(platforms=('custom',), custom_png=((16, 8), (31, 17)),
                                fit='stretch', filter=filt)
            p = plan(self.source, settings, self.root / filt)
            self.assertTrue(p.warnings)
            execute(p, approve(p))
            output = self.qt((p.destination / 'custom/icon-16x8.png').read_bytes())
            values[filt] = {output.pixelColor(x, 4).red() for x in range(16)}
        self.assertEqual(values['nearest'], {0, 255})
        for filt in ('automatic', 'lanczos', 'bicubic'):
            self.assertTrue(any(0 < alpha < 255 for alpha in values[filt]), filt)

    def test_svg_local_gradient_and_passthrough_limits(self):
        asset = self.write_svg(
            '<defs><linearGradient id="shade"><stop offset="0" stop-color="#f00"/>'
            '<stop offset="1" stop-color="#00f"/></linearGradient></defs>'
            '<rect width="32" height="32" fill="url(#shade)"/>', prefix='v:')
        settings = Settings(platforms=('website',), website_svg=True, ico_mode='compact')
        p = plan(asset, settings)
        self.assertFalse(p.blocked)
        execute(p, approve(p))
        image = self.qt((p.destination / 'website/favicon-32.png').read_bytes())
        self.assertGreater(image.pixelColor(1, 16).red(), image.pixelColor(30, 16).red())
        changed = plan(asset, dataclasses.replace(settings, padding=5), self.root / 'padded')
        self.assertFalse(changed.blocked)
        self.assertFalse(any(name.endswith('.svg') for name in changed.inventory))
        self.assertIn('SVG export omitted', changed.warnings[0])
        raster = plan(self.source, settings, self.root / 'raster-svg')
        self.assertFalse(raster.blocked)
        self.assertNotIn('website/favicon.svg', raster.inventory)

    def test_svgz_reviewed_publication_matches_svg(self):
        import gzip
        import kim_icon_core as core

        plain = self.write_svg(
            '<circle cx="16" cy="16" r="12" fill="#ff2000"/>'
        )
        compressed = self.root / 'artwork.svgz'
        compressed.write_bytes(gzip.compress(plain.read_bytes()))

        os.utime(plain, ns=(10**18, 15 * 10**17))
        os.utime(compressed, ns=(10**18, 15 * 10**17))

        before = {path: signature(path)
                  for path in (plain, compressed)}

        settings = Settings(
            platforms=('custom',), custom_png=((32, 32),)
        )
        plans = [
            plan(path, settings, self.root / name)
            for path, name in (
                (plain, 'plain-icons'),
                (compressed, 'compressed-icons'),
            )
        ]

        self.assertEqual(plans[0].source.vector,
                         plans[1].source.vector)
        self.assertEqual(plans[1].source.kind, 'svg')

        previews = [core.preview(p) for p in plans]
        self.assertEqual(previews[0], previews[1])

        outputs = [
            execute(p, approve(p)) / 'custom/icon-32x32.png'
            for p in plans
        ]
        self.assertEqual(outputs[0].read_bytes(),
                         outputs[1].read_bytes())

        for path, expected in before.items():
            self.assertEqual(signature(path), expected)

    def test_svgz_rejects_invalid_or_unsafe_content(self):
        import gzip
        from unittest.mock import patch
        import kim_svg as svg

        valid = (
            b'<svg xmlns="http://www.w3.org/2000/svg" '
            b'width="32" height="32"/>'
        )
        packed = gzip.compress(valid)

        samples = {
            'truncated': packed[:-4],
            'corrupt': packed[:-8] + bytes(8),
            'trailing': packed + b'extra',
            'concatenated': packed + packed,
            'non-svg': gzip.compress(b'Not an SVG'),
            'active': gzip.compress(
                valid.replace(b'/>', b'><script/></svg>')
            ),
            'external': gzip.compress(
                valid.replace(
                    b'/>',
                    b'><image href="external.png"/></svg>'
                )
            ),
        }

        for name, data in samples.items():
            with self.subTest(name=name):
                path = self.root / (name + '.svgz')
                path.write_bytes(data)
                before = signature(path)
                with self.assertRaises(ValueError):
                    plan(path)
                self.assertEqual(signature(path), before)

        oversized = gzip.compress(b' ' * 8192 + valid)
        with patch.object(svg, 'LIMIT', 4096):
            with self.assertRaisesRegex(
                    ValueError, 'Decompressed SVG exceeds'):
                svg.qualify(oversized)

        self.assertEqual(svg.qualify(packed), svg.qualify(valid))

    def test_svg_rejects_active_and_external_content(self):
        samples = (
            '<image href="remote.png"/>',
            '<script/>',
            '<foreignObject/>',
            '<style>@import "external.css";</style>',
            '<rect width="32" height="32" style="fill: url(&quot;external.svg#paint&quot;)"/>',
            '<image href="data:image/svg+xml;base64,PHN2Zy8+"/>',
            '<defs><g id="a"><use href="#b"/></g><g id="b"><use href="#a"/></g></defs>',
            '<rect width="32" height="32" fill="url(https://example.invalid/paint)"/>',
            '<rect width="32" height="32" fill="url(&#35;missing)"/>',
            '<rect xml:base="https://example.invalid/" width="32" height="32"/>',
            '<g xmlns="urn:other"><rect/></g>',
            '<animate attributeName="opacity"/>',
            '<use href="#loop" id="loop"/>',
            '<rect width="999999999" height="32"/>',
            '<path d="M0 1 L2"/>',
        )
        for body in samples:
            with self.subTest(body=body):
                with self.assertRaises(ValueError):
                    plan(self.write_svg(body))
        for prelude in ('<!DOCTYPE svg SYSTEM "artwork.dtd">', '<?xml-stylesheet href="style.css"?>'):
            with self.subTest(prelude=prelude), self.assertRaises(ValueError):
                plan(self.write_svg('<rect width="32" height="32"/>', prelude=prelude))

    def test_static_svg_with_styles_masks_clipping_inheritance_and_use(self):
        import kim_icon_core as core
        tags = (
            '<style>.ink { fill: blue; }</style>'
            '<defs>'
            '<linearGradient id="base"><stop offset="0" stop-color="red"/>'
            '<stop offset="1" stop-color="lime"/></linearGradient>'
            '<linearGradient id="derived" href="#base"/>'
            '<clipPath id="clip"><rect width="16" height="32"/></clipPath>'
            '<mask id="mask"><rect x="0" y="0" width="32" height="24" fill="white"/></mask>'
            '<filter id="blur"><feGaussianBlur stdDeviation="1"/></filter>'
            '<rect id="stamp" width="32" height="32" style="fill: url(#derived);"/>'
            '</defs>'
            '<use href="#stamp" clip-path="url(#clip)" mask="url(#mask)"/>'
            '<rect class="ink" x="20" y="6" width="6" height="6" filter="url(#blur)"/>'
        )
        path = self.write_svg(tags)
        review = core.plan(path, core.Settings(platforms=('custom',), custom_png=((32, 32),)))
        art = self.qt(next(iter(core.preview(review).values())))
        self.assertGreater(art.pixelColor(2, 12).red(), 170)
        self.assertEqual(art.pixelColor(2, 29).alpha(), 0)
        self.assertEqual(art.pixelColor(18, 16).alpha(), 0)
        self.assertGreater(art.pixelColor(23, 9).blue(), 180)
        self.assertGreater(art.pixelColor(19, 8).alpha(), 0)

    def test_large_svg_and_inert_inkscape_metadata(self):
        import kim_icon_core as core
        from unittest.mock import patch

        paths = ('<rect x="2" y="2" width="26" height="26" fill="#f05020"/>\n' * 10_000)
        doc = self.write_svg('<metadata><ext:caption xmlns:ext="urn:editor">Artwork</ext:caption></metadata>' + paths)
        self.assertGreater(doc.stat().st_size, 512 * 1024)
        reviewed = core.plan(doc)
        self.assertEqual(reviewed.source.vector.backend, 'resvg')
        with patch('kim_svg.MAX_ELEMENTS', 50):
            with self.assertRaisesRegex(ValueError, 'budget'):
                core.plan(doc)

    def test_bounded_embedded_png_and_local_reference_budget(self):
        import base64
        import kim_icon_core as core
        from unittest.mock import patch

        # The fixture is private. Its read does not exercise the protected source contract.
        embedded = base64.b64encode(self.source.read_bytes()).decode()
        path = self.write_svg(f'<image width="32" height="32" href="data:image/png;base64,{embedded}"/>')
        result = core.preview(core.plan(path))
        self.assertGreater(self.qt(next(iter(result.values()))).pixelColor(7, 7).alpha(), 0)
        with patch('kim_svg.MAX_DATA_PIXELS', 1):
            with self.assertRaisesRegex(ValueError, 'budget'):
                core.plan(path)

    def test_svg_qualification_is_reused_for_the_same_protected_identity(self):
        from unittest.mock import patch
        import kim_icon_core as core
        import kim_svg as svg

        path = self.write_svg('<rect width="32" height="32" style="fill: blue"/>')
        settings = core.Settings(platforms=('custom',), custom_png=((16, 16), (32, 32)))
        with patch.object(svg, 'qualify', wraps=svg.qualify) as qualify:
            initial = core.plan(path, settings)
            refreshed = core.plan(path, settings, self.root / 'elsewhere', inspected=initial.source)
            self.assertIs(initial.source, refreshed.source)
            ready = []
            selected = tuple(o.renders[0] for o in refreshed.outputs)
            images, original = core.preview_vectors(
                refreshed, selected, include_original=True, received=lambda r, _: ready.append(r))
            self.assertEqual(set(images), set(selected))
            self.assertTrue(original)
            self.assertEqual(ready[0], None)
            self.assertEqual(qualify.call_count, 1)
            path.write_text(path.read_text().replace('blue', 'red'))
            changed = core.plan(path, settings, inspected=initial.source)
            self.assertNotEqual(changed.source.identity, initial.source.identity)
            self.assertEqual(qualify.call_count, 2)

    def test_unsupported_svg_root_selector_fails_closed(self):
        import kim_svg as svg
        source = (
            b'<svg xmlns="http://www.w3.org/2000/svg" '
            b'width="32" height="32">'
            b'<style>:root { fill: blue; }</style>'
            b'<rect width="32" height="32"/>'
            b'</svg>'
        )
        with self.assertRaisesRegex(ValueError, 'root selector'):
            svg.qualify(source)

    def test_isolated_resvg_canvas_geometry(self):
        import dataclasses
        import kim_svg as svg

        if not svg.resvg_available():
            self.skipTest('Isolated resvg is unavailable')

        data = (
            b'<svg xmlns="http://www.w3.org/2000/svg" '
            b'width="120" height="80" viewBox="0 0 120 80">'
            b'<style>svg { fill: #3264ad; }</style>'
            b'<rect width="120" height="80"/>'
            b'<rect width="30" height="20" fill="red"/>'
            b'<rect x="90" y="60" width="30" height="20" fill="lime"/>'
            b'</svg>'
        )

        vector = dataclasses.replace(
            svg.qualify(data),
            passthrough=None,
            engine='resvg',
        )

        jobs = [
            (120, 80, (0, 0, 120, 80),
             (0, 0, 120, 80, 120, 80), None),
            (120, 120, (0, 0, 120, 120),
             (0, 20, 120, 80, 120, 80), None),
            (120, 120, (0, 0, 120, 120),
             (-30, 0, 180, 120, 120, 80), None),
            (120, 120, (0, 0, 120, 120),
             (0, 0, 120, 120, 120, 80), None),
            (120, 120, (12, 12, 96, 96),
             (12, 28, 96, 64, 120, 80), [1, 1, 1]),
        ]

        received = {}

        svg.render_batch(
            vector, jobs,
            lambda index, data: received.__setitem__(index, data)
        )

        self.assertEqual(set(received), set(range(len(jobs))))

        for index, job in enumerate(jobs):
            image = self.qt(received[index])
            self.assertEqual(
                (image.width(), image.height()),
                tuple(job[:2]),
            )
            center = image.pixelColor(job[0] // 2, job[1] // 2)
            self.assertEqual(center.getRgb(), (50, 100, 173, 255))

        self.assertEqual(self.qt(received[1]).pixelColor(0, 0).alpha(), 0)
        self.assertEqual(self.qt(received[2]).pixelColor(0, 0).alpha(), 255)
        self.assertEqual(self.qt(received[3]).pixelColor(0, 0).alpha(), 255)
        self.assertEqual(
            self.qt(received[4]).pixelColor(0, 0).getRgb(),
            (255, 255, 255, 255),
        )

    def test_nonsquare_svg_geometry(self):
        asset = self.write_svg('<rect width="32" height="16" fill="red"/>', viewport='0 0 32 16')
        for mode in ('fit', 'fill', 'stretch'):
            p = plan(asset, Settings(platforms=('custom',), custom_png=((24, 24),), fit=mode),
                     self.root / ('vector-' + mode))
            execute(p, approve(p))
            image = self.qt((p.destination / 'custom/icon-24x24.png').read_bytes())
            self.assertEqual(image.pixelColor(0, 0).alpha(), 0 if mode == 'fit' else 255)

    def test_rejects_multiframe_malformed_and_unsafe_output(self):
        animated = self.root / 'animated.gif'
        subprocess.run(['magick', '-size', '8x8', 'xc:red', 'xc:blue', str(animated)],
                       check=True, timeout=10)
        with self.assertRaisesRegex(ValueError, 'frame|Animated'):
            plan(animated)
        bad = self.root / 'broken.png'
        bad.write_bytes(b'\x89PNG\r\n\x1a\n')
        with self.assertRaises(ValueError):
            plan(bad)
        for settings in (Settings(platforms=('website', 'website')),
                         Settings(icon_name='../unsafe'),
                         Settings(icon_name='con'),
                         Settings(platforms=('custom',), custom_ico=((257, 20),)),
                         Settings(platforms=('custom',), custom_png=((16, 16), (16, 16)))):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                plan(self.source, settings)
        for path in (self.source, self.root / '..' / 'escape', self.root / 'missing' / 'output'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                plan(self.source, destination=path)

    def test_ico_encodings_and_icns_representations(self):
        import struct

        from kim_icon_formats import ICNS_TYPES
        from kim_svg import PNG_MAGIC
        asset = self.write_svg('<circle cx="16" cy="16" r="13" fill="#fa2100" opacity=".6"/>')
        for mode in ('standard', 'legacy', 'compact'):
            with self.subTest(mode=mode):
                p = plan(asset, Settings(platforms=('windows', 'macos'), ico_mode=mode), self.root / mode)
                execute(p, approve(p))
                ico = (p.destination / 'windows/icon-windows.ico').read_bytes()
                self.assertEqual(struct.unpack_from('<HHH', ico), (0, 1, 9))
                sizes = []
                for i in range(9):
                    width, height, _, _, _, _, length, offset = struct.unpack_from('<BBBBHHII', ico, 6 + 16*i)
                    self.assertEqual(width, height)
                    size = width or 256
                    sizes.append(size)
                    encoded = ico[offset:offset + length]
                    self.assertEqual(encoded.startswith(PNG_MAGIC), mode == 'compact' or (mode == 'standard' and size == 256))
                self.assertEqual(sizes, [16, 24, 32, 48, 64, 72, 96, 128, 256])
                icns = (p.destination / 'macos/icon.icns').read_bytes()
                self.assertEqual(struct.unpack_from('>4sI', icns), (b'icns', len(icns)))
                offset = 8
                for code, size in ICNS_TYPES:
                    tag, length = struct.unpack_from('>4sI', icns, offset)
                    decoded = self.qt(icns[offset + 8:offset + length])
                    self.assertEqual((tag, decoded.width(), decoded.height()), (code, size, size))
                    offset += length
                self.assertEqual(offset, len(icns))

    def test_nonsquare_ico_entries_are_not_treated_as_256_square(self):
        import struct

        from kim_svg import PNG_MAGIC
        for mode in ('standard', 'legacy', 'compact'):
            with self.subTest(mode=mode):
                settings = Settings(platforms=('custom',), custom_ico=((16, 256), (256, 16)),
                                    ico_mode=mode)
                p = plan(self.source, settings, self.root / mode)
                execute(p, approve(p))
                ico = (p.destination / 'custom/icon-custom.ico').read_bytes()
                self.assertEqual(ico[6:8], bytes((16, 0)))
                self.assertEqual(ico[22:24], bytes((0, 16)))
                for entry in (6, 22):
                    offset = struct.unpack_from('<I', ico, entry + 12)[0]
                    self.assertEqual(ico[offset:].startswith(PNG_MAGIC), mode == 'compact')

    def test_container_corruption_prevents_entire_publication(self):
        from unittest.mock import patch
        import kim_icon_formats as formats

        p = plan(self.source, Settings(ico_mode='compact'))
        actual = formats.encode_ico

        def corrupt(images, mode):
            data = bytearray(actual(images, mode))
            data[18:22] = b'\0\0\0\0'
            return bytes(data)

        with patch.object(formats, 'encode_ico', side_effect=corrupt), self.assertRaises(ValueError):
            execute(p, approve(p))
        self.assertFalse(p.destination.exists())
        self.assert_no_stage()

    def test_late_collisions_are_create_only_for_folder_and_zip(self):
        from kim_process import inspection_context

        for kind in ('folder', 'zip'):
            p = self.custom(publication=kind)
            before = self.signature()

            def collide(message):
                if message == 'Publishing verified icons':
                    p.destination.write_bytes(b'occupied')

            with inspection_context(progress=collide), self.assertRaises(FileExistsError):
                execute(p, approve(p))
            self.assertEqual(p.destination.read_bytes(), b'occupied')
            self.assertEqual(self.signature(), before)
            self.assert_no_stage()

    def test_cancellation_and_replacement(self):
        from kim_process import ProcessError, inspection_context
        p = self.custom()
        before = self.signature()
        cancelled = False

        def stop(message):
            nonlocal cancelled
            if message.startswith('Generating'):
                cancelled = True

        with inspection_context(progress=stop, cancelled=lambda: cancelled), self.assertRaises(ProcessError):
            execute(p, approve(p))
        self.assertEqual(self.signature(), before)
        self.assertFalse(p.destination.exists())
        self.assert_no_stage()
        self.source.rename(self.root / 'old.png')
        self.source.write_bytes((self.root / 'old.png').read_bytes())
        with self.assertRaisesRegex(ValueError, 'Source changed'):
            execute(p, approve(p))
        self.assertFalse(p.destination.exists())
        self.assert_no_stage()

    def test_destination_replacement_uses_bound_parent(self):
        from kim_process import inspection_context
        parent = self.root / 'chosen'
        parent.mkdir()
        original = self.root / 'renamed'
        p = self.custom(destination=parent / 'result')

        def replace(message):
            if message == 'Publishing verified icons':
                parent.rename(original)
                parent.mkdir()

        with inspection_context(progress=replace), self.assertRaisesRegex(ValueError, 'Destination parent changed'):
            execute(p, approve(p))
        self.assertEqual(list(parent.iterdir()), [])
        self.assertEqual(list(original.iterdir()), [])

    def test_cleanup_leaves_a_replacement_staging_directory_alone(self):
        from kim_process import ProcessError, inspection_context
        p = self.custom()
        moved = self.root / 'moved-stage'
        cancelled = False
        unrelated = None

        def replace(message):
            nonlocal cancelled, unrelated
            if message == 'Publishing verified icons':
                current, = self.root.glob('.kimng-icons-*')
                current.rename(moved)
                current.mkdir()
                unrelated = current / 'unrelated'
                unrelated.write_bytes(b'keep')
                cancelled = True

        with inspection_context(progress=replace, cancelled=lambda: cancelled), self.assertRaises(ProcessError):
            execute(p, approve(p))
        self.assertFalse(p.destination.exists())
        self.assertEqual(unrelated.read_bytes(), b'keep')
        self.assertEqual(list(moved.iterdir()), [])

    def test_cleanup_error_does_not_report_verified_archive_as_unpublished(self):
        from unittest.mock import patch
        import shutil
        import zipfile

        p = self.custom(publication='zip')
        actual = shutil.rmtree

        def fail_icon_cleanup(*args, **kwargs):
            if kwargs.get('dir_fd') is not None:
                raise PermissionError('cleanup failed')
            return actual(*args, **kwargs)

        with (patch('kim_icon_core.shutil.rmtree', side_effect=fail_icon_cleanup),
              self.assertLogs('kim_icon_core', 'WARNING') as logs):
            self.assertEqual(execute(p, approve(p)), p.destination)
        self.assertIn('Could not clean icon staging directory', logs.output[0])
        with zipfile.ZipFile(p.destination) as archive:
            self.assertEqual(archive.namelist(), list(p.inventory))
            self.assertIsNone(archive.testzip())

    def test_source_mutation_during_render_blocks_publication(self):
        from kim_process import inspection_context
        p = self.custom()
        def mutate(message):
            if message == 'Publishing verified icons':
                os.utime(self.source, ns=(10**18, 16 * 10**17))
        with inspection_context(progress=mutate), self.assertRaisesRegex(ValueError, 'Source changed'):
            execute(p, approve(p))
        self.assertFalse(p.destination.exists())
        self.assert_no_stage()

    def test_protected_open_failure(self):
        from unittest.mock import patch
        p = self.custom()
        before = self.signature()
        with patch.object(os, 'O_NOATIME', None):
            with self.assertRaises(OSError):
                plan(self.source)
            with self.assertRaises(OSError):
                execute(p, approve(p))
        self.assertEqual(self.signature(), before)
        self.assertFalse(p.destination.exists())
        self.assert_no_stage()

    def test_raster_auto_orientation_and_metadata_stripping(self):
        source = self.root / 'oriented.jpg'
        subprocess.run(['magick', '-size', '24x12', 'xc:white', '-fill', 'red',
                        '-draw', 'rectangle 0,0 11,11', str(source)], check=True, timeout=10)
        subprocess.run(['exiftool', '-overwrite_original', '-Orientation#=6',
                        '-Artist=Private', str(source)], check=True, capture_output=True, timeout=10)
        os.utime(source, ns=(10**18, 15 * 10**17))
        before = signature(source)
        settings = Settings(platforms=('custom',), custom_png=((24, 24),))
        p = plan(source, settings)
        self.assertEqual((p.source.width, p.source.height), (12, 24))
        execute(p, approve(p))
        png = p.destination / 'custom/icon-24x24.png'
        pixels = self.qt(png.read_bytes())
        self.assertEqual(pixels.pixelColor(0, 0).alpha(), 0)
        self.assertLess(pixels.pixelColor(12, 4).green(), 20)
        self.assertGreater(pixels.pixelColor(12, 19).green(), 235)
        tags = subprocess.check_output(['exiftool', '-s3', '-Artist', '-Orientation', str(png)], timeout=10)
        self.assertEqual(tags, b'')
        self.assertEqual(signature(source), before)


    def test_retained_raster_previews_render_only_missing_sizes(self):
        from unittest.mock import patch
        import kim_icon_core as core

        settings = Settings(
            platforms=('custom',),
            custom_png=((16, 16), (32, 32), (64, 64)),
        )

        reviewed = plan(
            self.source, settings,
            self.root / 'reused-raster',
        )

        before = self.signature()

        renders = tuple(
            output.renders[0]
            for output in reviewed.outputs
        )

        images = core.preview(reviewed, renders[:2])
        retained = core.retain_reviewed_renders(
            reviewed, images,
        )

        baseline = plan(
            self.source, settings,
            self.root / 'baseline-raster',
        )

        core.execute(baseline, core.approve(baseline))

        with patch.object(
            core, '_render', wraps=core._render,
        ) as render:
            core.execute(
                reviewed, core.approve(reviewed),
                retained=retained,
            )

        self.assertEqual(render.call_count, 1)
        self.assertEqual(render.call_args.args[-1], renders[2])

        for name in reviewed.inventory:
            self.assertEqual(
                (reviewed.destination / name).read_bytes(),
                (baseline.destination / name).read_bytes(),
            )

        self.assertEqual(self.signature(), before)
        self.assert_no_stage()

    def test_fully_retained_raster_skips_source_preparation(self):
        from unittest.mock import patch
        import kim_icon_core as core

        reviewed = plan(
            self.source,
            Settings(
                platforms=('custom',),
                custom_png=((32, 32), (64, 64)),
            ),
        )

        before = self.signature()
        images = core.preview(reviewed)

        retained = core.retain_reviewed_renders(
            reviewed, images,
        )

        with (
            patch.object(
                core, '_prepare_icon_asset',
                side_effect=AssertionError('Unexpected preparation'),
            ),
            patch.object(
                core, '_render',
                side_effect=AssertionError('Unexpected render'),
            ),
        ):
            core.execute(
                reviewed, core.approve(reviewed),
                retained=retained,
            )

        for output in reviewed.outputs:
            self.assertEqual(
                images[output.renders[0]],
                (reviewed.destination / output.path).read_bytes(),
            )

        self.assertEqual(self.signature(), before)
        self.assert_no_stage()

    def test_retained_svg_previews_render_only_missing_sizes(self):
        from unittest.mock import patch
        import kim_icon_core as core

        source = self.write_svg(
            '<circle cx="16" cy="16" r="12" '
            'fill="#267fc1" opacity=".6"/>'
        )

        settings = Settings(
            platforms=('custom',),
            custom_png=((16, 16), (48, 48), (128, 128)),
        )

        reviewed = plan(
            source, settings,
            self.root / 'reused-svg',
        )

        before = signature(source)

        renders = tuple(
            output.renders[0]
            for output in reviewed.outputs
        )

        images = core.preview(reviewed, renders[:2])
        retained = core.retain_reviewed_renders(
            reviewed, images,
        )

        baseline = plan(
            source, settings,
            self.root / 'baseline-svg',
        )

        core.execute(baseline, core.approve(baseline))

        with patch.object(
            core.svg, 'render_batch',
            wraps=core.svg.render_batch,
        ) as renderer:
            core.execute(
                reviewed, core.approve(reviewed),
                retained=retained,
            )

        self.assertEqual(renderer.call_count, 1)
        self.assertEqual(len(renderer.call_args.args[1]), 1)

        for name in reviewed.inventory:
            self.assertEqual(
                (reviewed.destination / name).read_bytes(),
                (baseline.destination / name).read_bytes(),
            )

        self.assertEqual(signature(source), before)
        self.assert_no_stage()

    def test_retained_snapshot_rejects_different_plan(self):
        import kim_icon_core as core

        reviewed = plan(
            self.source,
            Settings(
                platforms=('custom',),
                custom_png=((32, 32),),
            ),
        )

        retained = core.retain_reviewed_renders(
            reviewed, core.preview(reviewed),
        )

        different = plan(
            self.source,
            dataclasses.replace(
                reviewed.settings, padding=15,
            ),
            self.root / 'different',
        )

        with self.assertRaisesRegex(ValueError, 'reviewed icon plan'):
            core.execute(
                different, core.approve(different),
                retained=retained,
            )

        self.assertFalse(different.destination.exists())
        self.assert_no_stage()

    def test_corrupt_retained_render_blocks_publication(self):
        import kim_icon_core as core

        reviewed = plan(
            self.source,
            Settings(
                platforms=('custom',),
                custom_png=((32, 32),),
            ),
        )

        before = self.signature()

        retained = core.retain_reviewed_renders(
            reviewed, core.preview(reviewed),
        )

        entry = retained.entries[0]

        damaged = bytearray(entry.data)
        damaged[len(damaged) // 2] ^= 1

        corrupt = dataclasses.replace(
            retained,
            entries=(
                dataclasses.replace(
                    entry, data=bytes(damaged),
                ),
            ),
        )

        with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            core.execute(
                reviewed, core.approve(reviewed),
                retained=corrupt,
            )

        self.assertFalse(reviewed.destination.exists())
        self.assertEqual(self.signature(), before)
        self.assert_no_stage()

    def test_retained_render_budget_falls_back_to_normal_rendering(self):
        from unittest.mock import patch
        import kim_icon_core as core

        reviewed = plan(
            self.source,
            Settings(
                platforms=('custom',),
                custom_png=((32, 32),),
            ),
        )

        before = self.signature()
        images = core.preview(reviewed)

        with patch.object(
            core, 'MAX_REUSED_RENDER_BYTES', 1,
        ):
            retained = core.retain_reviewed_renders(
                reviewed, images,
            )

        self.assertEqual(retained.entries, ())

        with patch.object(
            core, '_render', wraps=core._render,
        ) as render:
            core.execute(
                reviewed, core.approve(reviewed),
                retained=retained,
            )

        self.assertEqual(render.call_count, 1)
        self.assertEqual(self.signature(), before)
        self.assert_no_stage()

    def test_changed_source_blocks_retained_render_publication(self):
        import kim_icon_core as core

        reviewed = plan(
            self.source,
            Settings(
                platforms=('custom',),
                custom_png=((32, 32),),
            ),
        )

        retained = core.retain_reviewed_renders(
            reviewed, core.preview(reviewed),
        )

        approval = core.approve(reviewed)

        with self.source.open('ab') as stream:
            stream.write(b'changed')

        with self.assertRaises((OSError, ValueError)):
            core.execute(
                reviewed, approval,
                retained=retained,
            )

        self.assertFalse(reviewed.destination.exists())
        self.assert_no_stage()

    def test_preview_matches_publication(self):
        from unittest.mock import patch
        import kim_icon_core as core

        settings = Settings(
            platforms=('custom',),
            custom_png=((24, 24), (48, 48)),
        )

        reviewed = plan(self.source, settings)
        before = self.signature()

        with (
            patch.object(
                core, '_prepare_icon_asset',
                wraps=core._prepare_icon_asset,
            ) as prepare,
            patch.object(
                core, '_native_icon_raster',
                wraps=core._native_icon_raster,
            ) as native,
            patch.object(
                core, '_prepare_raster',
                wraps=core._prepare_raster,
            ) as fallback,
        ):
            result = core.preview(reviewed)

            # Prepare the source once for both representations.
            self.assertEqual(prepare.call_count, 1)

            # Ordinary PNG artwork with automatic resampling
            # uses the native decoder without a disk intermediate.
            self.assertEqual(native.call_count, 1)
            self.assertEqual(fallback.call_count, 0)

        self.assertEqual(len(result), 2)
        self.assertFalse(reviewed.destination.exists())
        self.assertEqual(self.signature(), before)
        self.assert_no_stage()

        execute(reviewed, approve(reviewed))

        for output in reviewed.outputs:
            self.assertEqual(
                result[output.renders[0]],
                (reviewed.destination / output.path).read_bytes(),
            )

        self.assertEqual(self.signature(), before)

    def test_preview_selected_and_duplicate_renders(self):
        from unittest.mock import patch
        import kim_icon_core as core

        reviewed = plan(
            self.source,
            Settings(
                platforms=('custom',),
                custom_png=((24, 24), (48, 48)),
            ),
        )

        render = reviewed.outputs[0].renders[0]

        with patch.object(
            core, '_render',
            wraps=core._render,
        ) as worker:
            result = core.preview(
                reviewed, (render, render)
            )

        self.assertEqual(worker.call_count, 1)
        self.assertEqual(tuple(result), (render,))

        foreign = dataclasses.replace(render, width=999)

        with self.assertRaises(ValueError):
            core.preview(reviewed, (foreign,))

        self.assertEqual(core.preview(reviewed, ()), {})
        self.assertFalse(reviewed.destination.exists())
        self.assert_no_stage()

    def test_preview_cancellation_and_source_integrity(self):
        import kim_icon_core as core
        from kim_process import ProcessError, inspection_context

        reviewed = self.custom()
        before = self.signature()
        cancelled = False

        def stop(message):
            nonlocal cancelled

            if message.startswith('Rendering'):
                cancelled = True

        with inspection_context(
            progress=stop,
            cancelled=lambda: cancelled,
        ):
            with self.assertRaises(ProcessError):
                core.preview(reviewed)

        self.assertEqual(self.signature(), before)
        self.assertFalse(reviewed.destination.exists())
        self.assert_no_stage()

    def test_preview_rejects_changed_source(self):
        import kim_icon_core as core

        reviewed = self.custom()

        os.utime(
            self.source,
            ns=(10**18, 16 * 10**17),
        )

        before = self.signature()

        with self.assertRaisesRegex(
            ValueError, 'Source changed'
        ):
            core.preview(reviewed)

        self.assertEqual(self.signature(), before)
        self.assertFalse(reviewed.destination.exists())
        self.assert_no_stage()

    def test_svg_preview_matches_publication(self):
        import kim_icon_core as core

        source = self.write_svg(
            '<circle cx="16" cy="16" r="13" '
            'fill="#267fc1" opacity=".6"/>'
        )

        reviewed = plan(
            source,
            Settings(
                platforms=('custom',),
                custom_png=((16, 16), (48, 48)),
            ),
        )

        before = signature(source)
        result = core.preview(reviewed)

        self.assertFalse(reviewed.destination.exists())

        execute(reviewed, approve(reviewed))

        for output in reviewed.outputs:
            self.assertEqual(
                result[output.renders[0]],
                (reviewed.destination / output.path).read_bytes(),
            )

        self.assertEqual(signature(source), before)

    def test_default_destination_through_directory_alias(self):
        real = self.root / 'real'
        real.mkdir()

        first = self.root / 'first-alias'
        first.symlink_to(real, target_is_directory=True)

        second = self.root / 'second-alias'
        second.symlink_to(first, target_is_directory=True)

        source = real / 'source.png'
        self.source.rename(source)

        before = signature(source)

        reviewed = plan(
            second / source.name,
            Settings(
                platforms=('custom',),
                custom_png=((24, 24),),
            ),
        )

        self.assertEqual(
            reviewed.destination,
            real / 'source_icons',
        )

        self.assertFalse(reviewed.destination.exists())

        execute(reviewed, approve(reviewed))

        self.assertTrue(
            (reviewed.destination / 'custom/icon-24x24.png').is_file()
        )

        self.assertEqual(signature(source), before)

    def test_explicit_destination_through_directory_alias(self):
        real = self.root / 'real'
        real.mkdir()

        alias = self.root / 'alias'
        alias.symlink_to(real, target_is_directory=True)

        before = self.signature()

        reviewed = self.custom(
            destination=alias / 'result.zip',
            publication='zip',
        )

        self.assertEqual(
            reviewed.destination,
            real / 'result.zip',
        )

        execute(reviewed, approve(reviewed))

        self.assertTrue(reviewed.destination.is_file())
        self.assertEqual(self.signature(), before)

    def test_destination_alias_retarget_cannot_redirect_publication(self):
        original = self.root / 'original'
        original.mkdir()

        replacement = self.root / 'replacement'
        replacement.mkdir()

        alias = self.root / 'alias'
        alias.symlink_to(original, target_is_directory=True)

        reviewed = self.custom(
            destination=alias / 'result',
        )

        self.assertEqual(
            reviewed.destination,
            original / 'result',
        )

        alias.unlink()
        alias.symlink_to(
            replacement,
            target_is_directory=True,
        )

        execute(reviewed, approve(reviewed))

        self.assertTrue(
            (original / 'result' / 'custom/icon-24x24.png').is_file()
        )

        self.assertFalse((replacement / 'result').exists())

    def test_destination_leaf_symlink_remains_a_collision(self):
        real = self.root / 'real'
        real.mkdir()

        alias = self.root / 'alias'
        alias.symlink_to(real, target_is_directory=True)

        occupied = real / 'result'
        occupied.symlink_to(self.root / 'missing-target')

        before = self.signature()

        with self.assertRaises(FileExistsError):
            self.custom(destination=alias / 'result')

        self.assertTrue(occupied.is_symlink())
        self.assertEqual(self.signature(), before)

    def test_logical_destination_preserved_for_nested_and_multiple_aliases(self):
        real = self.root / 'real'
        real.mkdir()
        first = self.root / 'alias-one'
        first.symlink_to(real, target_is_directory=True)
        nested = self.root / 'alias-nested'
        nested.symlink_to(first, target_is_directory=True)
        second = self.root / 'alias-two'
        second.symlink_to(real, target_is_directory=True)

        plan_a = self.custom(destination=nested / 'result')
        plan_b = self.custom(destination=second / 'result')

        self.assertEqual(plan_a.logical_destination, nested / 'result')
        self.assertEqual(plan_b.logical_destination, second / 'result')
        self.assertEqual(plan_a.destination, real / 'result')
        self.assertEqual(plan_b.destination, real / 'result')
        self.assertEqual(plan_a.parent_binding, plan_b.parent_binding)

        execute(plan_a, approve(plan_a))
        self.assertTrue((real / 'result' / 'custom/icon-24x24.png').is_file())
        # Second alias pointing to the same physical directory detects collision.
        with self.assertRaises(FileExistsError):
            execute(plan_b, approve(plan_b))

    def test_alias_retarget_during_staging_stays_bound_to_canonical_parent(self):
        from unittest.mock import patch
        import kim_icon_core as core

        original = self.root / 'original'
        original.mkdir()
        replacement = self.root / 'replacement'
        replacement.mkdir()
        alias = self.root / 'alias'
        alias.symlink_to(original, target_is_directory=True)

        reviewed = self.custom(destination=alias / 'result')
        self.assertEqual(reviewed.logical_destination, alias / 'result')
        self.assertEqual(reviewed.destination, original / 'result')

        real_generate = core._generate

        def retarget_then_generate(*args, **kwargs):
            alias.unlink()
            alias.symlink_to(replacement, target_is_directory=True)
            return real_generate(*args, **kwargs)

        with patch.object(core, '_generate', side_effect=retarget_then_generate):
            published = execute(reviewed, approve(reviewed))

        self.assertEqual(published, original / 'result')
        self.assertTrue((original / 'result' / 'custom/icon-24x24.png').is_file())
        self.assertFalse((replacement / 'result').exists())
        self.assertEqual(
            [p.name for p in original.iterdir() if p.name.startswith('.kimng-icons-')],
            [],
        )

    def test_broken_circular_and_missing_alias_destinations_rejected(self):
        broken = self.root / 'broken'
        broken.symlink_to(self.root / 'does-not-exist', target_is_directory=True)
        loop_a = self.root / 'loop-a'
        loop_b = self.root / 'loop-b'
        loop_a.symlink_to(loop_b, target_is_directory=True)
        loop_b.symlink_to(loop_a, target_is_directory=True)

        for candidate in (broken, loop_a, self.root / 'missing-dir'):
            with self.subTest(candidate=candidate.name), self.assertRaises((ValueError, OSError)):
                self.custom(destination=candidate / 'result')

    def test_cancellation_through_alias_cleans_staging_and_publishes_nothing(self):
        from kim_process import inspection_context

        real = self.root / 'real'
        real.mkdir()
        alias = self.root / 'alias'
        alias.symlink_to(real, target_is_directory=True)

        reviewed = self.custom(destination=alias / 'result')
        with self.assertRaises(Exception):
            with inspection_context(cancelled=lambda: True):
                execute(reviewed, approve(reviewed))

        self.assertFalse((real / 'result').exists())
        self.assertEqual(list(real.iterdir()), [])

    def custom(self, destination=None, publication='folder'):
        return plan(self.source, Settings(platforms=('custom',), custom_png=((24, 24),)),
                    destination, publication=publication)

    def write_svg(self, body, prefix='', prelude='', viewport='0 0 32 32'):
        vector = self.root / 'art.svg'
        namespace = 'xmlns' + (':' + prefix[:-1] if prefix else '')
        if prefix:
            import re
            body = re.sub(r'<(/?)([a-zA-Z]+)', r'<\1' + prefix + r'\2', body)
        vector.write_text(f'{prelude}<{prefix}svg {namespace}="http://www.w3.org/2000/svg" '
                          f'viewBox="{viewport}">{body}</{prefix}svg>')
        os.utime(vector, ns=(10**18, 15 * 10**17))
        return vector

    @staticmethod
    def qt(data):
        from PySide6.QtGui import QImage
        image = QImage.fromData(data)
        if image.isNull():
            raise ValueError('Qt failed to decode the generated PNG')
        return image

    def assert_no_stage(self):
        self.assertEqual(list(self.root.glob('.kimng-icons-*')), [])


def signature(path):
    info = path.stat()
    return (sha256_noatime(path), info.st_size, info.st_atime_ns,
            info.st_mtime_ns, info.st_ctime_ns)
