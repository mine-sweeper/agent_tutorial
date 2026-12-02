import unittest

from src.statistics.counts import count_by_event


class StatisticsTests(unittest.TestCase):
    def test_count_confirmed_only(self):
        rows = [
            {"event": "B", "status": "confirmed"},
            {"event": "A", "status": "confirmed"},
            {"event": "A", "status": "cancelled"},
            {"event": "C", "status": "cancelled"},
        ]
        original = [row.copy() for row in rows]
        result = count_by_event(rows)
        self.assertEqual(result, {"A": 1, "B": 1})
        self.assertEqual(list(result), ["A", "B"])
        self.assertEqual(rows, original)

    def test_unknown_status_is_error(self):
        with self.assertRaises(ValueError):
            count_by_event([{"event": "A", "status": "unknown"}])
