"""Portable metadata on Custom AVIF/HEIC derivatives; native payloads stay intact."""
import copy
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import kim_convert
import kim_image_encoding as enc
import kim_preview as preview
from kim_heic_native import Container
from kim_isobmff_verify import UnsafeBMFF, verify, verify_descriptive_attachment
from kim_metadata_reader import embedded_fields
from kim_process import source_token
from test_png_encoder_depth import magick, pixels
from test_tiff_encoder_controls import protected_bytes, snapshot

TAGS = ('-EXIF:all', '-XMP:all', '-n')
ASSIGNMENTS = (
    '-EXIF:Make=Canon', '-EXIF:Model=EOS 6D',
    '-EXIF:Artist=Photographer', '-EXIF:Copyright=Capture rights',
    '-EXIF:DateTimeOriginal=2026:06:10 16:15:36',
    '-EXIF:OffsetTimeOriginal=-04:00', '-EXIF:ExposureTime=1/125',
    '-EXIF:FNumber=5.6', '-EXIF:ISO=400', '-EXIF:LensModel=50mm',
    '-EXIF:GPSLatitude=42.12345', '-EXIF:GPSLatitudeRef=N',
    '-EXIF:GPSLongitude=71.23456', '-EXIF:GPSLongitudeRef=W',
    '-EXIF:GPSAltitude=31.25', '-EXIF:GPSAltitudeRef#=0',
    '-EXIF:Orientation#=6', '-EXIF:ExifImageWidth=74', '-EXIF:ExifImageHeight=56',
    '-XMP-dc:Title=Capture', '-XMP-dc:Title-fr=Essai',
    '-XMP-dc:Description=Description', '-XMP-dc:Description-fr=Description française',
    '-XMP-dc:Creator=First creator', '-XMP-dc:Creator+=Second creator',
    '-XMP-dc:Subject=First keyword', '-XMP-dc:Subject+=Second keyword',
    '-XMP-dc:Rights=Rights', '-XMP-xmpRights:UsageTerms=Terms',
    '-XMP-xmpRights:UsageTerms-fr=Conditions',
    '-XMP-iptcExt:LocationShownCity=Boston',
    '-XMP-iptcExt:LocationShownCountryName=United States',
    '-XMP-exif:GPSLatitude=42.12345', '-XMP-exif:GPSLongitude=-71.23456',
    '-XMP-tiff:Orientation#=6', '-XMP-tiff:ImageWidth=74', '-XMP-tiff:ImageHeight=56',
    '-XMP-dc:Format=image/jpeg', '-IPTC:Keywords=Native IPTC only',
)


def values(path):
    return enc.heif_portable_metadata(embedded_fields(path, TAGS))


def facts(path):
    return {key.split(':')[0] + ':' + key.split(':')[-1]: value
            for key, value in embedded_fields(path, TAGS)}


class PortableMetadataPolicy(unittest.TestCase):
    def test_group_language_duplicate_and_unsupported_metadata(self):
        self.assertEqual(enc.heif_portable_metadata([
            ('GPS:Copy1:GPSLatitude', 42.0), ('GPS:Copy2:GPSLatitude', 41.0),
            ('XMP-dc:Title-fr', 'Essai'), ('IFD0:Copyright', 'Rights'),
            ('IPTC:Keywords', 'Native IPTC'), ('IFD1:ThumbnailImage', 'Old image'),
            ('ExifIFD:ExifImageWidth', 100), ('XMP-GCamera:MotionPhoto', 1),
            ('XMP-tiff:Orientation', 6), ('XMP-dc:Format', 'image/jpeg'),
            ('XMP-iptcExt:ImageRegion', [{'RegionBoundary': 'Old geometry'}]),
        ]), {'GPS:GPSLatitude': [42.0, 41.0], 'XMP-dc:Title-fr': ['Essai'],
             'IFD0:Copyright': ['Rights']})

    def test_metadata_advisory_is_scoped(self):
        warning = '[minor] Text/EXIF chunk(s) found after PNG IDAT (may be ignored by some readers) [x3]'
        enc.validate_heif_metadata_warnings([warning], 'PNG')
        for warnings, fmt in [([warning], 'JPEG'), (['Corrupt EXIF data'], 'PNG')]:
            with self.subTest(fmt=fmt), self.assertRaises(ValueError):
                enc.validate_heif_metadata_warnings(warnings, fmt)


