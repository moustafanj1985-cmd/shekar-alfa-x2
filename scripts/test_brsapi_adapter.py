#!/usr/bin/env python3
"""Offline contract tests for the BrsApi AllSymbols adapter."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import publish_agah_snapshot as collector


class BrsApiAdapterTests(unittest.TestCase):
    def test_maps_quotes_and_client_flow_without_fabricating_cash_metrics(self):
        rows = [{
            "isin": f"IRO1TEST{i:04d}", "l18": f"نماد{i}", "l30": f"شرکت{i}",
            "m": "بورس", "pl": "105", "pc": "104", "plp": "1.2", "pcp": "0.8",
            "pf": "100", "pmin": "99", "pmax": "106", "tvol": "1000",
            "tval": "104000", "tno": "20", "mv": "5000000", "ff": "12",
            "eps": "10", "pe": "5", "cs_id": "27", "cs": "فلزات",
            "Buy_CountI": "10", "Sell_CountI": "5",
            "Buy_I_Volume": "600", "Sell_I_Volume": "200",
            "time": "12:29:59",
        } for i in range(501)]
        rows.append(dict(rows[0]))
        result = collector.normalize_brsapi_all_symbols(rows)
        self.assertEqual(len(result), 501)
        first = result[0]
        self.assertEqual(first["instrumentIsin"], "IRO1TEST0000")
        self.assertEqual(first["lastPrice"], 105)
        self.assertEqual(first["closingPriceToday"], 104)
        self.assertEqual(first["tradeCapital"], 104000)
        self.assertEqual(first["individualBuyMinusSellVolume"], 400)
        self.assertEqual(first["customerPowerByFormula"], 1.5)
        self.assertIsNone(first["maximumCashFlow"])
        self.assertIsNone(first["suspiciousValue"])
        self.assertIsNone(first["status"]["isOkToTrade"])

    def test_rejects_small_or_invalid_payloads(self):
        with self.assertRaises(RuntimeError):
            collector.normalize_brsapi_all_symbols([])
        with self.assertRaises(RuntimeError):
            collector.normalize_brsapi_all_symbols([{"isin": "X", "l18": "TEST", "pc": 0}])


if __name__ == "__main__":
    unittest.main(verbosity=2)
