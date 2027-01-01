import importlib.util
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).with_name("compare_x2_shadow_exports.py")
SPEC = importlib.util.spec_from_file_location("compare_x2_shadow_exports", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class ShadowCompareTests(unittest.TestCase):
    def test_normalizes_persian_arabic_spellings(self):
        self.assertEqual(MODULE.normalize_symbol(" كگل "), "کگل")
        self.assertEqual(MODULE.normalize_symbol("سیسكو"), "سیسکو")

    def test_compare_sets(self):
        baseline = {"فزر": {"نماد": "فزر"}, "شبهرن": {"نماد": "شبهرن"}}
        experiment = {"فزر": {"نماد": "فزر"}, "سیسکو": {"نماد": "سیسکو"}}
        result = MODULE.compare(baseline, experiment)
        self.assertEqual(result["overlap"], ["فزر"])
        self.assertEqual(result["baseline_only"], ["شبهرن"])
        self.assertEqual(result["experiment_only"], ["سیسکو"])

    def test_reads_utf8_bom_csv(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "export.csv"
            path.write_text("\ufeffنماد,حجم\nفزر,123\n", encoding="utf-8")
            rows = MODULE.read_export(path)
            self.assertIn("فزر", rows)
            self.assertEqual(rows["فزر"]["حجم"], "123")


if __name__ == "__main__":
    unittest.main()