class HeifMetadataAttachment(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='kimng-heif-metadata-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'capture.jpg'
        magick('-size', '74x56', 'gradient:red-blue', '-quality', '92', self.source)
        subprocess.run(['exiftool', '-overwrite_original', *ASSIGNMENTS, str(self.source)],
                       check=True, capture_output=True)
        self.expected = values(self.source)
        self.before = snapshot(self.source)
        self.assertIn('GPS:GPSLatitude', self.expected)
        self.assertIn('XMP-dc:Title-fr', self.expected)
        self.assertIn('XMP-iptcExt:LocationShown', self.expected)
        self.assertEqual(self.expected['XMP-dc:Subject'], [['First keyword', 'Second keyword']])

    def stage(self, fmt):
        target = self.root / ('staged.' + fmt)
        raster = self.root / 'pixels.png'
        magick('-size', '56x74', 'gradient:red-blue', '-strip', 'PNG24:' + str(raster))
        try:
            command = enc.heif_backend(fmt.upper())
        except ValueError as exc:
            self.skipTest(str(exc))
        subprocess.run([*command, '-q', '85', '-o', str(target), str(raster)],
                       check=True, capture_output=True)
        return target

    def restore(self, target, fmt, source=None, identity=None):
        source = source or self.source
        enc.restore_heif_metadata(source, identity or source_token(source.lstat()),
                                  target, fmt.upper(), (56, 74), 90,
                                  source_format='PNG' if source.suffix == '.png' else 'JPEG')

    def check_metadata(self, target):
        self.assertEqual(values(target), self.expected)
        self.assertEqual(snapshot(self.source), self.before)
        observed = facts(target)
        for key, value in (
            ('IFD0:Orientation', 1), ('ExifIFD:ExifImageWidth', 56),
            ('ExifIFD:ExifImageHeight', 74), ('XMP-tiff:Orientation', 1),
            ('XMP-tiff:ImageWidth', 56), ('XMP-tiff:ImageHeight', 74),
        ):
            self.assertEqual(observed[key], value)
        self.assertNotIn('XMP-dc:Format', observed)
        self.assertFalse(embedded_fields(target, ['-IPTC:all']))

    def test_actual_avif_and_heic_attachment(self):
        for fmt in ('avif', 'heic'):
            with self.subTest(fmt=fmt):
                target = self.stage(fmt)
                original = protected_bytes(target)
                original_pixels = pixels(target, '8')
                self.restore(target, fmt)
                self.check_metadata(target)
                self.assertEqual(pixels(target, '8'), original_pixels)
                encoded = protected_bytes(target)
                name = 'avif' if fmt == 'avif' else 'heif'
                verify_descriptive_attachment(original, encoded, name)
                # The existing metadata-edit verifier must remain strict.
                with self.assertRaises(UnsafeBMFF):
                    verify(original, encoded, name)
                inv = Container(encoded).inventory
                image = next(item for item in inv.items if item.item_id == inv.primary)
                bad = bytearray(encoded)
                bad[image.extents[0][0]] ^= 1
                with self.assertRaises(UnsafeBMFF):
                    verify_descriptive_attachment(original, bytes(bad), name)
                with self.assertRaises(ValueError):
                    verify_descriptive_attachment(original, encoded.replace(b'cdsc', b'auxl', 1), name)
                self.assertFalse(list(self.root.glob('.kimng-heif-metadata.*')))

    def test_dropped_metadata_refuses_stage_replacement(self):
        for fmt in ('avif', 'heic'):
            with self.subTest(fmt=fmt):
                target = self.stage(fmt)
                before = protected_bytes(target)
                real = enc.run_protected_image_encoder
                def drop_date(source, identity, args, **kwargs):
                    if args[0] == 'exiftool':
                        args = [arg for arg in args if arg != '-ExifIFD:DateTimeOriginal']
                    return real(source, identity, args, **kwargs)
                with patch.object(enc, 'run_protected_image_encoder', side_effect=drop_date):
                    with self.assertRaisesRegex(ValueError, 'metadata retention differs.*DateTimeOriginal'):
                        self.restore(target, fmt)
                self.assertEqual(protected_bytes(target), before)
                self.assertEqual(snapshot(self.source), self.before)
                self.assertFalse(list(self.root.glob('.kimng-heif-metadata.*')))

    def test_metadata_free_source_and_source_identity(self):
        source = self.root / 'no-metadata.png'
        magick('-size', '56x74', 'gradient:red-blue', source)
        before = snapshot(source)
        target = self.stage('avif')
        stage_before = protected_bytes(target)
        self.restore(target, 'avif', source)
        self.assertEqual(protected_bytes(target), stage_before)
        self.assertEqual(snapshot(source), before)
        stale = source_token(source.lstat())
        source.write_bytes(b'replaced source')
        with self.assertRaisesRegex(ValueError, 'Source changed'):
            self.restore(target, 'avif', source, stale)
        self.assertEqual(protected_bytes(target), stage_before)

    def test_reviewed_custom_native_conversion(self):
        for fmt in ('avif', 'heic'):
            with self.subTest(fmt=fmt):
                try:
                    enc.heif_backend(fmt.upper())
                except ValueError as exc:
                    self.skipTest(str(exc))
                req = kim_convert.parse_convert_args([
                    '--format', fmt, '--heif-depth', '10', '--heif-quality', '85',
                    '--', str(self.source)])
                cfg = kim_convert._build_convert_config(fmt, req)
                plan = preview.build_plan('convert', 'create', [str(self.source)],
                                          cfg, [str(self.source.with_suffix('.' + fmt))])
                entry = plan['entries'][0]
                self.assertEqual(entry['status'], 'change', entry)
                self.assertIn('portable EXIF, GPS and XMP', ' '.join(entry['warnings']))
                self.assertNotIn('omits other metadata', ' '.join(entry['warnings']))
                approved = preview.convert_approval_plan(plan)
                request = dict(operation='convert', policy='create', sources=[str(self.source)],
                               config=copy.deepcopy(cfg), destination='')
                target = Path(approved['entries'][0]['target'])
                result = enc.execute_reviewed_image_batch(approved, expected_request=request)
                self.assertTrue(result[0]['ok'], result)
                self.check_metadata(target)
                enc.verify_heif_depth(target, fmt.upper(), '10')
                self.assertFalse(list(self.root.glob('.kimng-stage.*')))


if __name__ == '__main__':
    unittest.main()
