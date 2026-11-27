import unittest
import sys
import os
import pandas as pd
import numpy as np

terminal_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if terminal_dir not in sys.path:
    sys.path.insert(0, terminal_dir)

from analytics.order_flow import OrderFlowAnalyzer

class TestOrderFlowAudit(unittest.TestCase):
    def setUp(self):
        # Create a realistic 10-bar session DataFrame
        dates = pd.date_range("2026-11-22 09:15:00", periods=10, freq="5min")
        self.df = pd.DataFrame({
            "Open": [25700, 25710, 25720, 25730, 25740, 25750, 25745, 25735, 25730, 25735],
            "High": [25715, 25725, 25735, 25745, 25755, 25760, 25750, 25740, 25740, 25745],
            "Low":  [25695, 25705, 25715, 25725, 25735, 25730, 25725, 25720, 25720, 25725],
            "Close":[25710, 25720, 25730, 25740, 25750, 25735, 25730, 25725, 25735, 25740],
            "Volume":[1000, 1200, 1500, 2000, 2500, 1800, 1400, 1100, 1300, 1600]
        }, index=dates)

    def test_volume_profile_poc_and_value_area(self):
        vp = OrderFlowAnalyzer.compute_volume_profile(self.df, n_bins=10, value_area_pct=0.70)
        
        # 1. POC must be a non-zero price level and have highest volume
        poc = vp["poc"]
        self.assertGreater(poc, 25600)
        self.assertLess(poc, 25800)
        self.assertGreater(vp["total_volume"], 0)
        
        # Find the POC bin in bins array
        poc_bins = [b for b in vp["bins"] if b["is_poc"]]
        self.assertEqual(len(poc_bins), 1)
        poc_bin = poc_bins[0]
        max_vol = max(b["volume"] for b in vp["bins"])
        self.assertEqual(poc_bin["volume"], max_vol)

        # 2. Value Area High (VAH) >= POC >= Value Area Low (VAL)
        self.assertGreaterEqual(vp["vah"], poc)
        self.assertLessEqual(vp["val"], poc)
        self.assertGreaterEqual(vp["value_area_span"], 0)

        # 3. Value Area captures approximately 70% of volume
        self.assertGreaterEqual(vp["value_area_pct"], 65.0)

        # 4. Each bin's buy_volume + sell_volume must equal total bin volume
        for b in vp["bins"]:
            self.assertEqual(b["buy_volume"] + b["sell_volume"], b["volume"])
            self.assertEqual(b["delta"], b["buy_volume"] - b["sell_volume"])

    def test_buyer_vs_seller_aggression_and_percentages(self):
        res = OrderFlowAnalyzer.analyze_order_flow(self.df)
        
        buy_vol = res["total_buy_volume"]
        sell_vol = res["total_sell_volume"]
        tot_vol = buy_vol + sell_vol
        
        # Verify Buyer Percentage formula: Buy Volume / (Buy Volume + Sell Volume) * 100
        expected_buyer_pct = round((buy_vol / tot_vol) * 100.0, 1)
        expected_seller_pct = round(100.0 - expected_buyer_pct, 1)
        self.assertEqual(res["buyer_percentage"], expected_buyer_pct)
        self.assertEqual(res["seller_percentage"], expected_seller_pct)

        # Verify Aggression Ratio formula: Buy Volume / Sell Volume
        expected_ratio = round(buy_vol / sell_vol, 2)
        self.assertEqual(res["aggression_ratio"], expected_ratio)

        # Mathematical consistency: If ratio == 1.12, buyer % should be ~52.8%
        # Check that buyer percentage and aggression ratio never report conflicting values (e.g. 1.12x but 50% buyers)
        implied_buyer_pct = (expected_ratio / (expected_ratio + 1.0)) * 100.0
        self.assertAlmostEqual(res["buyer_percentage"], implied_buyer_pct, delta=1.5)

    def test_cvd_reconciliation(self):
        res = OrderFlowAnalyzer.analyze_order_flow(self.df)
        
        # CVD = sum of candle deltas
        df_flow = res["df_with_cvd"]
        sum_delta = df_flow["Delta"].sum()
        self.assertEqual(res["session_cvd"], sum_delta)
        self.assertEqual(res["cvd"], sum_delta)
        self.assertEqual(res["candle_delta"], int(df_flow["Delta"].iloc[-1]))

        # Non-zero volume must produce non-zero CVD delta or valid direction
        self.assertIn(res["cvd_direction"], ["UPWARD", "DOWNWARD", "FLAT"])
        self.assertIn(res["cvd_trend"], ["ACCUMULATION", "DISTRIBUTION", "NEUTRAL"])

    def test_auction_market_theory_states(self):
        # 1. Acceptance Above VAH: Multiple candle closes above VAH
        df_accepted_above = self.df.copy()
        df_accepted_above["Close"] = 25800 # Far above VAH
        res_above = OrderFlowAnalyzer.analyze_order_flow(df_accepted_above)
        self.assertEqual(res_above["volume_profile"]["position"], "ACCEPTED_ABOVE_VAH")

        # 2. Acceptance Below VAL: Multiple candle closes below VAL
        df_accepted_below = self.df.copy()
        df_accepted_below["Close"] = 25600 # Far below VAL
        res_below = OrderFlowAnalyzer.analyze_order_flow(df_accepted_below)
        self.assertEqual(res_below["volume_profile"]["position"], "ACCEPTED_BELOW_VAL")

    def test_vwap_and_standard_deviation_bands(self):
        vwap_res = OrderFlowAnalyzer.compute_vwap_bands(self.df)
        
        vwap = vwap_res["vwap"]
        u1 = vwap_res["upper_1sigma"]
        u2 = vwap_res["upper_2sigma"]
        l1 = vwap_res["lower_1sigma"]
        l2 = vwap_res["lower_2sigma"]

        # Ensure order: l2 < l1 < vwap < u1 < u2
        self.assertLess(l2, l1)
        self.assertLess(l1, vwap)
        self.assertLess(vwap, u1)
        self.assertLess(u1, u2)

    def test_mean_reversion_multifactor_evaluation(self):
        # Touching +2σ without negative delta or divergence should be 'Extended Above VWAP', not confirmed reversal
        status, _ = OrderFlowAnalyzer.evaluate_mean_reversion(
            current_p=25850,
            vwap_val=25700,
            upper_2s=25800,
            lower_2s=25600,
            df_flow=self.df, # bullish last candle
            divergence="NONE"
        )
        self.assertIn(status, ["Extended Above VWAP", "Mean Reversion Setup Pending"])

        # Touching +2σ WITH rejection candle and divergence produces 'Mean Reversion Confirmed'
        df_rej = self.df.copy()
        df_rej.loc[df_rej.index[-1], "Open"] = 25820
        df_rej.loc[df_rej.index[-1], "Close"] = 25790 # Red candle
        df_rej.loc[df_rej.index[-1], "Delta"] = -500
        status_conf, _ = OrderFlowAnalyzer.evaluate_mean_reversion(
            current_p=25810,
            vwap_val=25700,
            upper_2s=25800,
            lower_2s=25600,
            df_flow=df_rej,
            divergence="BEARISH_ABSORPTION_EXHAUSTION"
        )
        self.assertEqual(status_conf, "Mean Reversion Confirmed")

    def test_empty_or_zero_volume_handling(self):
        empty_df = pd.DataFrame()
        res = OrderFlowAnalyzer.analyze_order_flow(empty_df)
        self.assertFalse(res["is_cvd_available"])
        self.assertEqual(res["status"], "UNAVAILABLE")
        self.assertEqual(res["cvd_display"], "CVD UNAVAILABLE")

if __name__ == "__main__":
    unittest.main()
