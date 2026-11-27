import unittest
import sys
import os
import tempfile
import json
from pathlib import Path

terminal_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if terminal_dir not in sys.path:
    sys.path.insert(0, terminal_dir)

from analytics.performance_analytics import PerformanceAnalytics

class TestPerformanceRiskAudit(unittest.TestCase):
    def test_awaiting_verified_state_when_no_ledger(self):
        # When no trade journal exists for instrument, returns AWAITING_VERIFIED_DATA
        metrics = PerformanceAnalytics.get_performance_metrics("UNKNOWN_INSTRUMENT_XYZ")
        self.assertEqual(metrics["status"], "AWAITING_VERIFIED_DATA")
        self.assertEqual(metrics["badge_text"], "TRADE EXECUTION LOG (AWAITING VERIFIED BACKTEST DATA)")
        self.assertEqual(metrics["total_setups_evaluated"], 0)
        self.assertEqual(metrics["recent_audit_trades"], [])
        self.assertIsNone(metrics["win_rate_pct"])
        self.assertIsNone(metrics["profit_factor"])
        self.assertIsNone(metrics["expectancy_r"])

    def test_strict_trade_validation_and_dynamic_r_multiples(self):
        # Test dynamic R-multiple calculation and rejection of weekend trades
        cache_dir = Path(terminal_dir) / "data" / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        test_journal = cache_dir / "trade_journal_testsym.json"

        # Monday: 2026-11-16, Tuesday: 2026-11-17, Saturday: 2026-11-21 (invalid!)
        sample_trades = [
            {
                "trade_id": "TRD-VAL-001",
                "symbol": "TESTSYM",
                "status": "CLOSED",
                "date": "2026-11-16 09:30:00",
                "direction": "BUY",
                "setup_type": "PULLBACK",
                "entry_price": 25000.0,
                "stop_loss": 24900.0,
                "exit_price": 25240.0,
                "realized_pnl_inr": 12000.0,
                "exit_reason": "TARGET_HIT",
                "timeframe": "5m"
            },
            {
                "trade_id": "TRD-VAL-002",
                "symbol": "TESTSYM",
                "status": "CLOSED",
                "date": "2026-11-17 10:15:00",
                "direction": "SELL",
                "setup_type": "BREAK_OF_STRUCTURE",
                "entry_price": 25200.0,
                "stop_loss": 25300.0,
                "exit_price": 25300.0,
                "realized_pnl_inr": -5000.0,
                "exit_reason": "STOP_LOSS",
                "timeframe": "15m"
            },
            {
                # Weekend trade - must be rejected by validator
                "trade_id": "TRD-VAL-003-WEEKEND",
                "symbol": "TESTSYM",
                "status": "CLOSED",
                "date": "2026-11-21 11:00:00", # Saturday
                "direction": "BUY",
                "setup_type": "PULLBACK",
                "entry_price": 25000.0,
                "stop_loss": 24900.0,
                "exit_price": 25200.0,
                "exit_reason": "TARGET_HIT"
            },
            {
                # Open trade - must be ignored
                "trade_id": "TRD-VAL-004-OPEN",
                "symbol": "TESTSYM",
                "status": "OPEN",
                "date": "2026-11-18 09:30:00",
                "direction": "BUY",
                "entry_price": 25000.0,
                "stop_loss": 24900.0
            }
        ]

        try:
            with open(test_journal, "w", encoding="utf-8") as f:
                json.dump(sample_trades, f)

            metrics = PerformanceAnalytics.get_performance_metrics("TESTSYM")
            
            # Weekend and Open trades rejected -> 2 valid closed trades
            self.assertEqual(metrics["total_setups_evaluated"], 2)
            self.assertEqual(metrics["wins_count"], 1)
            self.assertEqual(metrics["losses_count"], 1)
            self.assertEqual(metrics["win_rate_pct"], 50.0)

            # Trade 1: BUY entry=25000, sl=24900 (risk 100), exit=25240 -> R = (25240-25000)/100 = +2.40 R
            # Trade 2: SELL entry=25200, sl=25300 (risk 100), exit=25300 -> R = (25200-25300)/(25300-25200) = -1.00 R
            audit_trades = metrics["recent_audit_trades"]
            self.assertEqual(len(audit_trades), 2)
            t1 = audit_trades[0]
            t2 = audit_trades[1]

            self.assertEqual(t1["trade_id"], "TRD-VAL-001")
            self.assertEqual(t1["r_multiple"], 2.40)
            self.assertEqual(t1["risk_pts"], 100.0)
            self.assertEqual(t1["timeframe"], "5m")

            self.assertEqual(t2["trade_id"], "TRD-VAL-002")
            self.assertEqual(t2["r_multiple"], -1.00)
            self.assertEqual(t2["risk_pts"], 100.0)
            self.assertEqual(t2["timeframe"], "15m")

            # Expectancy: (0.5 * 2.40) - (0.5 * 1.00) = 1.20 - 0.50 = +0.70 R
            self.assertEqual(metrics["gross_expectancy_r"], 0.70)
            # Net Expectancy: 0.70 - 0.15 = +0.55 R
            self.assertEqual(metrics["net_expectancy_r"], 0.55)

        finally:
            if test_journal.exists():
                test_journal.unlink()

if __name__ == "__main__":
    unittest.main()
