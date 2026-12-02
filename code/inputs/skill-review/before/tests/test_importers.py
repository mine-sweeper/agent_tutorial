import tempfile
import unittest
from pathlib import Path

from src.importers.csv_reader import read_registrations


class ImporterTests(unittest.TestCase):
    def test_utf8_with_and_without_bom(self):
        text = 'registration_id,event,status\n1,"交流会,周末场",confirmed\n'
        for encoding in ("utf-8", "utf-8-sig"):
            with self.subTest(encoding=encoding), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "registrations.csv"
                path.write_text(text, encoding=encoding)
                self.assertEqual(read_registrations(path), [{
                    "registration_id": "1",
                    "event": "交流会,周末场",
                    "status": "confirmed",
                }])

    def test_missing_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registrations.csv"
            path.write_text("event,status\n交流会,confirmed\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                read_registrations(path)
