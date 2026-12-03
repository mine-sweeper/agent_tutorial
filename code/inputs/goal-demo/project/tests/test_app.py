import unittest

from app import display_total


class DisplayTest(unittest.TestCase):
    def test_regular(self):
        self.assertEqual(display_total(1250), "¥12.50")

    def test_zero(self):
        self.assertEqual(display_total(0), "¥0.00")

    def test_large_amount_keeps_cents(self):
        self.assertEqual(display_total(10000000000000001), "¥100000000000000.01")
