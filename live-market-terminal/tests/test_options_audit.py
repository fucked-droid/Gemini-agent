import unittest
import sys
import os

# Ensure live-market-terminal is on sys.path
terminal_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if terminal_dir not in sys.path:
    sys.path.insert(0, terminal_dir)

from analytics.options_analytics import OptionsAnalytics

class TestOptionsAnalyticsLogic(unittest.TestCase):
    def setUp(self):
        self.analytics = OptionsAnalytics()

    def test_pcr_calculation_and_sentiment(self):
        # Sample chain with Call and Put OI and Volume
        chain = {
            "records": {
                "underlyingValue": 25750.0,
                "timestamp": "2026-11-22 15:30:00",
                "data": [
                    {
                        "strikePrice": 25700,
                        "CE": {"openInterest": 10000, "changeinOpenInterest": 1000, "totalTradedVolume": 50000, "change": -5.0, "impliedVolatility": 12.5},
                        "PE": {"openInterest": 15000, "changeinOpenInterest": 2500, "totalTradedVolume": 40000, "change": 10.0, "impliedVolatility": 13.0}
                    },
                    {
                        "strikePrice": 25800,
                        "CE": {"openInterest": 20000, "changeinOpenInterest": 3000, "totalTradedVolume": 60000, "change": -12.0, "impliedVolatility": 12.0},
                        "PE": {"openInterest": 18000, "changeinOpenInterest": 1500, "totalTradedVolume": 45000, "change": 5.0, "impliedVolatility": 12.8}
                    }
                ]
            }
        }
        res = self.analytics.get_options_intelligence_from_data(chain, spot_price=25750.0, symbol="NIFTY")

        # Total CE OI = 30000, Total PE OI = 33000 -> PCR OI = 33000 / 30000 = 1.10
        self.assertAlmostEqual(res["pcr_oi"], 1.10, places=2)

        # Total CE Vol = 110000, Total PE Vol = 85000 -> PCR Vol = 85000 / 110000 = 0.7727
        self.assertAlmostEqual(res["pcr_volume"], 0.77, places=2)

        # Sentiment methodology: 1.10 is NEUTRAL (0.85 < pcr < 1.20)
        self.assertEqual(res["pcr_sentiment"], "NEUTRAL")

    def test_price_plus_oi_buildup_classification(self):
        # 4 Quadrants:
        # 1. Price UP + OI UP = Long Buildup
        # 2. Price DOWN + OI UP = Short Buildup
        # 3. Price UP + OI DOWN = Short Covering
        # 4. Price DOWN + OI DOWN = Long Unwinding
        chain = {
            "records": {
                "underlyingValue": 25000.0,
                "data": [
                    {
                        "strikePrice": 25000,
                        "CE": {"openInterest": 5000, "changeinOpenInterest": 1000, "change": 15.0}, # Long Buildup
                        "PE": {"openInterest": 8000, "changeinOpenInterest": 2000, "change": -8.0}  # Short Buildup (Put Writing)
                    },
                    {
                        "strikePrice": 25100,
                        "CE": {"openInterest": 4000, "changeinOpenInterest": -500, "change": 20.0}, # Short Covering
                        "PE": {"openInterest": 3000, "changeinOpenInterest": -400, "change": -10.0} # Long Unwinding
                    }
                ]
            }
        }
        res = self.analytics.get_options_intelligence_from_data(chain, spot_price=25000.0, symbol="NIFTY")
        strikes = {s["strike"]: s for s in res["key_strikes"]}

        self.assertEqual(strikes[25000]["ce_buildup"], "LONG_BUILDUP")
        self.assertEqual(strikes[25000]["pe_buildup"], "SHORT_BUILDUP")
        self.assertEqual(strikes[25100]["ce_buildup"], "SHORT_COVERING")
        self.assertEqual(strikes[25100]["pe_buildup"], "LONG_UNWINDING")

    def test_confirmed_writing_logic(self):
        # Writing requires Price DOWN + OI UP (Short Buildup) on the contract
        chain = {
            "records": {
                "underlyingValue": 25000.0,
                "data": [
                    {
                        "strikePrice": 24900,
                        # Put OI increased heavily, but Put price also increased (Buy-side accumulation, NOT writing)
                        "CE": {"openInterest": 1000, "changeinOpenInterest": 0, "change": 0.0},
                        "PE": {"openInterest": 10000, "changeinOpenInterest": 5000, "change": 25.0} # Long Buildup (Put Buying)
                    },
                    {
                        "strikePrice": 25000,
                        # Put OI increased and Put price fell (True Short Buildup / Put Writing)
                        "CE": {"openInterest": 1000, "changeinOpenInterest": 0, "change": 0.0},
                        "PE": {"openInterest": 15000, "changeinOpenInterest": 4000, "change": -15.0} # Short Buildup (Put Writing)
                    }
                ]
            }
        }
        res = self.analytics.get_options_intelligence_from_data(chain, spot_price=25000.0, symbol="NIFTY")
        # 24900 is Put Buying (not writing)
        # 25000 is Confirmed Put Writing
        self.assertEqual(res["put_writing_status"], "CONFIRMED")
        self.assertEqual(res["heaviest_put_addition_strike"], 24900)
        self.assertEqual(res["heaviest_put_addition_chg"], 5000)

    def test_call_wall_and_put_floor_separation(self):
        # Total OI Wall vs OI Addition Strike
        chain = {
            "records": {
                "underlyingValue": 25000.0,
                "data": [
                    {
                        "strikePrice": 24800,
                        # Highest Total Put OI (Existing Put Floor)
                        "CE": {"openInterest": 1000, "changeinOpenInterest": 0, "change": 0.0},
                        "PE": {"openInterest": 50000, "changeinOpenInterest": 500, "change": -2.0}
                    },
                    {
                        "strikePrice": 24900,
                        # Highest New Put OI Addition (New Accumulation)
                        "CE": {"openInterest": 1000, "changeinOpenInterest": 0, "change": 0.0},
                        "PE": {"openInterest": 20000, "changeinOpenInterest": 10000, "change": -5.0}
                    },
                    {
                        "strikePrice": 25200,
                        # Highest Total Call OI (Existing Call Wall)
                        "CE": {"openInterest": 60000, "changeinOpenInterest": 200, "change": -1.0},
                        "PE": {"openInterest": 1000, "changeinOpenInterest": 0, "change": 0.0}
                    },
                    {
                        "strikePrice": 25100,
                        # Highest New Call OI Addition (New Accumulation)
                        "CE": {"openInterest": 25000, "changeinOpenInterest": 15000, "change": -8.0},
                        "PE": {"openInterest": 1000, "changeinOpenInterest": 0, "change": 0.0}
                    }
                ]
            }
        }
        res = self.analytics.get_options_intelligence_from_data(chain, spot_price=25000.0, symbol="NIFTY")

        # Existing Walls based on total OI
        self.assertEqual(res["major_support_strike"], 24800)
        self.assertEqual(res["major_support_oi"], 50000)
        self.assertEqual(res["major_resistance_strike"], 25200)
        self.assertEqual(res["major_resistance_oi"], 60000)

        # New Additions based on OI Change
        self.assertEqual(res["heaviest_put_addition_strike"], 24900)
        self.assertEqual(res["heaviest_put_addition_chg"], 10000)
        self.assertEqual(res["heaviest_call_addition_strike"], 25100)
        self.assertEqual(res["heaviest_call_addition_chg"], 15000)

    def test_atm_iv_scale_not_distorted(self):
        # Raw IV returned in data is e.g. 12.05 (percentage points). It must remain 12.05%, not multiplied to 1205%.
        chain = {
            "records": {
                "underlyingValue": 25000.0,
                "data": [
                    {
                        "strikePrice": 25000,
                        "CE": {"openInterest": 1000, "changeinOpenInterest": 0, "impliedVolatility": 12.05},
                        "PE": {"openInterest": 1000, "changeinOpenInterest": 0, "impliedVolatility": 13.55}
                    }
                ]
            }
        }
        res = self.analytics.get_options_intelligence_from_data(chain, spot_price=25000.0, symbol="NIFTY")
        self.assertAlmostEqual(res["atm_iv"], 12.80, places=2)
        self.assertLess(res["atm_iv"], 50.0) # Confirms it is around ~12.8%, never 1280%

    def test_strike_radar_multifactor_positioning_and_flags(self):
        # Test sample with 7 strikes to verify:
        # - Strike PCR calculation and handling of zero denominator
        # - Highest Call OI & Highest Put OI flags
        # - Highest Call Add & Highest Put Add flags
        # - Dynamic ATM strike identification based on spot
        # - Multifactor Positioning labels (Potential Support, Potential Resistance, Mixed Positioning, Unconfirmed)
        chain = {
            "records": {
                "underlyingValue": 25720.0,
                "expiryDates": ["26-Nov-2026", "03-Dec-2026"],
                "data": [
                    {
                        "strikePrice": 25600,
                        "expiryDate": "26-Nov-2026",
                        "CE": {"openInterest": 10000, "changeinOpenInterest": 1000, "change": 10.0},
                        "PE": {"openInterest": 60000, "changeinOpenInterest": 15000, "change": -5.0} # Put writing / support below spot
                    },
                    {
                        "strikePrice": 25650,
                        "expiryDate": "26-Nov-2026",
                        "CE": {"openInterest": 15000, "changeinOpenInterest": 2000, "change": 8.0},
                        "PE": {"openInterest": 96652, "changeinOpenInterest": 91419, "change": -12.0} # Heaviest Put OI & Addition!
                    },
                    {
                        "strikePrice": 25700,
                        "expiryDate": "26-Nov-2026",
                        "CE": {"openInterest": 70849, "changeinOpenInterest": 12000, "change": 5.0}, # Heaviest Call OI
                        "PE": {"openInterest": 75000, "changeinOpenInterest": 10000, "change": -2.0}
                    },
                    {
                        "strikePrice": 25750,
                        "expiryDate": "26-Nov-2026",
                        "CE": {"openInterest": 30000, "changeinOpenInterest": 5000, "change": -4.0},
                        "PE": {"openInterest": 20000, "changeinOpenInterest": -1000, "change": 6.0}
                    },
                    {
                        "strikePrice": 25800,
                        "expiryDate": "26-Nov-2026",
                        "CE": {"openInterest": 50000, "changeinOpenInterest": 8000, "change": -8.0}, # Call writing / resistance above spot
                        "PE": {"openInterest": 10000, "changeinOpenInterest": -2000, "change": 12.0}
                    },
                    {
                        "strikePrice": 25850,
                        "expiryDate": "26-Nov-2026",
                        "CE": {"openInterest": 40000, "changeinOpenInterest": 18354, "change": -10.0}, # Heaviest Call Addition!
                        "PE": {"openInterest": 5000, "changeinOpenInterest": 500, "change": 15.0}
                    },
                    {
                        "strikePrice": 25900,
                        "expiryDate": "26-Nov-2026",
                        "CE": {"openInterest": 0, "changeinOpenInterest": 0, "change": 0.0}, # Zero Call OI
                        "PE": {"openInterest": 1000, "changeinOpenInterest": 100, "change": 0.0}
                    }
                ]
            }
        }
        res = self.analytics.get_options_intelligence_from_data(chain, spot_price=25720.0, symbol="NIFTY")
        
        # 1. Dynamic ATM: spot is 25720.0, nearest strike is 25700
        self.assertEqual(res["atm_strike"], 25700)

        # 2. Highest OI calculations:
        # Highest Call OI: 25700 (70,849)
        self.assertEqual(res["major_resistance_strike"], 25700)
        self.assertEqual(res["major_resistance_oi"], 70849)

        # Highest Put OI: 25650 (96,652)
        self.assertEqual(res["major_support_strike"], 25650)
        self.assertEqual(res["major_support_oi"], 96652)

        # Highest Call Addition: 25850 (+18,354)
        self.assertEqual(res["heaviest_call_addition_strike"], 25850)
        self.assertEqual(res["heaviest_call_addition_chg"], 18354)

        # Highest Put Addition: 25650 (+91,419)
        self.assertEqual(res["heaviest_put_addition_strike"], 25650)
        self.assertEqual(res["heaviest_put_addition_chg"], 91419)

        # 3. Verify strike radar table flags & calculations
        stk_map = {s["strike"]: s for s in res["key_strikes"]}
        
        # Check ATM flag
        self.assertTrue(stk_map[25700]["is_atm"])
        self.assertFalse(stk_map[25650]["is_atm"])

        # Check Highest Flags
        self.assertTrue(stk_map[25700]["is_highest_ce_oi"])
        self.assertTrue(stk_map[25650]["is_highest_pe_oi"])
        self.assertTrue(stk_map[25850]["is_highest_ce_add"])
        self.assertTrue(stk_map[25650]["is_highest_pe_add"])

        # 4. Check Strike PCR & Zero Denominator handling
        # At 25650: PE OI 96652 / CE OI 15000 = 6.44
        self.assertAlmostEqual(stk_map[25650]["pcr"], 6.44, places=2)
        # At 25900: CE OI is 0 -> pcr should be 99.99 (infinity representation)
        self.assertEqual(stk_map[25900]["pcr"], 99.99)

        # 5. Check Positioning Labels
        # 25600 & 25650: Heavy Put OI & Put writing below spot -> Potential Support
        self.assertEqual(stk_map[25650]["positioning"], "Potential Support")
        # 25800 & 25850: Heavy Call OI & Call writing above spot -> Potential Resistance
        self.assertEqual(stk_map[25800]["positioning"], "Potential Resistance")
        self.assertEqual(stk_map[25850]["positioning"], "Potential Resistance")
        # 25700 (ATM): Both heavy Call and Put -> Mixed Positioning
        self.assertEqual(stk_map[25700]["positioning"], "Mixed Positioning")

    def test_dynamic_atm_recalculation_on_spot_change(self):
        # Ensure ATM adapts when spot moves from 25480 -> 25540 -> 25610
        chain = {
            "records": {
                "underlyingValue": 25500.0,
                "data": [
                    {"strikePrice": 25400, "CE": {"openInterest": 100}, "PE": {"openInterest": 100}},
                    {"strikePrice": 25500, "CE": {"openInterest": 100}, "PE": {"openInterest": 100}},
                    {"strikePrice": 25600, "CE": {"openInterest": 100}, "PE": {"openInterest": 100}},
                ]
            }
        }
        res1 = self.analytics.get_options_intelligence_from_data(chain, spot_price=25480.0, symbol="NIFTY")
        self.assertEqual(res1["atm_strike"], 25500)

        res2 = self.analytics.get_options_intelligence_from_data(chain, spot_price=25410.0, symbol="NIFTY")
        self.assertEqual(res2["atm_strike"], 25400)

        res3 = self.analytics.get_options_intelligence_from_data(chain, spot_price=25590.0, symbol="NIFTY")
        self.assertEqual(res3["atm_strike"], 25600)

if __name__ == "__main__":
    unittest.main()
