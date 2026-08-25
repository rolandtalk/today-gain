import json
import os
import unittest
from datetime import date, timedelta

import app


class CompletedCloseTests(unittest.TestCase):
    def test_filters_source_session_and_uses_offset_20(self):
        source = date(2026, 8, 24)
        candles = [
            {"date": source - timedelta(days=offset), "close": 100.0 + offset}
            for offset in range(0, 30)
        ]

        result = app.completed_close_result("AAPL", source, "secret", lambda *_: candles)

        self.assertEqual(result["prior_close_date"], "2026-08-23")
        self.assertEqual(result["prior_close"], 101.0)
        self.assertEqual(result["baseline_20d_date"], "2026-08-03")
        self.assertEqual(result["baseline_20d_close"], 121.0)
        self.assertNotIn("2026-08-24", [row["date"] for row in result["completed_sessions"]])

    def test_rejects_short_history(self):
        with self.assertRaises(app.AppError) as caught:
            app.completed_close_result(
                "AAPL",
                date(2026, 8, 24),
                "secret",
                lambda *_: [{"date": date(2026, 8, 21), "close": 100.0}],
            )
        self.assertEqual(caught.exception.status, 422)


class HealthTests(unittest.TestCase):
    def test_health_does_not_expose_token(self):
        os.environ["MARKETDATA_TOKEN"] = "do-not-leak"
        payload = app.health_payload()
        self.assertEqual(payload, {"status": "ok", "marketdata_configured": True})
        self.assertNotIn("do-not-leak", json.dumps(payload))


if __name__ == "__main__":
    unittest.main()
