"""
Tests for 3-Timeframe Intraday Trend Analysis Engine (1H, 15M, 5M),
Session-Aligned Resampling, Closed-Candle Integrity, API Endpoints,
and Dashboard UI Structure.
"""

import os
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

os.environ["TESTING"] = "1"

TERMINAL_DIR = Path(__file__).resolve().parent.parent
if str(TERMINAL_DIR) not in sys.path:
    sys.path.insert(0, str(TERMINAL_DIR))

from analytics.indicators import TechnicalIndicators
from analytics.intraday_mtf_engine import IntradayMTFEngine
from data.historical_data import HistoricalDataManager
from data.market_status_manager import get_market_status_manager
import web_server


def _make_trend_df(
    n_bars: int = 80,
    freq: str = "5min",
    start_price: float = 25000.0,
    drift: float = 4.0,
    with_bullish_breakout: bool = False,
    with_bearish_breakdown: bool = False,
) -> pd.DataFrame:
    """Generates deterministic OHLCV DataFrame aligned to NSE 09:15 IST."""
    start = pd.Timestamp("2026-11-24 09:15:00", tz="Asia/Kolkata")
    idx = pd.date_range(start=start, periods=n_bars, freq=freq)

    closes = []
    p = start_price
    # Generate realistic HH/HL or LH/LL swing waves (6 bars impulse, 4 bars pullback)
    for i in range(n_bars):
        if drift == 0.0:
            # Oscillate inside a tight range
            p = start_price + (12.0 if i % 2 == 0 else -12.0)
        else:
            step = drift * (1.8 if (i % 10) < 6 else -1.1)
            p += step
        closes.append(p)

    closes = np.array(closes, dtype=float)
    opens = np.roll(closes, 1)
    opens[0] = start_price - drift
    highs = np.maximum(opens, closes) + 6.0
    lows = np.minimum(opens, closes) - 6.0
    vols = np.full(n_bars, 100000, dtype=int)

    if with_bullish_breakout and n_bars >= 10:
        ref_h = float(np.max(highs[-20:-1]))
        opens[-1] = ref_h - 4.0
        lows[-1] = ref_h - 6.0
        closes[-1] = ref_h + 25.0
        highs[-1] = closes[-1] + 4.0
        vols[-1] = 200000
    elif with_bearish_breakdown and n_bars >= 10:
        ref_l = float(np.min(lows[-20:-1]))
        opens[-1] = ref_l + 4.0
        highs[-1] = ref_l + 6.0
        closes[-1] = ref_l - 25.0
        lows[-1] = closes[-1] - 4.0
        vols[-1] = 200000

    return pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": vols},
        index=idx,
    )


