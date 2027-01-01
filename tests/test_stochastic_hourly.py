import unittest

from scripts.stochastic_hourly import stochastic_1433


def sample_bars(count=30):
    bars = []
    for i in range(count):
        close = 100 + (i % 7) - (i * 0.15)
        bars.append({"high": close + 2, "low": close - 2, "close": close})
    return bars


class StochasticHourlyTests(unittest.TestCase):
    def test_rejects_insufficient_history(self):
        result = stochastic_1433(sample_bars(19))
        self.assertEqual(result["status"], "insufficient_data")
        self.assertEqual(result["requiredBars"], 20)

    def test_returns_bounded_values(self):
        result = stochastic_1433(sample_bars())
        self.assertEqual(result["status"], "ok")
        for key in ("k", "d", "previousK", "previousD"):
            self.assertGreaterEqual(result[key], 0)
            self.assertLessEqual(result[key], 100)

    def test_open_bar_is_not_confirmed(self):
        result = stochastic_1433(sample_bars(31), current_bar_closed=False)
        self.assertEqual(result["status"], "ok")
        self.assertFalse(result["confirmed"])
        self.assertIn("provisional", result)

    def test_invalid_ohlc_is_rejected(self):
        bars = sample_bars()
        bars[-1] = {"high": 10, "low": 20, "close": 15}
        with self.assertRaises(ValueError):
            stochastic_1433(bars)

    def test_flat_range_is_handled_without_division_by_zero(self):
        bars = [{"high": 10, "low": 10, "close": 10} for _ in range(25)]
        result = stochastic_1433(bars)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["k"], 0)
        self.assertEqual(result["d"], 0)
        self.assertEqual(result["signal"], "none")


if __name__ == "__main__":
    unittest.main()
