"""Unit tests matching plan.json test_ref entries."""
import unittest

import series


class SeriesTests(unittest.TestCase):
    def test_parse_values(self):
        self.assertEqual(series.parse_values("1\n 2.5 \n\n3"), [1.0, 2.5, 3.0])
        with self.assertRaises(ValueError):
            series.parse_values("nan")
        with self.assertRaises(ValueError):
            series.parse_values("inf")

    def test_summarize(self):
        out = series.summarize("1\n5\n10\n20", 2.0, 12.0)
        self.assertEqual(out["total"], 4)
        self.assertEqual(out["kept"], 2)
        self.assertEqual(out["dropped"], 2)
        self.assertEqual(out["mean"], 7.5)
        with self.assertRaises(ValueError):
            series.summarize("1", 10.0, 2.0)


if __name__ == "__main__":
    unittest.main()
