"""Focused L10N-03 tests for locale-aware display formatting helpers."""

import unittest

from kim_collection_ui import storage_text
from kim_translation import (
    format_duration,
    format_number,
    format_percent,
)


class LocaleFormattingTests(unittest.TestCase):
    def test_format_number_across_locales(self):
        self.assertEqual(format_number(1234567.89, 2, locale="en_US"), "1,234,567.89")
        self.assertEqual(format_number(1234567.89, 2, locale="C"), "1,234,567.89")
        self.assertEqual(format_number(1234567.89, 2, locale="de_DE"), "1.234.567,89")
        self.assertEqual(format_number(1234567.89, 2, locale="es_ES"), "1.234.567,89")
        self.assertEqual(format_number(1234567.89, 2, locale="it_IT"), "1.234.567,89")
        self.assertEqual(format_number(1234567.89, 2, locale="pt_BR"), "1.234.567,89")
        self.assertEqual(format_number(1234567.89, 2, locale="fr_FR"), "1\u00a0234\u00a0567,89")

    def test_format_percent_preserves_numeric_intent(self):
        self.assertEqual(format_percent(42.5, 1, locale="en_US"), "42.5%")
        self.assertEqual(format_percent(42.5, 1, locale="de_DE"), "42,5%")

    def test_storage_text_locale_aware_and_english_compatible(self):
        self.assertEqual(storage_text(1536, locale="en_US"), "1.5 KiB")
        self.assertEqual(storage_text(1536, locale="de_DE"), "1,5 KiB")
        self.assertEqual(storage_text(1024 * 1024 * 2.5, locale="fr_FR"), "2,5 MiB")
        self.assertEqual(storage_text(512, locale="C"), "512.0 B")

    def test_format_duration(self):
        self.assertEqual(format_duration(0), "0 s")
        self.assertEqual(format_duration(45), "45 s")
        self.assertEqual(format_duration(125), "2 min 5 s")
        self.assertEqual(format_duration(3780), "1 h 3 min")


if __name__ == "__main__":
    unittest.main()
