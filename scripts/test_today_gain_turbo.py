import importlib.util
from pathlib import Path
import sys
import types
import unittest


SCRIPT = Path(__file__).with_name("today_gain_turbo.py")
sys.path.insert(0, str(SCRIPT.parent))
prices_stub = types.ModuleType("today_gain_prices")
prices_stub.REPORT_COLUMNS = [
    "股票", "代號", "GoogleFinance代號", "股數", "截圖市價", "成本價", "成本",
    "目前市值", "庫存損益", "庫存報酬率", "昨日收盤價", "本日盈虧", "本日報酬率",
    "20日盈虧", "20日報酬率",
]
prices_stub.DEFAULT_DB = Path("/tmp/today-gain-test.sqlite3")
prices_stub.number = float
sys.modules["today_gain_prices"] = prices_stub
SPEC = importlib.util.spec_from_file_location("today_gain_turbo", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class SortableHeaderFilterTests(unittest.TestCase):
    def test_template_batch_filters_only_header_and_holding_rows(self):
        rows = [{column: 1 for column in MODULE.SHEET_COLUMNS} for _ in range(19)]
        batch = MODULE.build_batch(
            rows,
            {"sheet_id": 1642217857, "topology": "template-50"},
        )

        self.assertEqual(len(batch), 4)
        self.assertEqual(
            batch[-1],
            {
                "setBasicFilter": {
                    "filter": {
                        "range": {
                            "sheetId": 1642217857,
                            "startRowIndex": 0,
                            "endRowIndex": 20,
                            "startColumnIndex": 0,
                            "endColumnIndex": 15,
                        }
                    }
                }
            },
        )

    def test_legacy_batch_also_adds_sort_controls(self):
        rows = [{column: 1 for column in MODULE.SHEET_COLUMNS} for _ in range(2)]
        batch = MODULE.build_batch(rows, {"sheet_id": 7, "topology": "legacy"})

        self.assertEqual(len(batch), 2)
        self.assertEqual(batch[-1]["setBasicFilter"]["filter"]["range"]["endRowIndex"], 3)


if __name__ == "__main__":
    unittest.main()
