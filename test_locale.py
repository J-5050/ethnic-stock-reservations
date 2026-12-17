import unittest
from datetime import datetime, timezone

from stockres.locale_in import (
    IST, format_date, format_datetime, format_inr, format_inr_words,
    format_number, group_indian, parse_date, parse_inr,
)
from stockres import InsufficientStockError


class TestIndianLocale(unittest.TestCase):
    def test_lakh_crore_grouping(self):
        cases = {"0": "0", "999": "999", "1000": "1,000", "12345": "12,345",
                 "123456": "1,23,456", "1234567": "12,34,567",
                 "12345678": "1,23,45,678", "123456789": "12,34,56,789"}
        for raw, want in cases.items():
            self.assertEqual(group_indian(raw), want)

    def test_format_number(self):
        self.assertEqual(format_number(1234567), "12,34,567")
        self.assertEqual(format_number(-1234567), "-12,34,567")
        self.assertEqual(format_number(1234567.891, 2), "12,34,567.89")

    def test_rupee_formatting_from_paise(self):
        self.assertEqual(format_inr(123456750), "\u20b912,34,567.50")
        self.assertEqual(format_inr(5), "\u20b90.05")
        self.assertEqual(format_inr(249900), "\u20b92,499.00")
        self.assertEqual(format_inr(-10000050), "-\u20b91,00,000.50")
        self.assertEqual(format_inr(10_00_00_000_00, symbol=False), "10,00,00,000.00")

    def test_money_must_be_integer_paise(self):
        with self.assertRaises(TypeError):
            format_inr(19.99)

    def test_words_form(self):
        self.assertEqual(format_inr_words(250_00_00_000), "\u20b92.50 Cr")
        self.assertEqual(format_inr_words(12_35_000_00), "\u20b912.35 Lakh")
        self.assertEqual(format_inr_words(249900), "\u20b92,499.00")

    def test_parse_roundtrip(self):
        for paise in (0, 5, 249900, 123456750):
            self.assertEqual(parse_inr(format_inr(paise)), paise)

    def test_ist_conversion_and_dd_mm_yyyy(self):
        utc = datetime(2026, 12, 14, 18, 30, tzinfo=timezone.utc)  # = 15/12 00:00 IST
        self.assertEqual(format_date(utc.timestamp()), "15/12/2026")
        self.assertEqual(format_datetime(utc.timestamp()), "15/12/2026 12:00:00 AM IST")
        self.assertEqual(IST.utcoffset(None).total_seconds(), 19800)

    def test_parse_date_is_day_first(self):
        d = parse_date("03/04/2026")
        self.assertEqual((d.day, d.month, d.year), (3, 4, 2026))
        self.assertEqual(d.utcoffset().total_seconds(), 19800)

    def test_error_messages_use_indian_numbers(self):
        msg = str(InsufficientStockError("SKU", 1_50_000, 12_34_567))
        self.assertIn("1,50,000", msg)
        self.assertIn("12,34,567", msg)


if __name__ == "__main__":
    unittest.main()
