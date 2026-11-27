"""
Phase 1 Tests: Security & Market-Data Integrity.
Verifies:
1. POST /api/feed/sync authentication (401/403 on unauthorized, 200 on authorized).
2. Payload, symbol, price, timestamp, staleness, future-date, and out-of-order/duplicate rejection.
3. CORS configuration (no wildcard origin with credentials).
4. Removal of sample options data from live intelligence (/api/greeks, /api/options).
5. Accurate CVD terminology (SPOT_DERIVED_ESTIMATED_DELTA without 'contracts' for spot-derived).
6. Removal of hardcoded fallback prices (e.g. 25144.30) and honest UNAVAILABLE handling.
"""

import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

os.environ["TESTING"] = "1"

TERMINAL_ROOT = Path(__file__).resolve().parent.parent
if str(TERMINAL_ROOT) not in sys.path:
    sys.path.insert(0, str(TERMINAL_ROOT))

import web_server
from data.dhan_client import DhanClient
from analytics.order_flow import OrderFlowAnalyzer
from analytics.options_analytics import OptionsAnalytics
import pandas as pd


class TestPhase1SecurityAndIntegrity(unittest.TestCase):

    def setUp(self):
        self.client = TestClient(web_server.app)
        self.test_api_key = "test-phase1-secret-key-98765"

    def _valid_payload(self, price: float = 24850.5, epoch_offset: float = 0.0):
        ts = time.time() + epoch_offset
        return {
            "quotes": {
                "NIFTY": {
                    "symbol": "NIFTY",
                    "price": price,
                    "quote_epoch": ts,
                    "timestamp": ts,
                    "is_live": True,
                    "source": "UnitTestFeed",
                }
            }
        }

    # 1. Authentication Tests
    def test_feed_sync_rejects_unauthorized_requests(self):
        with patch.dict(os.environ, {"FEED_SYNC_API_KEY": self.test_api_key}):
            # Missing API key -> 401
            resp_missing = self.client.post("/api/feed/sync", json=self._valid_payload())
            self.assertEqual(resp_missing.status_code, 401)

            # Invalid API key -> 403
            resp_wrong = self.client.post(
                "/api/feed/sync",
                json=self._valid_payload(),
                headers={"X-API-Key": "wrong-key"},
            )
            self.assertEqual(resp_wrong.status_code, 403)

        # Unconfigured server key -> 403 fail-closed
        with patch.dict(os.environ, {"FEED_SYNC_API_KEY": ""}):
            with patch.object(web_server, "FEED_SYNC_API_KEY", ""):
                resp_unconf = self.client.post(
                    "/api/feed/sync",
                    json=self._valid_payload(),
                    headers={"X-API-Key": "any-key"},
                )
                self.assertEqual(resp_unconf.status_code, 403)

    def test_feed_sync_accepts_authorized_valid_request(self):
        with patch.dict(os.environ, {"FEED_SYNC_API_KEY": self.test_api_key}):
            payload = self._valid_payload(price=24910.25, epoch_offset=0.0)
            resp = self.client.post(
                "/api/feed/sync",
                json=payload,
                headers={"X-API-Key": self.test_api_key},
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json().get("status"), "success")
            self.assertEqual(web_server.cache.quotes["NIFTY"]["price"], 24910.25)

    # 2. Payload Validation & Ordering Tests
    def test_feed_sync_rejects_invalid_and_stale_and_out_of_order_data(self):
        with patch.dict(os.environ, {"FEED_SYNC_API_KEY": self.test_api_key, "FEED_SYNC_MAX_AGE_SECONDS": "300"}):
            headers = {"X-API-Key": self.test_api_key}

            # Unsupported symbol
            bad_sym = {"quotes": {"FAKESYM": {"price": 100.0, "timestamp": time.time()}}}
            self.assertEqual(self.client.post("/api/feed/sync", json=bad_sym, headers=headers).status_code, 400)

            # Invalid / negative price
            bad_price = {"quotes": {"NIFTY": {"price": -50.0, "timestamp": time.time()}}}
            self.assertEqual(self.client.post("/api/feed/sync", json=bad_price, headers=headers).status_code, 400)

            # Future-dated quote (> 60s ahead)
            future_payload = self._valid_payload(price=25000.0, epoch_offset=300.0)
            self.assertEqual(self.client.post("/api/feed/sync", json=future_payload, headers=headers).status_code, 400)

            # Excessively stale quote (> 300s old)
            stale_payload = self._valid_payload(price=25000.0, epoch_offset=-600.0)
            self.assertEqual(self.client.post("/api/feed/sync", json=stale_payload, headers=headers).status_code, 400)

            # Seed newer quote, then send older & duplicate quotes -> must be rejected and not overwrite
            newer_ts = time.time() - 1.0
            newer_payload = {
                "quotes": {
                    "NIFTY": {"price": 24999.0, "quote_epoch": newer_ts, "timestamp": newer_ts, "is_live": True}
                }
            }
            self.assertEqual(self.client.post("/api/feed/sync", json=newer_payload, headers=headers).status_code, 200)

            older_ts = newer_ts - 10.0
            older_payload = {
                "quotes": {
                    "NIFTY": {"price": 24111.0, "quote_epoch": older_ts, "timestamp": older_ts, "is_live": True}
                }
            }
            resp_old = self.client.post("/api/feed/sync", json=older_payload, headers=headers)
            self.assertEqual(resp_old.status_code, 409)
            self.assertEqual(web_server.cache.quotes["NIFTY"]["price"], 24999.0)

            # Duplicate timestamp
            resp_dup = self.client.post("/api/feed/sync", json=newer_payload, headers=headers)
            self.assertEqual(resp_dup.status_code, 409)

    def test_cors_no_wildcard_with_credentials(self):
        self.assertNotIn("*", web_server.ALLOWED_ORIGINS)

    # 3. Options Sample Data Removal
    def test_missing_options_data_returns_unavailable_not_sample(self):
        with patch.object(OptionsAnalytics, "_load_option_chain_data", return_value=(None, "NONE")):
            with patch("data.angel_provider.get_angel_provider", side_effect=Exception("offline")):
                # Clear cached options intelligence first
                web_server.cache.analytics.setdefault("NIFTY", {})["options_intelligence"] = {}
                greeks = web_server.get_option_greeks(symbol="NIFTY")
                self.assertEqual(greeks.get("status"), "UNAVAILABLE")
                self.assertEqual(greeks.get("data_mode"), "UNAVAILABLE")
                self.assertIsNone(greeks.get("pcr_oi"))

    # 4. CVD Terminology
    def test_cvd_spot_derived_terminology(self):
        df = pd.DataFrame({
            "Open": [24800.0 + i for i in range(15)],
            "High": [24810.0 + i for i in range(15)],
            "Low": [24790.0 + i for i in range(15)],
            "Close": [24805.0 + i for i in range(15)],
            "Volume": [10000 + i * 100 for i in range(15)],
        }, index=pd.date_range("2026-11-26 09:15", periods=15, freq="5min"))
        res = OrderFlowAnalyzer.analyze_order_flow(df)
        self.assertEqual(res.get("delta_type"), "SPOT_DERIVED_ESTIMATED_DELTA")
        self.assertNotIn("contracts", res.get("cvd_display", "").lower())
        self.assertNotIn("contracts", res.get("summary", "").lower())

    # 5. Hardcoded Fallback Price Removal
    def test_missing_quotes_do_not_fabricate_prices(self):
        dc = DhanClient()
        meta = {"symbol": "NIFTY", "name": "NIFTY 50", "security_id": "13", "exchange": "NSE_INDEX"}
        with patch.object(Path, "exists", return_value=False):
            q = dc._get_offline_quote(meta)
            self.assertEqual(q.get("status"), "UNAVAILABLE")
            self.assertEqual(q.get("data_mode"), "UNAVAILABLE")
            self.assertIsNone(q.get("price"))
            self.assertNotEqual(q.get("price"), 25144.30)


if __name__ == "__main__":
    unittest.main()
