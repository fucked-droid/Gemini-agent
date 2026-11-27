"""
Tests for Market-Closed Behaviour, Data-Source Integrity, and Angel One Fallback.
"""

import os
import sys
import time
import unittest
from unittest.mock import patch
from pathlib import Path
import pandas as pd

os.environ["TESTING"] = "1"

TERMINAL_DIR = Path(__file__).resolve().parent.parent
if str(TERMINAL_DIR) not in sys.path:
    sys.path.insert(0, str(TERMINAL_DIR))

from data.market_status_manager import MarketStatusManager
from data.angel_provider import AngelOneProvider
from data.dhan_client import DhanClient
from signals.decision_engine import TradingDecisionEngine
import web_server


class TestMarketClosedBehaviour(unittest.TestCase):
    def setUp(self):
        self.mgr = MarketStatusManager()
        self.orig_provider_name = self.mgr.provider_name
        self.orig_provider_connected = self.mgr.provider_connected

    def tearDown(self):
        self.mgr.provider_name = self.orig_provider_name
        self.mgr.provider_connected = self.orig_provider_connected

    def test_market_open_with_valid_live_data(self):
        """Market open with live Angel One ticks reports MARKET OPEN and LIVE — ANGEL ONE."""
        self.mgr.set_provider_status(True, "Angel One SmartAPI")
        self.mgr.record_tick("NIFTY", time.time())
        with patch.object(self.mgr, "is_session_active", return_value=True):
            stat = self.mgr.get_status("NIFTY")
            self.assertEqual(stat["market_status_label"], "MARKET OPEN")
            self.assertEqual(stat["data_source_label"], "LIVE — ANGEL ONE")
            self.assertFalse(stat["is_market_closed"])

        # Decision engine allows actionable BUY when aligned & open
        ind = {"vwap": 25000.0, "ema10": 25050.0, "ema20": 25010.0, "rsi": 60.0, "macd_hist": 5.0, "atr": 40.0}
        of = {"order_flow_state": "BULLISH_BUYING", "buyer_percentage": 62.0, "divergence": "NONE"}
        ms = {"structure_state": "BULLISH_EXPANSION"}
        br = {"breadth_score": 0.4, "advances": 35, "declines": 15}
        smc = {"has_smc_setup": True, "setup_type": "BULLISH_ORDER_BLOCK_RETEST", "fixed_entry_price": 25080.0}
        mtf = {
            "composite_trend": "BULLISH",
            "bullish_timeframes": 4,
            "bearish_timeframes": 0,
            "intraday_3tf": {
                "timeframes": {
                    "1h": {"direction": "BULLISH"},
                    "15m": {"direction": "BULLISH"},
                    "5m": {"direction": "BULLISH", "entry_signal": "BULLISH ENTRY SETUP"},
                },
                "overall_bias": {
                    "overall_direction": "Bullish",
                    "timeframe_alignment": "Aligned (3/3 Bullish)",
                    "entry_status": "BUY",
                    "has_conflict": False,
                },
            },
        }
        dec = TradingDecisionEngine.evaluate(
            spot_price=25080.0, indicators=ind, mtf_data=mtf, order_flow=of,
            market_structure=ms, market_breadth=br, smc_data=smc,
            symbol="NIFTY", market_status={"is_market_closed": False, "operating_state": "LIVE"},
            data_mode="LIVE", is_stale=False,
        )
        self.assertEqual(dec["decision"], "BUY")

    def test_market_closed_with_valid_historical_data(self):
        """Market closed reports MARKET CLOSED, HISTORICAL — ANGEL ONE, and WAIT — MARKET CLOSED."""
        self.mgr.set_provider_status(True, "Angel One SmartAPI")
        with patch.object(self.mgr, "is_session_active", return_value=False):
            stat = self.mgr.get_status("NIFTY")
            self.assertEqual(stat["market_status_label"], "MARKET CLOSED")
            self.assertEqual(stat["data_source_label"], "HISTORICAL — ANGEL ONE")
            self.assertTrue(stat["is_market_closed"])

        dec = TradingDecisionEngine.evaluate(
            spot_price=25080.0,
            indicators={"vwap": 25000.0},
            mtf_data={"composite_trend": "BULLISH", "bullish_timeframes": 4, "bearish_timeframes": 0},
            order_flow={"order_flow_state": "NEUTRAL", "buyer_percentage": 50.0},
            market_structure={"structure_state": "BULLISH_EXPANSION"},
            market_breadth={"breadth_score": 0.2},
            symbol="NIFTY",
            market_status={"is_market_closed": True, "operating_state": "MARKET_CLOSED"},
            data_mode="HISTORICAL",
            is_stale=False,
        )
        self.assertEqual(dec["decision"], "EXECUTION LOCKED")
        self.assertTrue(dec["trade_decision_headline"].startswith("NEXT SESSION PLAN:"))
        self.assertIn("(MARKET CLOSED)", dec["trade_decision_headline"])
        self.assertEqual(dec["historical_reference_label"], "HISTORICAL / REFERENCE ONLY")
        self.assertFalse(dec["has_valid_setup"])
        self.assertIsNone(dec["stop_loss"])
        self.assertIsNone(dec["target_1"])
        self.assertEqual(dec["target_levels"], [])
        self.assertIn("next_day_prediction", dec)
        self.assertGreaterEqual(dec["confidence_pct"], 50.0)
        self.assertLessEqual(dec["confidence_pct"], 85.0)

    def test_market_closed_with_no_historical_data(self):
        """Missing historical data yields DATA UNAVAILABLE and blocks actionable signals."""
        self.assertEqual(
            MarketStatusManager.resolve_data_source_label("Angel One SmartAPI", is_open=False, has_valid_data=False),
            "DATA UNAVAILABLE",
        )
        dec = TradingDecisionEngine.evaluate(
            spot_price=0.0,
            indicators={},
            mtf_data={},
            order_flow={},
            market_structure={"status": "INSUFFICIENT HISTORICAL DATA"},
            market_breadth={},
            symbol="BANKNIFTY",
            market_status={"is_market_closed": True, "operating_state": "MARKET_CLOSED"},
            data_mode="UNAVAILABLE",
            is_stale=True,
        )
        self.assertIn(dec["decision"], ("DATA UNAVAILABLE", "INSUFFICIENT HISTORICAL DATA"))
        self.assertEqual(dec["data_mode"], "UNAVAILABLE")
        self.assertFalse(dec["has_valid_setup"])

    def test_angel_one_authentication_failure(self):
        """Incomplete Angel One credentials fail safely without throwing or faking live ticks."""
        ap = AngelOneProvider.__new__(AngelOneProvider)
        ap.api_key = ""
        ap.client_code = ""
        ap.pin = ""
        ap.totp_secret = ""
        ap.smart_api = None
        ap.is_authenticated = False
        ap._interval_candle_cache = {}
        ap._candle_cache_ttl = 30.0
        ap.cached_candles = {}

        self.assertFalse(ap.authenticate())
        self.assertIsNone(ap.get_historical_candles("NIFTY", interval="1h", days=45))
        self.assertIsNone(ap.get_historical_candles("BANKNIFTY", interval="15m", days=15))

    def test_synthetic_fallback_labeled_demo_synthetic(self):
        """Synthetic fallback candles are explicitly tagged DEMO — SYNTHETIC."""
        dc = DhanClient()
        df_synth = dc._generate_fallback_candles("NIFTY", "5m", 5)
        self.assertTrue(df_synth.attrs.get("is_synthetic"))
        self.assertEqual(df_synth.attrs.get("data_source_tag"), "DEMO — SYNTHETIC")
        self.assertEqual(
            MarketStatusManager.resolve_data_source_label("Angel One SmartAPI", is_open=False, is_synthetic=True),
            "DEMO — SYNTHETIC",
        )

    def test_nifty_and_banknifty_endpoints_and_timeframe_selector(self):
        """NIFTY and BANKNIFTY historical 1h/15m/5m charts work and preserve 1H->15M->5M hierarchy."""
        for sym in ("NIFTY", "BANKNIFTY"):
            dec0 = web_server.get_decision(symbol=sym)
            for tf in ("1h", "15m", "5m"):
                cd = web_server.get_candles(symbol=sym, timeframe=tf)
                self.assertEqual(cd["symbol"], sym)
                self.assertEqual(cd["timeframe"], tf)
                self.assertGreater(cd["count"], 0)
                self.assertIn("data_source_label", cd)
                self.assertIn("session_label", cd)
            dec1 = web_server.get_decision(symbol=sym)
            self.assertEqual(dec0["decision"], dec1["decision"])
            self.assertEqual(dec1["timeframe"], "1H -> 15M -> 5M")
            self.assertEqual(dec1["analysis_timeframes"], {"trend": "1H", "setup": "15M", "entry": "5M"})

            intl = web_server.get_internals(symbol=sym)
            mi = intl.get("market_intelligence", {})
            self.assertIn("vwap_timestamp", mi)
            self.assertIn("data_source_label", mi)

    def test_frontend_contains_market_closed_and_source_labels(self):
        """Frontend HTML and JS contain required closed-market and data-source integrity labels."""
        html = (TERMINAL_DIR / "static" / "index.html").read_text(encoding="utf-8")
        js = (TERMINAL_DIR / "static" / "app.js").read_text(encoding="utf-8")

        self.assertIn('id="header-prev-close"', html)
        for token in (
            "WAIT — MARKET CLOSED",
            "HISTORICAL / REFERENCE ONLY",
            "LAST SESSION DATA",
            "DEMO — SYNTHETIC",
            "LIVE — ANGEL ONE",
            "HISTORICAL — ANGEL ONE",
            "DATA UNAVAILABLE",
        ):
            self.assertIn(token, js)


if __name__ == "__main__":
    unittest.main()