class TestIntraday3TFEngine(unittest.TestCase):
    """Unit & integration tests for 1H, 15M, 5M intraday intelligence."""

    def test_session_aligned_resampling_5m_to_15m_and_1h(self):
        """5M candles aggregate into 15M and 1H respecting 09:15 IST session boundaries."""
        df_5m = _make_trend_df(n_bars=75, freq="5min", drift=2.0)  # Full 375-min NSE session
        df_15m = HistoricalDataManager.resample_candles(df_5m, "15m")
        df_1h = HistoricalDataManager.resample_candles(df_5m, "1h")

        self.assertEqual(len(df_15m), 25)
        self.assertGreaterEqual(len(df_1h), 6)
        self.assertEqual(df_15m.index[0].hour, 9)
        self.assertEqual(df_15m.index[0].minute, 15)
        self.assertEqual(df_1h.index[0].hour, 9)
        self.assertEqual(df_1h.index[0].minute, 15)

    def test_incomplete_candle_excluded(self):
        """Incomplete live candle must not be treated as a confirmed close."""
        df_5m = _make_trend_df(n_bars=20, freq="5min", drift=2.0)
        last_bar_start = df_5m.index[-1].to_pydatetime()
        mid_bar_now = last_bar_start + timedelta(minutes=2)

        confirmed = HistoricalDataManager.drop_incomplete_candle(df_5m, "5m", now_ist=mid_bar_now)
        self.assertEqual(len(confirmed), len(df_5m) - 1)

        after_bar_now = last_bar_start + timedelta(minutes=6)
        confirmed_after = HistoricalDataManager.drop_incomplete_candle(df_5m, "5m", now_ist=after_bar_now)
        self.assertEqual(len(confirmed_after), len(df_5m))

    def test_ema20_ema50_vwap_calculated_per_timeframe(self):
        """TechnicalIndicators calculates EMA20, EMA50, and VWAP cleanly."""
        df = _make_trend_df(n_bars=70, freq="15min", drift=5.0)
        enriched, sc = TechnicalIndicators.calculate_all(df)
        self.assertIn("EMA20", enriched.columns)
        self.assertIn("EMA50", enriched.columns)
        self.assertIn("VWAP", enriched.columns)
        self.assertGreater(sc["ema20"], sc["ema50"])

    def test_bullish_aligned_setup(self):
        """Aligned 1H Bullish + 15M Bullish + 5M Bullish Entry Setup produces BUY."""
        df_1h = _make_trend_df(n_bars=65, freq="60min", drift=20.0, with_bullish_breakout=True)
        df_15m = _make_trend_df(n_bars=65, freq="15min", drift=8.0, with_bullish_breakout=True)
        df_5m = _make_trend_df(n_bars=65, freq="5min", drift=4.0, with_bullish_breakout=True)

        now_closed = df_1h.index[-1].to_pydatetime() + timedelta(hours=2)
        res = IntradayMTFEngine.evaluate(
            {"1h": df_1h, "15m": df_15m, "5m": df_5m},
            symbol="NIFTY",
            data_status="LIVE",
            now_ist=now_closed,
        )
        self.assertEqual(res["timeframes"]["1h"]["direction"], "BULLISH")
        self.assertEqual(res["timeframes"]["15m"]["direction"], "BULLISH")
        self.assertEqual(res["timeframes"]["5m"]["entry_signal"], "BULLISH ENTRY SETUP")
        self.assertEqual(res["overall_bias"]["entry_status"], "BUY")
        self.assertIn("BULLISH BIAS", res["overall_bias"]["combined_decision"])
        self.assertIsNotNone(res["timeframes"]["5m"]["stop_loss"])

    def test_bearish_aligned_setup(self):
        """Aligned 1H Bearish + 15M Bearish + 5M Bearish Entry Setup produces SELL."""
        df_1h = _make_trend_df(n_bars=65, freq="60min", start_price=63000.0, drift=-25.0, with_bearish_breakdown=True)
        df_15m = _make_trend_df(n_bars=65, freq="15min", start_price=63000.0, drift=-10.0, with_bearish_breakdown=True)
        df_5m = _make_trend_df(n_bars=65, freq="5min", start_price=63000.0, drift=-5.0, with_bearish_breakdown=True)

        now_closed = df_1h.index[-1].to_pydatetime() + timedelta(hours=2)
        res = IntradayMTFEngine.evaluate(
            {"1h": df_1h, "15m": df_15m, "5m": df_5m},
            symbol="BANKNIFTY",
            data_status="LIVE",
            now_ist=now_closed,
        )
        self.assertEqual(res["timeframes"]["1h"]["direction"], "BEARISH")
        self.assertEqual(res["timeframes"]["15m"]["direction"], "BEARISH")
        self.assertEqual(res["timeframes"]["5m"]["entry_signal"], "BEARISH ENTRY SETUP")
        self.assertEqual(res["overall_bias"]["entry_status"], "SELL")

    def test_sideways_market_avoids_trades(self):
        """Sideways 1H/15M/5M returns WAIT and NO CLEAR TREND."""
        df_1h = _make_trend_df(n_bars=65, freq="60min", drift=0.0)
        df_15m = _make_trend_df(n_bars=65, freq="15min", drift=0.0)
        df_5m = _make_trend_df(n_bars=65, freq="5min", drift=0.0)

        now_closed = df_1h.index[-1].to_pydatetime() + timedelta(hours=2)
        res = IntradayMTFEngine.evaluate({"1h": df_1h, "15m": df_15m, "5m": df_5m}, now_ist=now_closed)
        self.assertEqual(res["timeframes"]["1h"]["direction"], "SIDEWAYS")
        self.assertEqual(res["overall_bias"]["entry_status"], "WAIT")

    def test_conflicting_timeframes_never_force_buy(self):
        """Bullish 5M against Bearish 1H/15M must NEVER produce BUY."""
        tf_1h = {"direction": "BEARISH", "status": "VALID"}
        tf_15m = {"direction": "BEARISH", "status": "VALID"}
        tf_5m = {
            "direction": "BULLISH",
            "entry_signal": "BULLISH ENTRY SETUP",
            "stop_loss": 25000.0,
            "target_1": 25100.0,
            "risk_reward_ratio": "1:2.0",
            "status": "VALID",
        }
        bias = IntradayMTFEngine.combine_decisions(tf_1h, tf_15m, tf_5m, data_status="LIVE", last_updated="12:00 IST")
        self.assertEqual(bias["entry_status"], "WAIT")
        self.assertTrue(bias["has_conflict"])
        self.assertIn("PULLBACK", bias["combined_decision"])

        # Also test 1H Bullish vs 15M Bearish + 5M Bearish
        tf_1h_b = {"direction": "BULLISH", "status": "VALID"}
        tf_15m_s = {"direction": "BEARISH", "status": "VALID"}
        tf_5m_s = {"direction": "BEARISH", "entry_signal": "BEARISH ENTRY SETUP", "stop_loss": 25100.0, "target_1": 25000.0}
        bias2 = IntradayMTFEngine.combine_decisions(tf_1h_b, tf_15m_s, tf_5m_s, data_status="LIVE", last_updated="12:00 IST")
        self.assertEqual(bias2["entry_status"], "WAIT")
        self.assertTrue(bias2["has_conflict"])
        self.assertIn("POSSIBLE PULLBACK", bias2["combined_decision"])

    def test_missing_and_delayed_data_handling(self):
        """Missing candle data gracefully yields UNAVAILABLE / INSUFFICIENT DATA – WAIT."""
        res = IntradayMTFEngine.evaluate({}, symbol="NIFTY", data_status="UNAVAILABLE", last_updated="--")
        self.assertEqual(res["timeframes"]["1h"]["direction"], "UNAVAILABLE")
        self.assertEqual(res["timeframes"]["15m"]["direction"], "UNAVAILABLE")
        self.assertEqual(res["timeframes"]["5m"]["entry_signal"], "UNAVAILABLE")
        self.assertEqual(res["overall_bias"]["entry_status"], "WAIT")
        self.assertIn("INSUFFICIENT DATA", res["overall_bias"]["combined_decision"])

    def test_api_candles_and_mtf_endpoints_for_nifty_and_banknifty(self):
        """API returns distinct candles for 1h/15m/5m and 3TF MTF data for NIFTY & BANKNIFTY."""
        for sym in ("NIFTY", "BANKNIFTY"):
            data_mtf = web_server.get_multi_timeframe(symbol=sym)
            self.assertEqual(data_mtf["symbol"], sym)
            i3 = data_mtf["intraday_3tf"]
            self.assertIn("1h", i3["timeframes"])
            self.assertIn("15m", i3["timeframes"])
            self.assertIn("5m", i3["timeframes"])
            self.assertIn("overall_bias", i3)

            for tf in ("5m", "15m", "1h"):
                cd = web_server.get_candles(symbol=sym, timeframe=tf)
                self.assertEqual(cd["symbol"], sym)
                self.assertEqual(cd["timeframe"], tf)
                self.assertGreater(cd["count"], 0)
                self.assertIn("ema50", cd["bars"][-1])
                self.assertNotEqual(cd["bars"][0]["time"], cd["bars"][-1]["time"])

    def test_frontend_ui_contains_3tf_elements_and_chart_buttons(self):
        """Verify HTML/CSS/JS contain compact MTF pill strip, 100vh grid, and responsive rules."""
        html = (TERMINAL_DIR / "static" / "index.html").read_text(encoding="utf-8")
        css = (TERMINAL_DIR / "static" / "styles.css").read_text(encoding="utf-8")

        for expected in (
            "mtf-strip",
            "mtf-pill-1m",
            "mtf-pill-5m",
            "mtf-pill-15m",
            "mtf-pill-30m",
            "mtf-pill-1h",
            "mtf-pill-1d",
            "workspace-grid",
        ):
            self.assertIn(expected, html)

        self.assertIn("grid-template-rows: 42px 30px 1fr;", css)
        self.assertIn("@media (max-width: 1100px)", css)
        self.assertIn("@media (max-width: 600px)", css)
        self.assertNotIn('data-tf="3m"', html)

    def test_unsupported_3m_rejected_and_no_fake_3m(self):
        """Unsupported 3m timeframe is rejected by /api/candles and PublicNSEFeed without fake 3m candles."""
        from data.public_nse_feed import PublicNSEFeed

        self.assertIsNone(PublicNSEFeed.get_historical_candles("NIFTY", interval="3m"))
        resp = web_server.get_candles(symbol="NIFTY", timeframe="3m")
        self.assertEqual(getattr(resp, "status_code", 200), 400)

    def test_chart_timeframe_does_not_alter_decision_hierarchy(self):
        """Switching chart timeframe across 1h/15m/5m never alters the 1H->15M->5M decision hierarchy."""
        js = (TERMINAL_DIR / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("tfElem.textContent = '1H Trend • 15M Setup • 5M Entry'", js)

        for sym in ("NIFTY", "BANKNIFTY"):
            dec_before = web_server.get_decision(symbol=sym)
            mtf_before = web_server.get_multi_timeframe(symbol=sym)
            for tf in ("1h", "15m", "5m"):
                cd = web_server.get_candles(symbol=sym, timeframe=tf)
                self.assertEqual(cd["timeframe"], tf)
                self.assertGreater(cd["count"], 0)
            dec_after = web_server.get_decision(symbol=sym)
            mtf_after = web_server.get_multi_timeframe(symbol=sym)

            self.assertEqual(dec_before["decision"], dec_after["decision"])
            self.assertEqual(dec_after["timeframe"], "1H -> 15M -> 5M")
            self.assertEqual(dec_after["analysis_timeframes"], {"trend": "1H", "setup": "15M", "entry": "5M"})
            self.assertEqual(mtf_before["intraday_3tf"]["overall_bias"], mtf_after["intraday_3tf"]["overall_bias"])

    def test_decision_engine_blocks_actionable_signal_when_3tf_unavailable_or_conflicting(self):
        """DecisionEngine must return WAIT when 1H/15M/5M data is unavailable or conflicting."""
        from signals.decision_engine import TradingDecisionEngine

        base_ind = {"vwap": 25000.0, "ema10": 25050.0, "ema20": 25010.0, "rsi": 60.0, "macd_hist": 5.0, "atr": 40.0}
        base_of = {"order_flow_state": "BULLISH_BUYING", "buyer_percentage": 62.0, "divergence": "NONE"}
        base_ms = {"structure_state": "BULLISH_EXPANSION"}
        base_br = {"breadth_score": 0.4, "advances": 35, "declines": 15}
        base_smc = {"has_smc_setup": True, "setup_type": "BULLISH_ORDER_BLOCK_RETEST", "fixed_entry_price": 25080.0}
        open_status = {"is_market_closed": False, "operating_state": "LIVE"}

        # 1. Unavailable 1H timeframe blocks BUY
        mtf_unavail = {
            "composite_trend": "BULLISH",
            "bullish_timeframes": 4,
            "bearish_timeframes": 0,
            "intraday_3tf": {
                "timeframes": {
                    "1h": {"direction": "UNAVAILABLE"},
                    "15m": {"direction": "BULLISH"},
                    "5m": {"direction": "BULLISH", "entry_signal": "BULLISH ENTRY SETUP"},
                },
                "overall_bias": {
                    "overall_direction": "Insufficient Data",
                    "timeframe_alignment": "Unavailable (Missing Candle Data)",
                    "entry_status": "WAIT",
                    "has_conflict": False,
                    "reason": "1H lacks confirmed candles.",
                },
            },
        }
        dec_unavail = TradingDecisionEngine.evaluate(
            spot_price=25080.0, indicators=base_ind, mtf_data=mtf_unavail, order_flow=base_of,
            market_structure=base_ms, market_breadth=base_br, smc_data=base_smc,
            symbol="NIFTY", market_status=open_status, data_mode="LIVE", is_stale=False,
        )
        self.assertEqual(dec_unavail["decision"], "WAIT")
        self.assertEqual(dec_unavail["framework_breakdown"]["higher_timeframe_bias"]["trend"], "UNAVAILABLE")

        # 2. Conflicting 1H Bearish vs 15M Bullish blocks BUY
        mtf_conflict = {
            "composite_trend": "BULLISH",
            "bullish_timeframes": 4,
            "bearish_timeframes": 0,
            "intraday_3tf": {
                "timeframes": {
                    "1h": {"direction": "BEARISH"},
                    "15m": {"direction": "BULLISH"},
                    "5m": {"direction": "BULLISH", "entry_signal": "BULLISH ENTRY SETUP"},
                },
                "overall_bias": {
                    "overall_direction": "Bearish",
                    "timeframe_alignment": "Conflicting (1H Bearish vs 15M Bullish, 5M Bullish)",
                    "entry_status": "WAIT",
                    "has_conflict": True,
                    "reason": "1H is Bearish while 15M is Bullish.",
                },
            },
        }
        dec_conflict = TradingDecisionEngine.evaluate(
            spot_price=25080.0, indicators=base_ind, mtf_data=mtf_conflict, order_flow=base_of,
            market_structure=base_ms, market_breadth=base_br, smc_data=base_smc,
            symbol="NIFTY", market_status=open_status, data_mode="LIVE", is_stale=False,
        )
        self.assertEqual(dec_conflict["decision"], "WAIT")

    def test_angel_adapter_resamples_higher_timeframes(self):
        """AngelOneAdapter resamples 5m cached candles for 15m/1h when direct fetch is unavailable and rejects 3m."""
        from data.free_broker_adapters import AngelOneAdapter

        class _StubProvider:
            def __init__(self, df):
                self.cached_candles = {"NIFTY": df}

            def get_historical_candles(self, symbol, interval="5m", days=5):
                return None

        df_5m = _make_trend_df(n_bars=80, freq="5min", drift=2.0)
        adapter = AngelOneAdapter.__new__(AngelOneAdapter)
        adapter.provider = _StubProvider(df_5m)

        self.assertEqual(len(adapter.get_historical_candles("NIFTY", interval="5m")), len(df_5m))
        df_15m = adapter.get_historical_candles("NIFTY", interval="15m")
        df_1h = adapter.get_historical_candles("NIFTY", interval="1h")
        self.assertIsNotNone(df_15m)
        self.assertIsNotNone(df_1h)
        self.assertLess(len(df_15m), len(df_5m))
        self.assertLess(len(df_1h), len(df_15m))
        self.assertIsNone(adapter.get_historical_candles("NIFTY", interval="1m"))
        self.assertIsNone(adapter.get_historical_candles("NIFTY", interval="3m"))

    def test_angel_provider_requests_exact_intervals_for_nifty_and_banknifty(self):
        """AngelOneProvider.get_historical_candles sends ONE_HOUR, FIFTEEN_MINUTE, FIVE_MINUTE with exact tokens and IST ordering."""
        from data.angel_provider import AngelOneProvider
        from data.free_broker_adapters import AngelOneAdapter

        recorded_params = []

        class _FakeSmartAPI:
            def getCandleData(self, param):
                recorded_params.append(dict(param))
                # Return unsorted ISO +05:30 rows to verify timezone normalization and sorting
                return {
                    "status": True,
                    "data": [
                        ["2026-11-26T10:15:00+05:30", 25010.0, 25030.0, 25005.0, 25025.0, 12000],
                        ["2026-11-26T09:15:00+05:30", 25000.0, 25020.0, 24995.0, 25010.0, 10000],
                    ],
                }

        provider = AngelOneProvider.__new__(AngelOneProvider)
        provider.is_authenticated = True
        provider.smart_api = _FakeSmartAPI()
        provider.cached_candles = {}
        provider._interval_candle_cache = {}
        provider._candle_cache_ttl = 30.0

        adapter = AngelOneAdapter.__new__(AngelOneAdapter)
        adapter.provider = provider

        expected_tokens = {"NIFTY": "99926000", "BANKNIFTY": "99926009"}
        expected_intervals = [("1h", "ONE_HOUR", 45), ("15m", "FIFTEEN_MINUTE", 15), ("5m", "FIVE_MINUTE", 5)]

        for sym, token in expected_tokens.items():
            for tf, angel_const, days in expected_intervals:
                df = adapter.get_historical_candles(sym, interval=tf, days=days)
                self.assertIsNotNone(df)
                self.assertEqual(len(df), 2)
                # Verify chronological sorting and naive IST index
                self.assertLess(df.index[0], df.index[1])
                self.assertIsNone(df.index.tz)
                self.assertEqual(df.index[0].hour, 9)
                self.assertEqual(df.index[0].minute, 15)

                last_call = recorded_params[-1]
                self.assertEqual(last_call["exchange"], "NSE")
                self.assertEqual(last_call["symboltoken"], token)
                self.assertEqual(last_call["interval"], angel_const)
                self.assertRegex(last_call["fromdate"], r"^\d{4}-\d{2}-\d{2} 09:15$")
                self.assertRegex(last_call["todate"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

        # 3m must be rejected without calling SmartAPI
        calls_before = len(recorded_params)
        self.assertIsNone(adapter.get_historical_candles("NIFTY", interval="3m", days=5))
        self.assertEqual(len(recorded_params), calls_before)


if __name__ == "__main__":
    unittest.main()
