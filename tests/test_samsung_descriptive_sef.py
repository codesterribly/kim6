"""Synthetic regression coverage for qualified descriptive Samsung SEF."""

import struct
import unittest

from kim_samsung_sef import (
    SEFError,
    descriptive_sef_suffix,
)


RECORDS = (
    (0x0A01, b"Image_UTC_Data", b"1752340967000"),
    (0x0AA1, b"MCC_Data", b"310"),
    (0x0C61, b"Camera_Capture_Mode_Info", b"1"),
)


def build_suffix(records=RECORDS, version=107):
    """Construct the supported record and directory representation."""
    body = bytearray()
    entries = []

    for tag, name, value in records:
        offset = len(body)

        body.extend(
            struct.pack("<HHI", 0, tag, len(name))
        )

        body.extend(name)
        body.extend(value)

        entries.append(
            (tag, offset, len(body) - offset)
        )

    directory_start = len(body)

    directory = bytearray(b"SEFH")
    directory.extend(
        struct.pack("<II", version, len(entries))
    )

    for tag, offset, length in entries:
        directory.extend(
            struct.pack(
                "<HHII",
                0,
                tag,
                directory_start - offset,
                length,
            )
        )

    body.extend(directory)
    body.extend(
        struct.pack("<I", len(directory))
    )
    body.extend(b"SEFT")

    return bytes(body)


class SamsungDescriptiveSEFTests(unittest.TestCase):

    def qualify(self, suffix):
        # The trailer parser receives a previously established
        # primary JPEG boundary from the shared JPEG scanner.
        primary = b"\xff\xd8\xff\xd9"

        return descriptive_sef_suffix(
            primary + suffix,
            jpeg_end=len(primary),
        )

    def test_qualified_trailer_retained_exactly(self):
        suffix = build_suffix()

        self.assertEqual(len(suffix), 143)
        self.assertEqual(self.qualify(suffix), suffix)

    def test_unknown_record_refused(self):
        records = list(RECORDS)

        records[2] = (
            0x0C62,
            b"Camera_Capture_Mode_Info",
            b"1",
        )

        with self.assertRaises(SEFError):
            self.qualify(build_suffix(records))

    def test_invalid_capture_timestamp_refused(self):
        records = list(RECORDS)

        records[0] = (
            records[0][0],
            records[0][1],
            b"not-a-time!!!",
        )

        with self.assertRaises(SEFError):
            self.qualify(build_suffix(records))

    def test_duplicate_record_refused(self):
        records = (
            RECORDS[0],
            RECORDS[0],
            RECORDS[2],
        )

        with self.assertRaises(SEFError):
            self.qualify(build_suffix(records))

    def test_unqualified_version_refused(self):
        with self.assertRaises(SEFError):
            self.qualify(build_suffix(version=108))

    def test_unaccounted_payload_refused(self):
        with self.assertRaises(SEFError):
            self.qualify(b"unexpected" + build_suffix())

    def test_truncated_footer_refused(self):
        with self.assertRaises(SEFError):
            self.qualify(build_suffix()[:-1])


if __name__ == "__main__":
    unittest.main()
