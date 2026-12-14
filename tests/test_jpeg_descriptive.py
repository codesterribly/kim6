"""Reviewed metadata edits on synthetic multi-scan and auxiliary JPEGs."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from kim_metadata_execution import JPEGMetadataVerification
from kim_metadata_execution_plan import (
    build_execution_contract, execute_approved_image, qualify_editor_review,
)
from kim_metadata_editor import Draft, FIELD_SPECS, new_destination
from kim_metadata_reader import read_metadata
from kim_jpeg_gainmap import scan


class DescriptiveJPEGTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / 'sample.jpg'
        subprocess.run(['magick', '-size', '64x64', 'gradient:',
                        '-interlace', 'Plane', str(self.source)], check=True)

    def review(self):
        path = str(self.source)
        title = next(s for s in FIELD_SPECS if s.key == 'title')
        draft = Draft('Replace', 'Reviewed title', new_destination(path, title),
                      authorize_new_target=True)
        return qualify_editor_review(build_execution_contract(
            [path], read_metadata([path]), {path: {'title': draft}}))

    def test_progressive_edits_preserve_every_scan_and_table(self):
        before = self.source.read_bytes()
        scans = [s for s in scan(before)[1] if s.marker == 0xda]
        self.assertGreater(len(scans), 1)
        plan = self.review()
        self.assertFalse(plan.blocked)
        execute_approved_image(plan, str(self.source), approved_seal=plan.seal)
        output = Path(plan.images[0].output.path)
        after = output.read_bytes()
        first = next(s for s in scan(after)[1] if s.marker == 0xda)
        self.assertEqual(before[scans[0].start:], after[first.start:])
        table = next(s for s in scan(after)[1] if s.marker == 0xc4 and s.start > first.end)
        for index in (table.end - 1, first.end):
            altered = bytearray(after)
            altered[index] ^= 1
            output.write_bytes(altered)
            with self.assertRaises(ValueError):
                JPEGMetadataVerification(self.source, output, descriptive_edits=['XMP-dc:Title']).verify_encoded()

    def test_hdr_index_relocates_and_gain_bytes_are_preserved(self):
        import kim_jpeg_gainmap as jpeg

        fixture = Path(__file__).parent / 'fixtures/hdr/xmp.jpg'
        source = fixture.read_bytes()
        self.source.write_bytes(source)
        original = jpeg.split_components_full(source)
        plan = self.review()
        self.assertFalse(plan.blocked, plan.images[0].changes)
        execute_approved_image(plan, str(self.source), approved_seal=plan.seal)
        output = Path(plan.images[0].output.path)
        edited = output.read_bytes()
        end, segments = scan(edited)
        _, base, _, primary, secondary = jpeg.mp_index(edited, segments)
        self.assertNotEqual(end, len(original.primary))
        self.assertEqual(primary[1], end)
        self.assertEqual(base + secondary[2], end)
        self.assertEqual(edited[end:], original.gain)
        corrupted = bytearray(edited)
        corrupted[-3] ^= 1
        output.write_bytes(corrupted)
        with self.assertRaisesRegex(ValueError, 'payload changed'):
            JPEGMetadataVerification(self.source, output, descriptive_edits=['XMP-dc:Title']).verify_encoded()

    def test_motion_photo_video_is_preserved_and_substitution_rejected(self):
        from test_hdr_motion_production import _insert_app_segment, _minimal_mp4
        from kim_jpeg_gainmap import XMP

        video = _minimal_mp4()
        xmp = (
            '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
            '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            '<rdf:Description rdf:about="" xmlns:c="http://ns.google.com/photos/1.0/camera/" '
            f'c:MicroVideo="1" c:MicroVideoOffset="{len(video)}"/>'
            '</rdf:RDF></x:xmpmeta>'
        ).encode()
        self.source.write_bytes(_insert_app_segment(self.source.read_bytes(), 0xe1, XMP + xmp) + video)
        plan = self.review()
        self.assertFalse(plan.blocked, plan.images[0].changes)
        execute_approved_image(plan, str(self.source), approved_seal=plan.seal)
        output = Path(plan.images[0].output.path)
        result = output.read_bytes()
        self.assertEqual(result[scan(result)[0]:], video)
        output.write_bytes(result[:-1] + b'!')
        with self.assertRaisesRegex(ValueError, 'payload changed'):
            JPEGMetadataVerification(self.source, output, descriptive_edits=['XMP-dc:Title']).verify_encoded()

    def test_review_blocks_unqualified_sources(self):
        from test_camera_jpeg_preservation import _build_valid_c2pa_app11, _segment
        import kim_jpeg_gainmap as jpeg

        plain = self.source.read_bytes()
        hdr = (Path(__file__).parent / 'fixtures/hdr/xmp.jpg').read_bytes()
        end, segments = scan(hdr)
        _, base, order, _, _, entry = jpeg._mp_index_with_offset(hdr, segments)
        import struct
        corrupt = bytearray(hdr)
        struct.pack_into(order + 'I', corrupt, base + entry + 24, end - base + 1)
        cases = (
            (plain + b'private', 'auxiliary'),
            (plain[:-4], 'EOI'),
            (bytes(corrupt), 'MPF'),
        )
        for data, reason in cases:
            with self.subTest(reason=reason):
                self.source.write_bytes(data)
                plan = self.review()
                self.assertTrue(plan.blocked)
                self.assertIsNone(plan.images[0].output)
                self.assertIn(reason, str(plan.images[0].changes))
                with self.assertRaises(ValueError):
                    execute_approved_image(plan, str(self.source), approved_seal=plan.seal)

    def test_review_authorizes_only_recognized_credential_loss(self):
        from dataclasses import replace
        from test_camera_jpeg_preservation import (
            _build_valid_c2pa_app11, _segment,
        )
        from kim_jpeg_descriptive import (
            descriptive_reference, CREDENTIAL_DISCLOSURE,
        )
        from kim_metadata_execution_plan import (
            _seal, editor_review_rows, open_execution_session,
        )

        plain = self.source.read_bytes()
        signed = (
            plain[:2]
            + _segment(0xeb, _build_valid_c2pa_app11())
            + plain[2:]
        )
        self.source.write_bytes(signed)

        reference, removed, _ = descriptive_reference(signed)
        self.assertTrue(removed)
        self.assertEqual(reference, plain)

        plan = self.review()
        self.assertFalse(plan.blocked, plan.images[0].changes)
        self.assertTrue(plan.images[0].c2pa_removed)
        self.assertIsNotNone(plan.images[0].output)

        rows = editor_review_rows(
            plan, read_metadata([str(self.source)])
        )
        self.assertTrue(any(
            row.get("preservation_warning") == CREDENTIAL_DISCLOSURE
            for row in rows
        ))

        altered = replace(
            plan,
            images=(replace(plan.images[0], c2pa_removed=False),),
        )
        with self.assertRaises(ValueError):
            open_execution_session(
                altered, approved_seal=plan.seal
            )

        unapproved = replace(
            altered, seal=_seal(altered.images)
        )
        with self.assertRaises(ValueError):
            execute_approved_image(
                unapproved, str(self.source),
                approved_seal=unapproved.seal,
            )

        self.assertFalse(Path(plan.images[0].output.path).exists())
        self.assertEqual(self.source.read_bytes(), signed)

    def test_extended_xmp_reference_and_original_chunks_survive_edit(self):
        import hashlib
        import struct
        import kim_jpeg_gainmap as jpeg
        from test_camera_jpeg_preservation import _segment

        extension = (
            b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
            b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            b'<rdf:Description rdf:about="" xmlns:c="http://ns.adobe.com/xap/1.0/" '
            b'c:Label="synthetic"/></rdf:RDF></x:xmpmeta>'
        )
        guid = hashlib.md5(extension).hexdigest().upper().encode()
        main = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Test toolkit">'
                b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                b'<rdf:Description xmlns:n="http://ns.adobe.com/xmp/note/" '
                b'n:HasExtendedXMP="' + guid + b'"/></rdf:RDF></x:xmpmeta>')
        chunks = b''.join(
            _segment(0xe1, jpeg.EXTENDED_XMP + guid + struct.pack('>II', len(extension), offset)
                     + extension[offset:offset + 140])
            for offset in range(0, len(extension), 140)
        )
        image = self.source.read_bytes()
        self.source.write_bytes(image[:2] + _segment(0xe1, jpeg.XMP + main) + chunks + image[2:])
        plan = self.review()
        self.assertFalse(plan.blocked, plan.images[0].changes)
        execute_approved_image(plan, str(self.source), approved_seal=plan.seal)
        output = Path(plan.images[0].output.path).read_bytes()
        self.assertIn(chunks, output)
        packet = jpeg.locate(output, scan(output)[1], 0xe1, jpeg.XMP, True)
        self.assertEqual(guid, jpeg.extended_xmp_guid(jpeg.payload(output, packet, jpeg.XMP)))

        self.source.write_bytes(self.source.read_bytes().replace(b'c:Label="synthetic"', b'c:Label="synthetiX"'))
        rejected = self.review()
        self.assertTrue(rejected.blocked)
        self.assertIn('checksum', str(rejected.images[0].changes))
