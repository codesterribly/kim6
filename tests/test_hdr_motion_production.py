"""Focused production tests for Phases 1-4: Rotate/Flip HDR preservation,
Samsung SEF HDR, Pixel HDR layouts & ISO/XMP precedence, and Motion Photo layouts.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

SRC_BIN = Path(__file__).resolve().parents[1] / "src" / "bin"
if str(SRC_BIN) not in sys.path:
    sys.path.insert(0, str(SRC_BIN))

import kim_jpeg_gainmap as gm
import kim_jpeg_lossless as jl
from kim_destination import publish_reviewed_derivative
import kim_preview
from kim_destination import verify_entry
from kim_plan_validation import verify_dependencies
import kim_samsung_sef as sef

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "hdr"


def _minimal_mp4() -> bytes:
    """Build a minimal valid ISO BMFF MP4 (ftyp + moov + mdat) for Motion Photo tests."""
    ftyp = struct.pack(">I", 20) + b"ftypisom\x00\x00\x02\x00isom"
    moov = struct.pack(">I", 16) + b"moov" + struct.pack(">I", 8) + b"mvhd"
    mdat = struct.pack(">I", 16) + b"mdat" + b"01234567"
    return ftyp + moov + mdat


def _make_plain_jpeg(path: Path, width: int = 64, height: int = 48, *, color: str = "steelblue") -> bytes:
    subprocess.run(
        ["magick", "-size", f"{width}x{height}", f"xc:{color}", "-quality", "92", str(path)],
        check=True,
    )
    return path.read_bytes()


def _insert_app_segment(jpeg: bytes, marker: int, payload: bytes) -> bytes:
    seg = bytes([0xFF, marker]) + struct.pack(">H", len(payload) + 2) + payload
    return jpeg[:2] + seg + jpeg[2:]


def _build_sef_suffix(records: list[tuple[int, str, bytes]], version: int = 107) -> bytes:
    body = bytearray()
    offsets = []
    for tag, name, val in records:
        name_b = name.encode("utf-8")
        rec = struct.pack("<HHI", 0, tag, len(name_b)) + name_b + val
        offsets.append((tag, len(body), len(rec)))
        body.extend(rec)
    dir_start = len(body)
    directory = bytearray()
    directory.extend(b"SEFH")
    directory.extend(struct.pack("<II", version, len(records)))
    for tag, rec_off, rec_len in offsets:
        neg_off = dir_start - rec_off
        directory.extend(struct.pack("<HHII", 0, tag, neg_off, rec_len))
    return bytes(body) + bytes(directory) + struct.pack("<I", len(directory)) + b"SEFT"


class Phase1RotateFlipAndAliasTests(unittest.TestCase):
    def test_flip_directory_alias_guard_and_publish_derivative_preserves_original(self):
        """Regression test for ordinary Flip failure inside a symlinked directory alias."""
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        import kim_action_dialog as kad

        app = QApplication.instance() or QApplication([])
        _ = app
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            real_dir = td_path / "real"
            real_dir.mkdir()
            alias_dir = td_path / "alias"
            alias_dir.symlink_to(real_dir)

            src = real_dir / "sample.jpg"
            _make_plain_jpeg(src, 64, 48)
            before_sha = hashlib.sha256(src.read_bytes()).hexdigest()
            before_st = os.lstat(src)

            alias_src = str(alias_dir / "sample.jpg")
            alias_cand = str(alias_dir / "sample_flipped_horizontal.jpg")
            dlg = kad.TransformBatchDialog([alias_src], "flop", candidates={alias_src: alias_cand})
            plan, review_rows, errors = dlg.build_review_plan()

            self.assertIsNotNone(plan)
            self.assertEqual(errors, [])
            self.assertEqual(review_rows[0]["preservation_class"], "Ready")

            plan_path = td_path / "preview.approved"
            kim_preview.save_plan(plan_path, plan)
            from kim_image_encoding import verify_reviewed_transform
            verify_reviewed_transform(plan)

            target = plan["entries"][0]["target"]
            self.assertTrue(target.startswith(str(alias_dir)))

            # Guard and publish-derivative must both succeed for logical alias path
            import json
            loaded = json.loads(plan_path.read_text(encoding="utf-8"))
            verify_dependencies(loaded)
            checked_target = kim_preview.approved_path(loaded, target)
            checked_entry = next(
                e for e in loaded["entries"] if e.get("target") == checked_target
            )
            verify_entry(checked_entry)

            stage_dir = real_dir / ".kimng-stage.test01"
            stage_dir.mkdir(mode=0o700)
            os.chmod(stage_dir, 0o700)
            stage = stage_dir / "output.jpg"
            w, h = jl.execute_lossless_transform(
                plan["entries"][0]["source"], stage, "-flop",
                expected_identity=tuple(plan["entries"][0]["identity"]),
            )
            self.assertEqual((w, h), (64, 48))

            verify_dependencies(loaded)
            pub_target = kim_preview.approved_path(loaded, target)
            pub_source = kim_preview.approved_path(loaded, alias_src)
            matches = [
                e for e in loaded["entries"]
                if e["source"] == pub_source
                and e["target"] == pub_target
                and e["status"] == "change"
                and e["publication"] == "create"
            ]
            self.assertEqual(len(matches), 1)
            publish_reviewed_derivative(matches[0], str(stage))
            self.assertTrue(Path(target).is_file())

            # Original SHA-256, size, atime, mtime, ctime unchanged
            after_st = os.lstat(src)
            self.assertEqual(hashlib.sha256(src.read_bytes()).hexdigest(), before_sha)
            self.assertEqual(
                (after_st.st_size, after_st.st_atime_ns, after_st.st_mtime_ns, after_st.st_ctime_ns),
                (before_st.st_size, before_st.st_atime_ns, before_st.st_mtime_ns, before_st.st_ctime_ns),
            )

    def test_ordinary_rotate_and_flip_preserve_hdr_and_block_custom_angle(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src = td_path / "dual.jpg"
            src.write_bytes((FIXTURES / "dual.jpg").read_bytes())

            # Orthogonal rotate -> preserved Ready
            plan_90 = jl.plan_lossless_transform(src, "-rotate", "90")
            self.assertEqual(plan_90.method, "preserved")
            self.assertEqual(plan_90.preservation_class, "Ready")
            self.assertIsNotNone(plan_90.preservation)

            out = td_path / "rotated.jpg"
            w, h = jl.execute_preserved_transform(src, out, plan_90.preservation, plan_90.exif_orientation)
            self.assertEqual((w, h), (384, 640))
            gm.verify(out.read_bytes(), plan_90.preservation)

            # Custom angle on HDR -> Blocked (never silently downgrade HDR)
            plan_custom = jl.plan_lossless_transform(src, "-rotate", "15")
            self.assertEqual(plan_custom.method, "blocked")
            self.assertEqual(plan_custom.preservation_class, "Blocked")
            self.assertIn("Custom angle", plan_custom.blocked_reason)

    def test_embedded_exif_thumbnail_regenerated_and_verified_for_non_mcu_thumb(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src = td_path / "with_thumb.jpg"
            thumb = td_path / "thumb.jpg"
            _make_plain_jpeg(src, 128, 96)
            # Non-MCU-aligned thumbnail (53x37) forces ImageMagick fallback in thumbnail normalizer
            _make_plain_jpeg(thumb, 53, 37, color="orange")
            subprocess.run(
                ["exiftool", "-overwrite_original", f"-EXIF:ThumbnailImage<={thumb}", str(src)],
                check=True,
                stdout=subprocess.DEVNULL,
            )

            out = td_path / "out.jpg"
            w, h = jl.execute_lossless_transform(src, out, "-rotate", "90")
            self.assertEqual((w, h), (96, 128))

            ext = subprocess.run(
                ["exiftool", "-b", "-EXIF:ThumbnailImage", str(out)],
                capture_output=True,
                check=True,
            )
            th = jl._parse_jpeg_header_bytes(ext.stdout)
            self.assertIsNotNone(th)
            self.assertEqual((th.width, th.height), (37, 53))


class Phase2SamsungSEFTests(unittest.TestCase):
    def test_samsung_sef_hdr_lossless_and_full_frame_reencode_integration(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            # Use dual.jpg (640x384 primary, 160x96 gain) + SEF v107 suffix
            base_dual = (FIXTURES / "dual.jpg").read_bytes()
            sef_suffix = _build_sef_suffix([
                (2561, "Image_UTC_Data", b"1764707775000"),
                (3282, "Photo_HDR_Info", b"\x01\x00\x00\x00"),
            ])
            src = td_path / "s24_synth.jpg"
            src.write_bytes(base_dual + sef_suffix)

            plan = jl.plan_lossless_transform(src, "-rotate", "90")
            self.assertEqual(plan.method, "preserved")
            self.assertEqual(plan.preservation["container_type"], "samsung_sef_hdr")
            self.assertTrue(plan.preservation["samsung_sef"])
            self.assertEqual(plan.preservation_class, "Ready")

            out = td_path / "s24_rot90.jpg"
            w, h = jl.execute_preserved_transform(src, out, plan.preservation, plan.exif_orientation)
            self.assertEqual((w, h), (384, 640))
            parts = sef.split_samsung_hdr(out.read_bytes())
            self.assertEqual(parts.sef_suffix, sef_suffix)
            self.assertEqual(len(parts.inventory.components), 2)

    def test_corrupt_sef_trailer_is_blocked_with_specific_reason(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            base_dual = (FIXTURES / "dual.jpg").read_bytes()
            bad_sef = b"\x00" * 24 + b"SEFT"
            src = td_path / "bad_sef.jpg"
            src.write_bytes(base_dual + bad_sef)

            plan = jl.plan_lossless_transform(src, "-rotate", "90")
            self.assertEqual(plan.method, "blocked")
            self.assertEqual(plan.preservation_class, "Blocked")
            self.assertIn("SEF", plan.blocked_reason)


class Phase3PixelHDRLayoutsTests(unittest.TestCase):
    def test_iso_xmp_rational_quantization_drift_accepted_as_ready(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            raw = (FIXTURES / "dual.jpg").read_bytes()
            base, gain = gm.split(raw)
            # Nudge GainMapMax in gain XMP by 5e-5 (well within 1/1000000 or 1/4096 quantization)
            gs = gm.scan(gain)[1]
            g_iso_seg = gm.locate(gain, gs, 0xE2, gm.ISO, True)
            g_xmp_seg = gm.locate(gain, gs, 0xE1, gm.XMP, True)
            # Rebuild ISO with denominator 4096 to mirror real Pixel quantization
            iso_vals = gm.iso_parameters(gm.payload(gain, g_iso_seg, gm.ISO))[0]
            low, high, gamma, sdr, hdr, cap_min, cap_max = iso_vals
            q_high = round(high * 4096)
            q_cap_max = round(cap_max * 4096)
            iso_body = (
                b"\x00\x00\x00\x00\x40"
                + struct.pack(">II", round(cap_min * 4096), 4096)
                + struct.pack(">II", q_cap_max, 4096)
                + struct.pack(">iI", round(low * 4096), 4096)
                + struct.pack(">iI", q_high, 4096)
                + struct.pack(">II", round(gamma * 4096), 4096)
                + struct.pack(">iI", round(sdr * 4096), 4096)
                + struct.pack(">iI", round(hdr * 4096), 4096)
            )
            full_iso = gm.ISO + iso_body
            new_gain = (
                gain[:g_iso_seg.start]
                + b"\xff\xe2" + struct.pack(">H", len(full_iso) + 2) + full_iso
                + gain[g_iso_seg.end:]
            )
            rebuilt = gm.rebuild(base, new_gain, len(gain))
            src = td_path / "quantized_dual.jpg"
            src.write_bytes(rebuilt)

            plan = gm.plan(src, "rotate_90")
            self.assertFalse(plan["iso_xmp_reconciled"])
            self.assertEqual(plan["disclosures"], [])

    def test_conflicting_single_channel_iso_xmp_reconciled_with_partial_disclosure(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            raw = (FIXTURES / "dual.jpg").read_bytes()
            base, gain = gm.split(raw)
            gs = gm.scan(gain)[1]
            g_xmp_seg = gm.locate(gain, gs, 0xE1, gm.XMP, True)
            bad_xmp = gm._format_reconciled_hdrgm_xmp((0.0, 5.5, 1.0, 0.015625, 0.015625, 0.0, 5.5))
            full_xmp = gm.XMP + bad_xmp
            new_gain = (
                gain[:g_xmp_seg.start]
                + b"\xff\xe1" + struct.pack(">H", len(full_xmp) + 2) + full_xmp
                + gain[g_xmp_seg.end:]
            )
            # Patch primary MPF and XMP directly for test fixture
            end, bs = gm.scan(base)
            s_xmp, pkt = gm.directory(base, bs, len(gain), 0)
            pkt2 = gm._update_gainmap_xmp_length(pkt, len(gain), len(new_gain))
            p_full = gm.XMP + pkt2
            base2 = base[:s_xmp.start] + b"\xff\xe1" + struct.pack(">H", len(p_full) + 2) + p_full + base[s_xmp.end:]
            _, bs2 = gm.scan(base2)
            _, t, order, _, _, eoff = gm._mp_index_with_offset(base2, bs2)
            b_arr = bytearray(base2)
            struct.pack_into(order + "I", b_arr, t + eoff + 4, len(base2))
            struct.pack_into(order + "II", b_arr, t + eoff + 20, len(new_gain), len(base2) - t)
            src = td_path / "conflict_single.jpg"
            src.write_bytes(bytes(b_arr) + new_gain)

            plan = gm.plan(src, "rotate_90")
            self.assertTrue(plan["iso_xmp_reconciled"])
            self.assertTrue(any("reconciled" in d.lower() for d in plan["disclosures"]))

            out = td_path / "reconciled.jpg"
            gm.execute(src, out, plan, 1)
            # Reconciled output must now pass strict inspect_container without reconciliation!
            gm.inspect_container(out.read_bytes())

    def test_child_element_xmp_directory_and_benign_app11_supported(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            raw = (FIXTURES / "xmp.jpg").read_bytes()
            base, gain = gm.split(raw)
            _, bs = gm.scan(base)
            s_xmp = gm.locate(base, bs, 0xE1, gm.XMP, True)
            child_xmp = (
                '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
                '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                '<rdf:Description rdf:about="" '
                'xmlns:Container="http://ns.google.com/photos/1.0/container/" '
                'xmlns:Item="http://ns.google.com/photos/1.0/container/item/">'
                '<Container:Directory><rdf:Seq>'
                '<rdf:li rdf:parseType="Resource"><Container:Item rdf:parseType="Resource">'
                '<Item:Mime>image/jpeg</Item:Mime><Item:Semantic>Primary</Item:Semantic>'
                '<Item:Length>0</Item:Length><Item:Padding>0</Item:Padding>'
                '</Container:Item></rdf:li>'
                '<rdf:li rdf:parseType="Resource"><Container:Item rdf:parseType="Resource">'
                '<Item:Mime>image/jpeg</Item:Mime><Item:Semantic>GainMap</Item:Semantic>'
                f'<Item:Length>{len(gain)}</Item:Length><Item:Padding>0</Item:Padding>'
                '</Container:Item></rdf:li>'
                '</rdf:Seq></Container:Directory>'
                '</rdf:Description></rdf:RDF></x:xmpmeta>'
            ).encode("utf-8")
            p_full = gm.XMP + child_xmp
            base2 = base[:s_xmp.start] + b"\xff\xe1" + struct.pack(">H", len(p_full) + 2) + p_full + base[s_xmp.end:]
            # Add benign 2-byte Pixel APP11
            base2 = _insert_app_segment(base2, 0xEB, b"\x00\x00")
            rebuilt = gm.rebuild(base2, gain, len(gain))
            src = td_path / "child_xmp.jpg"
            src.write_bytes(rebuilt)

            plan = gm.plan(src, "rotate_90")
            self.assertEqual(plan["representation"], "Ultra HDR XMP")
            out = td_path / "child_out.jpg"
            gm.execute(src, out, plan, 1)
            gm.verify(out.read_bytes(), plan)


class Phase4MotionPhotoLayoutsTests(unittest.TestCase):
    def test_legacy_microvideo_motion_photo_preserved_with_disclosure(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            base_path = td_path / "base.jpg"
            base = _make_plain_jpeg(base_path, 64, 48)
            mp4 = _minimal_mp4()
            mv_xmp = (
                '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
                '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                '<rdf:Description rdf:about="" '
                'xmlns:GCamera="http://ns.google.com/photos/1.0/camera/" '
                'GCamera:MicroVideo="1" GCamera:MicroVideoVersion="1" '
                f'GCamera:MicroVideoOffset="{len(mp4)}"/>'
                '</rdf:RDF></x:xmpmeta>'
            ).encode("utf-8")
            base_with_xmp = _insert_app_segment(base, 0xE1, gm.XMP + mv_xmp)
            src = td_path / "MVIMG_legacy.jpg"
            src.write_bytes(base_with_xmp + mp4)

            plan = jl.plan_lossless_transform(src, "-rotate", "90")
            self.assertEqual(plan.method, "preserved")
            self.assertEqual(plan.preservation_class, "Partial")
            self.assertEqual(plan.preservation["container_type"], "microvideo")
            self.assertEqual(plan.preservation["motion_sha256"], hashlib.sha256(mp4).hexdigest())
            self.assertTrue(any("video" in w.lower() for w in plan.warnings))

            out = td_path / "MVIMG_rot90.jpg"
            w, h = jl.execute_preserved_transform(src, out, plan.preservation, plan.exif_orientation)
            self.assertEqual((w, h), (48, 64))
            self.assertEqual(gm.motion_video(out.read_bytes()), mp4)

    def test_modern_motion_photo_without_gainmap_and_with_padding(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            base = _make_plain_jpeg(td_path / "base.jpg", 64, 48)
            mp4 = _minimal_mp4()
            pad = b"\x00\x00\x00\x00"
            mp_xmp = (
                '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
                '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                '<rdf:Description rdf:about="" '
                'xmlns:GCamera="http://ns.google.com/photos/1.0/camera/" '
                'xmlns:Container="http://ns.google.com/photos/1.0/container/" '
                'xmlns:Item="http://ns.google.com/photos/1.0/container/item/" '
                'GCamera:MotionPhoto="1" GCamera:MotionPhotoVersion="1">'
                '<Container:Directory><rdf:Seq>'
                f'<rdf:li rdf:parseType="Resource"><Container:Item Item:Semantic="Primary" Item:Mime="image/jpeg" Item:Padding="{len(pad)}"/></rdf:li>'
                f'<rdf:li rdf:parseType="Resource"><Container:Item Item:Semantic="MotionPhoto" Item:Mime="video/mp4" Item:Length="{len(mp4)}"/></rdf:li>'
                '</rdf:Seq></Container:Directory>'
                '</rdf:Description></rdf:RDF></x:xmpmeta>'
            ).encode("utf-8")
            src = td_path / "modern_mp.jpg"
            src.write_bytes(_insert_app_segment(base, 0xE1, gm.XMP + mp_xmp) + pad + mp4)

            plan = jl.plan_lossless_transform(src, "-flop")
            self.assertEqual(plan.method, "preserved")
            self.assertEqual(plan.preservation_class, "Partial")
            self.assertEqual(plan.preservation["container_type"], "motion_photo")

            out = td_path / "modern_mp_flop.jpg"
            w, h = jl.execute_preserved_transform(src, out, plan.preservation, plan.exif_orientation)
            self.assertEqual((w, h), (64, 48))
            self.assertEqual(gm.motion_video(out.read_bytes()), mp4)

    def test_hdr_motion_photo_alternative_order_primary_motion_gainmap(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            raw = (FIXTURES / "xmp.jpg").read_bytes()
            base, gain = gm.split(raw)
            mp4 = _minimal_mp4()

            _, bs = gm.scan(base)
            s_xmp = gm.locate(base, bs, 0xE1, gm.XMP, True)
            alt_xmp = (
                '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
                '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                '<rdf:Description rdf:about="" '
                'xmlns:GCamera="http://ns.google.com/photos/1.0/camera/" '
                'xmlns:Container="http://ns.google.com/photos/1.0/container/" '
                'xmlns:Item="http://ns.google.com/photos/1.0/container/item/" '
                'GCamera:MotionPhoto="1" GCamera:MotionPhotoVersion="1">'
                '<Container:Directory><rdf:Seq>'
                '<rdf:li rdf:parseType="Resource"><Container:Item Item:Semantic="Primary" Item:Mime="image/jpeg"/></rdf:li>'
                f'<rdf:li rdf:parseType="Resource"><Container:Item Item:Semantic="MotionPhoto" Item:Mime="video/mp4" Item:Length="{len(mp4)}"/></rdf:li>'
                f'<rdf:li rdf:parseType="Resource"><Container:Item Item:Semantic="GainMap" Item:Mime="image/jpeg" Item:Length="{len(gain)}"/></rdf:li>'
                '</rdf:Seq></Container:Directory>'
                '</rdf:Description></rdf:RDF></x:xmpmeta>'
            ).encode("utf-8")
            p_full = gm.XMP + alt_xmp
            base2 = base[:s_xmp.start] + b"\xff\xe1" + struct.pack(">H", len(p_full) + 2) + p_full + base[s_xmp.end:]
            _, bs2 = gm.scan(base2)
            _, t, order, _, _, eoff = gm._mp_index_with_offset(base2, bs2)
            b_arr = bytearray(base2)
            struct.pack_into(order + "I", b_arr, t + eoff + 4, len(base2))
            struct.pack_into(order + "II", b_arr, t + eoff + 20, len(gain), len(base2) + len(mp4) - t)

            src = td_path / "alt_order.jpg"
            src.write_bytes(bytes(b_arr) + mp4 + gain)

            plan = gm.plan(src, "rotate_90")
            self.assertEqual(plan["container_type"], "ultrahdr_motion")
            self.assertEqual(plan["motion_sha256"], hashlib.sha256(mp4).hexdigest())

            out = td_path / "alt_order_rot90.jpg"
            gm.execute(src, out, plan, 1)
            layout = gm.split_components_full(out.read_bytes())
            self.assertEqual(layout.order, ("Primary", "MotionPhoto", "GainMap"))
            self.assertEqual(layout.video, mp4)


if __name__ == "__main__":
    unittest.main()
