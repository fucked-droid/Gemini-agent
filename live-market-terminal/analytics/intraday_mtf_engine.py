"""
3-Timeframe Intraday Trend Analysis Engine (1H, 15M, 5M).
Dedicated multi-timeframe engine for NIFTY 50 and BANKNIFTY intraday analysis:
- 1H (Higher Timeframe): Overall market direction (HH/HL/LH/LL, BOS/CHoCH, S/R, EMA 20/50)
- 15M (Intraday Trend): Intraday trend confirmation (Structure, Breakout/Pullback, VWAP, EMA 20/50, Volume)
- 5M (Entry Confirmation): Price-action entry trigger (BOS/CHoCH, Breakout+Retest, Rejection, Volume, SL/Target)
- Combined Decision: Strict priority hierarchy (1H -> 15M -> 5M) with conflict detection.
"""

import logging
import math
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import pandas as pd

from data.historical_data import HistoricalDataManager
from .indicators import TechnicalIndicators
from .market_structure import MarketStructureAnalyzer

logger = logging.getLogger("IntradayMTFEngine")


class IntradayMTFEngine:
    """
    Dedicated 3-Timeframe Intraday Analysis Engine for 1H, 15M, and 5M.
    """

    MIN_BARS_STRUCTURE = 10
    MIN_RISK_REWARD = 1.5

    @staticmethod
    def _safe_float(val: Any, default: float = 0.0) -> float:
        try:
            f = float(val)
            return f if math.isfinite(f) else default
        except (TypeError, ValueError):
            return default

    @classmethod
    def _prepare_df(
        cls,
        df: Optional[pd.DataFrame],
        timeframe: str,
        now_ist: Optional[datetime] = None,
    ) -> Optional[pd.DataFrame]:
        """Validates OHLCV DataFrame and drops any incomplete trailing live bar."""
        if df is None or not isinstance(df, pd.DataFrame) or df.empty:
            return None
        cleaned = HistoricalDataManager.validate_ohlc(df)
        if cleaned.empty or len(cleaned) < cls.MIN_BARS_STRUCTURE:
            return None
        confirmed = HistoricalDataManager.drop_incomplete_candle(cleaned, timeframe, now_ist=now_ist)
        if confirmed is None or len(confirmed) < cls.MIN_BARS_STRUCTURE:
            return None
        return confirmed

    @classmethod
    def _detect_bos_choch(
        cls,
        df: pd.DataFrame,
        sh_list: List[Dict[str, Any]],
        sl_list: List[Dict[str, Any]],
        struct_state: str,
    ) -> str:
        """Detects Break of Structure (BOS) or Change of Character (CHoCH) on confirmed closes."""
        if len(sh_list) < 2 or len(sl_list) < 2:
            return "NONE"

        close = cls._safe_float(df["Close"].iloc[-1])
        last_sh = sh_list[-1]["price"]
        last_sl = sl_list[-1]["price"]

        if struct_state == "BEARISH_EXPANSION" and close > last_sh:
            return "CHOCH_BULLISH"
        if struct_state == "BULLISH_EXPANSION" and close < last_sl:
            return "CHOCH_BEARISH"
        if close > last_sh:
            return "BOS_BULLISH"
        if close < last_sl:
            return "BOS_BEARISH"
        return "NONE"

    @classmethod
    def _format_structure_label(cls, struct_result: Dict[str, Any]) -> str:
        state = struct_result.get("structure_state", "NEUTRAL_CONSOLIDATION")
        if state == "BULLISH_EXPANSION":
            return "HH + HL (Bullish)"
        if state == "BEARISH_EXPANSION":
            return "LH + LL (Bearish)"
        if state == "BROADENING_RANGE":
            return "HH + LL (Broadening)"
        if state == "COMPRESSION_TRIANGLE":
            return "LH + HL (Compression)"
        return "Range / Consolidation"

    @classmethod
    def _ema_positioning(cls, close: float, ema20: float, ema50: float) -> Tuple[str, int]:
        """Evaluates EMA 20 and EMA 50 positioning. Returns (label, bias: +1/-1/0)."""
        if ema20 <= 0 or ema50 <= 0:
            return "Unavailable", 0
        if close > ema20 and ema20 > ema50 * 1.0002:
            return "Price > EMA20 > EMA50 (Bullish)", 1
        if close < ema20 and ema20 < ema50 * 0.9998:
            return "Price < EMA20 < EMA50 (Bearish)", -1
        if ema20 > ema50 * 1.0002:
            return "EMA20 > EMA50 (Pullback)", 1
        if ema20 < ema50 * 0.9998:
            return "EMA20 < EMA50 (Bounce)", -1
        return "EMA20 / EMA50 Flat (Sideways)", 0

    @classmethod
    def _volume_confirmation(cls, df: pd.DataFrame) -> Tuple[str, float]:
        """Compares latest confirmed candle volume to its 20-bar moving average."""
        if "Volume" not in df.columns or len(df) < 5:
            return "UNAVAILABLE", 0.0
        vol = df["Volume"].astype(float)
        latest_vol = cls._safe_float(vol.iloc[-1])
        avg_vol = cls._safe_float(vol.iloc[-min(20, len(vol)):].mean())
        if avg_vol <= 0:
            # Index feeds without exchange volume often report flat/zero volume
            return "AVERAGE (Index Vol)", 1.0
        ratio = round(latest_vol / avg_vol, 2)
        if ratio >= 1.2:
            return f"CONFIRMED ({ratio:.2f}x Avg)", ratio
        if ratio >= 0.85:
            return f"AVERAGE ({ratio:.2f}x Avg)", ratio
        return f"WEAK ({ratio:.2f}x Avg)", ratio

    @classmethod
    def _detect_rejection_candle(cls, df: pd.DataFrame) -> str:
        """Detects bullish or bearish wick rejection on the latest confirmed candle."""
        if len(df) < 2:
            return "NONE"
        row = df.iloc[-1]
        o = cls._safe_float(row["Open"])
        h = cls._safe_float(row["High"])
        l = cls._safe_float(row["Low"])
        c = cls._safe_float(row["Close"])
        total_range = h - l
        if total_range <= 0:
            return "NONE"

        body = abs(c - o)
        upper_wick = h - max(o, c)
        lower_wick = min(o, c) - l

        if lower_wick >= total_range * 0.5 and lower_wick > body * 1.5 and c >= o - total_range * 0.15:
            return "BULLISH_REJECTION"
        if upper_wick >= total_range * 0.5 and upper_wick > body * 1.5 and c <= o + total_range * 0.15:
            return "BEARISH_REJECTION"
        return "NONE"

    @classmethod
    def _detect_breakout_retest(
        cls,
        df: pd.DataFrame,
        support: float,
        resistance: float,
    ) -> str:
        """Detects breakout+retest or clean breakout/breakdown on recent bars."""
        if len(df) < 5:
            return "NONE"
        recent = df.iloc[-4:]
        latest = df.iloc[-1]
        close = cls._safe_float(latest["Close"])
        low = cls._safe_float(latest["Low"])
        high = cls._safe_float(latest["High"])
        open_p = cls._safe_float(latest["Open"])

        # Prior 15 bars excluding last 4 for reference range
        ref_slice = df.iloc[-min(20, len(df)):-4]
        if ref_slice.empty:
            return "NONE"
        ref_high = cls._safe_float(ref_slice["High"].max())
        ref_low = cls._safe_float(ref_slice["Low"].min())

        # Breakout & retest: earlier bar broke above ref_high, latest bar dipped near ref_high and closed bullish
        broke_up = (recent["Close"] > ref_high).any()
        if broke_up and low <= ref_high * 1.0015 and close > ref_high and close >= open_p:
            return "BREAKOUT_RETEST_BULLISH"
        if close > ref_high:
            return "BREAKOUT_BULLISH"

        broke_down = (recent["Close"] < ref_low).any()
        if broke_down and high >= ref_low * 0.9985 and close < ref_low and close <= open_p:
            return "BREAKDOWN_RETEST_BEARISH"
        if close < ref_low:
            return "BREAKDOWN_BEARISH"

        return "INSIDE_RANGE"

    @classmethod
    def analyze_1h_higher_timeframe(
        cls,
        df_1h: Optional[pd.DataFrame],
        now_ist: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """1H – Higher Timeframe Analysis: establishes overall market bias."""
        df = cls._prepare_df(df_1h, "1h", now_ist=now_ist)
        if df is None:
            return {
                "timeframe": "1H",
                "role": "Higher Timeframe Trend",
                "status": "INSUFFICIENT_DATA",
                "direction": "UNAVAILABLE",
                "market_structure": "Insufficient Data",
                "bos_choch": "NONE",
                "ema_position": "Unavailable",
                "ema20": None,
                "ema50": None,
                "support": None,
                "resistance": None,
                "last_candle_time": "--",
                "candle_count": 0 if df_1h is None else len(df_1h),
            }

        _, sc = TechnicalIndicators.calculate_all(df)
        struct = MarketStructureAnalyzer.analyze_structure(df)
        swings = MarketStructureAnalyzer.find_swings(df, window=2)
        bos_choch = cls._detect_bos_choch(
            df, swings["swing_highs"], swings["swing_lows"], struct.get("structure_state", "")
        )

        close = cls._safe_float(sc.get("close"))
        ema20 = cls._safe_float(sc.get("ema20"))
        ema50 = cls._safe_float(sc.get("ema50"))
        ema_label, ema_bias = cls._ema_positioning(close, ema20, ema50)

        struct_trend = struct.get("trend_type", "SIDEWAYS")
        lookback_close = cls._safe_float(df["Close"].iloc[-min(10, len(df))])
        bull_pts = (
            (1 if struct_trend == "BULLISH" else 0)
            + (1 if ema_bias > 0 else 0)
            + (1 if "BULLISH" in bos_choch else 0)
        )
        bear_pts = (
            (1 if struct_trend == "BEARISH" else 0)
            + (1 if ema_bias < 0 else 0)
            + (1 if "BEARISH" in bos_choch else 0)
        )

        if bull_pts >= 2 and bear_pts == 0:
            direction = "BULLISH"
        elif bear_pts >= 2 and bull_pts == 0:
            direction = "BEARISH"
        elif struct_trend in ("BULLISH", "BEARISH") and ema_bias == (1 if struct_trend == "BULLISH" else -1):
            direction = struct_trend
        elif ema_bias > 0 and close > ema20 > ema50 and close > lookback_close and struct_trend != "BEARISH":
            direction = "BULLISH"
        elif ema_bias < 0 and close < ema20 < ema50 and close < lookback_close and struct_trend != "BULLISH":
            direction = "BEARISH"
        else:
            direction = "SIDEWAYS"

        return {
            "timeframe": "1H",
            "role": "Higher Timeframe Trend",
            "status": "VALID",
            "direction": direction,
            "market_structure": cls._format_structure_label(struct),
            "bos_choch": bos_choch,
            "ema_position": ema_label,
            "ema20": round(ema20, 2),
            "ema50": round(ema50, 2),
            "support": round(cls._safe_float(struct.get("nearest_support")), 2),
            "resistance": round(cls._safe_float(struct.get("nearest_resistance")), 2),
            "close": round(close, 2),
            "last_candle_time": str(df.index[-1]),
            "candle_count": len(df),
        }

    @classmethod
    def analyze_15m_intraday_trend(
        cls,
        df_15m: Optional[pd.DataFrame],
        htf_direction: str = "SIDEWAYS",
        now_ist: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """15M – Intraday Trend Confirmation: confirms intraday alignment with 1H."""
        df = cls._prepare_df(df_15m, "15m", now_ist=now_ist)
        if df is None:
            return {
                "timeframe": "15M",
                "role": "Intraday Trend Confirmation",
                "status": "INSUFFICIENT_DATA",
                "direction": "UNAVAILABLE",
                "market_structure": "Insufficient Data",
                "vwap_position": "UNAVAILABLE",
                "vwap": None,
                "ema_position": "Unavailable",
                "ema20": None,
                "ema50": None,
                "volume_confirmation": "UNAVAILABLE",
                "volume_ratio": 0.0,
                "breakout_status": "NONE",
                "pullback_status": "NONE",
                "support": None,
                "resistance": None,
                "agrees_with_1h": None,
                "last_candle_time": "--",
                "candle_count": 0 if df_15m is None else len(df_15m),
            }

        _, sc = TechnicalIndicators.calculate_all(df)
        struct = MarketStructureAnalyzer.analyze_structure(df)
        close = cls._safe_float(sc.get("close"))
        vwap = cls._safe_float(sc.get("vwap"))
        ema20 = cls._safe_float(sc.get("ema20"))
        ema50 = cls._safe_float(sc.get("ema50"))
        support = cls._safe_float(struct.get("nearest_support"))
        resistance = cls._safe_float(struct.get("nearest_resistance"))

        ema_label, ema_bias = cls._ema_positioning(close, ema20, ema50)
        vol_label, vol_ratio = cls._volume_confirmation(df)
        breakout_status = cls._detect_breakout_retest(df, support, resistance)

        if vwap > 0 and close > vwap * 1.0003:
            vwap_pos = "ABOVE_VWAP"
            vwap_bias = 1
        elif vwap > 0 and close < vwap * 0.9997:
            vwap_pos = "BELOW_VWAP"
            vwap_bias = -1
        else:
            vwap_pos = "AT_VWAP"
            vwap_bias = 0

        # Pullback detection
        if ema_bias > 0 and close < ema20:
            pullback_status = "BULLISH_PULLBACK_TO_EMA"
        elif ema_bias < 0 and close > ema20:
            pullback_status = "BEARISH_BOUNCE_TO_EMA"
        else:
            pullback_status = "NONE"

        struct_trend = struct.get("trend_type", "SIDEWAYS")
        bull_score = (1 if struct_trend == "BULLISH" else 0) + (1 if ema_bias > 0 else 0) + (1 if vwap_bias > 0 else 0)
        bear_score = (1 if struct_trend == "BEARISH" else 0) + (1 if ema_bias < 0 else 0) + (1 if vwap_bias < 0 else 0)

        if bull_score >= 2 and bear_score == 0:
            direction = "BULLISH"
        elif bear_score >= 2 and bull_score == 0:
            direction = "BEARISH"
        elif "BREAKOUT_BULLISH" in breakout_status and vwap_bias >= 0:
            direction = "BULLISH"
        elif "BREAKDOWN_BEARISH" in breakout_status and vwap_bias <= 0:
            direction = "BEARISH"
        else:
            direction = "SIDEWAYS"

        agrees = (direction in ("BULLISH", "BEARISH") and direction == htf_direction)

        return {
            "timeframe": "15M",
            "role": "Intraday Trend Confirmation",
            "status": "VALID",
            "direction": direction,
            "market_structure": cls._format_structure_label(struct),
            "vwap_position": vwap_pos,
            "vwap": round(vwap, 2),
            "ema_position": ema_label,
            "ema20": round(ema20, 2),
            "ema50": round(ema50, 2),
            "volume_confirmation": vol_label,
            "volume_ratio": vol_ratio,
            "breakout_status": breakout_status,
            "pullback_status": pullback_status,
            "support": round(support, 2),
            "resistance": round(resistance, 2),
            "agrees_with_1h": agrees,
            "close": round(close, 2),
            "last_candle_time": str(df.index[-1]),
            "candle_count": len(df),
        }

    @classmethod
    def analyze_5m_entry_confirmation(
        cls,
        df_5m: Optional[pd.DataFrame],
        now_ist: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """
        5M – Entry Confirmation:
        Requires BOTH a valid price-action trigger (BOS/CHoCH, Breakout+Retest, or Rejection)
        AND defined risk (Stop-Loss + Target with R:R >= 1.5) to issue an entry setup.
        """
        df = cls._prepare_df(df_5m, "5m", now_ist=now_ist)
        if df is None:
            return {
                "timeframe": "5M",
                "role": "Entry Confirmation",
                "status": "INSUFFICIENT_DATA",
                "direction": "UNAVAILABLE",
                "entry_signal": "UNAVAILABLE",
                "market_structure": "Insufficient Data",
                "bos_choch": "NONE",
                "breakout_retest_status": "UNAVAILABLE",
                "rejection_candle": "NONE",
                "volume_confirmation": "UNAVAILABLE",
                "vwap_position": "UNAVAILABLE",
                "ema_position": "Unavailable",
                "suggested_entry_zone": "N/A",
                "entry_price": None,
                "stop_loss": None,
                "target_1": None,
                "target_2": None,
                "risk_reward_ratio": "N/A",
                "price_action_trigger": "NONE",
                "last_candle_time": "--",
                "candle_count": 0 if df_5m is None else len(df_5m),
            }

        _, sc = TechnicalIndicators.calculate_all(df)
        struct = MarketStructureAnalyzer.analyze_structure(df)
        swings = MarketStructureAnalyzer.find_swings(df, window=2)
        bos_choch = cls._detect_bos_choch(
            df, swings["swing_highs"], swings["swing_lows"], struct.get("structure_state", "")
        )

        close = cls._safe_float(sc.get("close"))
        vwap = cls._safe_float(sc.get("vwap"))
        ema20 = cls._safe_float(sc.get("ema20"))
        ema50 = cls._safe_float(sc.get("ema50"))
        atr = max(cls._safe_float(sc.get("atr"), close * 0.002), close * 0.001)
        support = cls._safe_float(struct.get("nearest_support"))
        resistance = cls._safe_float(struct.get("nearest_resistance"))

        ema_label, ema_bias = cls._ema_positioning(close, ema20, ema50)
        vol_label, vol_ratio = cls._volume_confirmation(df)
        retest_status = cls._detect_breakout_retest(df, support, resistance)
        rejection = cls._detect_rejection_candle(df)

        if vwap > 0 and close > vwap * 1.0003:
            vwap_pos = "ABOVE_VWAP"
        elif vwap > 0 and close < vwap * 0.9997:
            vwap_pos = "BELOW_VWAP"
        else:
            vwap_pos = "AT_VWAP"

        # Price-action trigger check (indicators alone are NOT sufficient)
        bullish_pa = (
            bos_choch in ("BOS_BULLISH", "CHOCH_BULLISH")
            or retest_status in ("BREAKOUT_RETEST_BULLISH", "BREAKOUT_BULLISH")
            or rejection == "BULLISH_REJECTION"
        )
        bearish_pa = (
            bos_choch in ("BOS_BEARISH", "CHOCH_BEARISH")
            or retest_status in ("BREAKDOWN_RETEST_BEARISH", "BREAKDOWN_BEARISH")
            or rejection == "BEARISH_REJECTION"
        )

        # Bullish & Bearish indicator alignment
        bull_ind = (ema_bias > 0 or close > ema20) and vwap_pos in ("ABOVE_VWAP", "AT_VWAP")
        bear_ind = (ema_bias < 0 or close < ema20) and vwap_pos in ("BELOW_VWAP", "AT_VWAP")

        entry_signal = "WAIT FOR CONFIRMATION"
        direction = "SIDEWAYS"
        pa_trigger = "NONE"
        entry_price: Optional[float] = None
        stop_loss: Optional[float] = None
        target_1: Optional[float] = None
        target_2: Optional[float] = None
        rr_str = "N/A"
        entry_zone = "Waiting for Price-Action Trigger"

        risk_pts = round(max(atr * 1.2, close * 0.0018, 10.0), 2)

        if bullish_pa and bull_ind and not bearish_pa:
            pa_trigger = (
                retest_status if "BULLISH" in retest_status
                else (bos_choch if "BULLISH" in bos_choch else rejection)
            )
            cand_entry = round(close, 2)
            recent_low = cls._safe_float(df["Low"].tail(5).min())
            sl_dist = max(cand_entry - recent_low, risk_pts)
            sl_dist = min(sl_dist, risk_pts * 2.0)
            cand_sl = round(cand_entry - sl_dist, 2)
            cand_t1 = round(cand_entry + sl_dist * 1.6, 2)
            cand_t2 = round(cand_entry + sl_dist * 2.4, 2)
            if cand_sl < cand_entry < cand_t1 and round((cand_t1 - cand_entry) / (cand_entry - cand_sl), 2) >= cls.MIN_RISK_REWARD:
                entry_signal = "BULLISH ENTRY SETUP"
                direction = "BULLISH"
                entry_price = cand_entry
                stop_loss = cand_sl
                target_1 = cand_t1
                target_2 = cand_t2
                rr_str = "1:1.6 / 1:2.4"
                entry_zone = f"₹{round(cand_entry - sl_dist * 0.25, 2):,.2f} – ₹{cand_entry:,.2f}"
        elif bearish_pa and bear_ind and not bullish_pa:
            pa_trigger = (
                retest_status if "BEARISH" in retest_status
                else (bos_choch if "BEARISH" in bos_choch else rejection)
            )
            cand_entry = round(close, 2)
            recent_high = cls._safe_float(df["High"].tail(5).max())
            sl_dist = max(recent_high - cand_entry, risk_pts)
            sl_dist = min(sl_dist, risk_pts * 2.0)
            cand_sl = round(cand_entry + sl_dist, 2)
            cand_t1 = round(cand_entry - sl_dist * 1.6, 2)
            cand_t2 = round(cand_entry - sl_dist * 2.4, 2)
            if cand_t1 < cand_entry < cand_sl and round((cand_entry - cand_t1) / (cand_sl - cand_entry), 2) >= cls.MIN_RISK_REWARD:
                entry_signal = "BEARISH ENTRY SETUP"
                direction = "BEARISH"
                entry_price = cand_entry
                stop_loss = cand_sl
                target_1 = cand_t1
                target_2 = cand_t2
                rr_str = "1:1.6 / 1:2.4"
                entry_zone = f"₹{cand_entry:,.2f} – ₹{round(cand_entry + sl_dist * 0.25, 2):,.2f}"
        elif struct.get("trend_type") == "SIDEWAYS" and retest_status == "INSIDE_RANGE":
            entry_signal = "NO TRADE"
            direction = "SIDEWAYS"
            entry_zone = "Range Chop — No Defined Trigger"

        return {
            "timeframe": "5M",
            "role": "Entry Confirmation",
            "status": "VALID",
            "direction": direction,
            "entry_signal": entry_signal,
            "market_structure": cls._format_structure_label(struct),
            "bos_choch": bos_choch,
            "breakout_retest_status": retest_status,
            "rejection_candle": rejection,
            "volume_confirmation": vol_label,
            "volume_ratio": vol_ratio,
            "vwap_position": vwap_pos,
            "ema_position": ema_label,
            "suggested_entry_zone": entry_zone,
            "entry_price": entry_price,
            "stop_loss": stop_loss,
            "target_1": target_1,
            "target_2": target_2,
            "risk_reward_ratio": rr_str,
            "price_action_trigger": pa_trigger,
            "close": round(close, 2),
            "last_candle_time": str(df.index[-1]),
            "candle_count": len(df),
        }

    @classmethod
    def combine_decisions(
        cls,
        tf_1h: Dict[str, Any],
        tf_15m: Dict[str, Any],
        tf_5m: Dict[str, Any],
        data_status: str = "HISTORICAL",
        last_updated: str = "--",
    ) -> Dict[str, Any]:
        """
        Synthesizes 1H -> 15M -> 5M using strict priority hierarchy.
        Never forces agreement and never lets 5M override an opposing 1H trend.
        """
        d1 = tf_1h.get("direction", "UNAVAILABLE")
        d15 = tf_15m.get("direction", "UNAVAILABLE")
        s5 = tf_5m.get("entry_signal", "UNAVAILABLE")
        d5 = tf_5m.get("direction", "UNAVAILABLE")

        if "UNAVAILABLE" in (d1, d15, s5):
            return {
                "overall_direction": "Insufficient Data",
                "timeframe_alignment": "Unavailable (Missing Candle Data)",
                "market_strength": "Insufficient Data",
                "entry_status": "WAIT",
                "risk_reward_ratio": "N/A",
                "combined_decision": "INSUFFICIENT DATA – WAIT",
                "reason": "One or more required timeframes (1H, 15M, 5M) lack sufficient confirmed candles.",
                "has_conflict": False,
                "data_status": "UNAVAILABLE" if d1 == "UNAVAILABLE" and d15 == "UNAVAILABLE" and s5 == "UNAVAILABLE" else data_status,
                "last_updated": last_updated,
            }

        has_conflict = False
        entry_status = "WAIT"
        rr_ratio = "N/A"

        # Case 1: 1H BULLISH
        if d1 == "BULLISH":
            overall_dir = "Bullish"
            if d15 == "BULLISH":
                if s5 == "BULLISH ENTRY SETUP" and tf_5m.get("stop_loss") is not None:
                    entry_status = "BUY"
                    rr_ratio = tf_5m.get("risk_reward_ratio", "1:1.5")
                    alignment = "Aligned (3/3 Bullish)"
                    strength = "Strong"
                    combined = "BULLISH BIAS – POTENTIAL BUY SETUP"
                    reason = (
                        f"1H and 15M trends are aligned Bullish. 5M confirmed {tf_5m.get('price_action_trigger')} "
                        f"with defined SL ₹{tf_5m.get('stop_loss'):,.2f} and Target ₹{tf_5m.get('target_1'):,.2f}."
                    )
                else:
                    alignment = "1H & 15M Bullish (Awaiting 5M)"
                    strength = "Moderate"
                    combined = "BULLISH BIAS – WAIT FOR 5M CONFIRMATION"
                    reason = "1H and 15M are Bullish, but 5M lacks a confirmed price-action entry trigger with defined risk."
            elif d15 == "BEARISH":
                has_conflict = True
                alignment = f"Conflicting (1H Bullish vs 15M Bearish, 5M {d5.title()})"
                strength = "Weak / Pullback"
                combined = "POSSIBLE PULLBACK – WAIT"
                reason = "1H remains Bullish, but 15M has shifted Bearish indicating an intraday pullback. Wait for 15M/5M realignment."
            else:
                has_conflict = (d5 == "BEARISH")
                alignment = f"Partial (1H Bullish, 15M Sideways, 5M {d5.title()})"
                strength = "Moderate"
                combined = "BULLISH HTF – 15M CONSOLIDATING (WAIT)"
                reason = "1H is Bullish, but 15M has not confirmed intraday trend continuation yet."

        # Case 2: 1H BEARISH
        elif d1 == "BEARISH":
            overall_dir = "Bearish"
            if d15 == "BEARISH":
                if s5 == "BEARISH ENTRY SETUP" and tf_5m.get("stop_loss") is not None:
                    entry_status = "SELL"
                    rr_ratio = tf_5m.get("risk_reward_ratio", "1:1.5")
                    alignment = "Aligned (3/3 Bearish)"
                    strength = "Strong"
                    combined = "BEARISH BIAS – POTENTIAL SELL SETUP"
                    reason = (
                        f"1H and 15M trends are aligned Bearish. 5M confirmed {tf_5m.get('price_action_trigger')} "
                        f"with defined SL ₹{tf_5m.get('stop_loss'):,.2f} and Target ₹{tf_5m.get('target_1'):,.2f}."
                    )
                elif d5 == "BULLISH" or s5 == "BULLISH ENTRY SETUP":
                    has_conflict = True
                    alignment = "Conflicting (1H & 15M Bearish vs 5M Bullish)"
                    strength = "Moderate"
                    combined = "POSSIBLE BEARISH-TREND PULLBACK – WAIT FOR CONFIRMATION"
                    reason = "5M shows a bullish bounce against Bearish 1H and 15M trends. Counter-trend BUY blocked."
                else:
                    alignment = "1H & 15M Bearish (Awaiting 5M)"
                    strength = "Moderate"
                    combined = "BEARISH BIAS – WAIT FOR 5M CONFIRMATION"
                    reason = "1H and 15M are Bearish, but 5M lacks a confirmed bearish price-action entry trigger."
            elif d15 == "BULLISH":
                has_conflict = True
                alignment = f"Conflicting (1H Bearish vs 15M Bullish, 5M {d5.title()})"
                strength = "Weak / Pullback"
                combined = "POSSIBLE BEARISH-TREND PULLBACK – WAIT"
                reason = "1H is Bearish while 15M is rebounding Bullish. Avoid counter-trend entries until alignment returns."
            else:
                has_conflict = (d5 == "BULLISH")
                alignment = f"Partial (1H Bearish, 15M Sideways, 5M {d5.title()})"
                strength = "Moderate"
                combined = "BEARISH HTF – 15M CONSOLIDATING (WAIT)"
                reason = "1H is Bearish, but 15M is sideways. Wait for 15M breakdown confirmation."

        # Case 3: 1H SIDEWAYS
        else:
            overall_dir = "Sideways"
            if d15 == "SIDEWAYS" and d5 == "SIDEWAYS":
                alignment = "Range-Bound (3/3 Sideways)"
                strength = "Weak / Choppy"
                combined = "NO CLEAR TREND – AVOID FORCING TRADES"
                reason = "All three timeframes (1H, 15M, 5M) are sideways/choppy. Preserve capital."
            else:
                has_conflict = (d15 != d5)
                alignment = f"Mixed (1H Sideways, 15M {d15.title()}, 5M {d5.title()})"
                strength = "Weak / Choppy"
                combined = "NO CLEAR HTF TREND – WAIT"
                reason = "1H higher timeframe lacks directional bias; avoid forcing intraday breakouts inside HTF range."

        return {
            "overall_direction": overall_dir,
            "timeframe_alignment": alignment,
            "market_strength": strength,
            "entry_status": entry_status,
            "risk_reward_ratio": rr_ratio,
            "combined_decision": combined,
            "reason": reason,
            "has_conflict": has_conflict,
            "data_status": data_status,
            "last_updated": last_updated,
        }

    @classmethod
    def evaluate(
        cls,
        tf_suite: Dict[str, pd.DataFrame],
        symbol: str = "NIFTY",
        data_status: str = "HISTORICAL",
        last_updated: str = "--",
        now_ist: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """
        Runs the complete 3-timeframe intraday intelligence pipeline for 1H, 15M, and 5M.
        Automatically aggregates 5M -> 15M/1H if higher timeframes are missing.
        """
        df_5m = tf_suite.get("5m")
        df_15m = tf_suite.get("15m")
        df_1h = tf_suite.get("60m") if tf_suite.get("60m") is not None and not tf_suite.get("60m").empty else tf_suite.get("1h")

        # Fallback aggregation from 5m if 15m or 1h is missing
        if (df_15m is None or df_15m.empty) and df_5m is not None and not df_5m.empty:
            df_15m = HistoricalDataManager.resample_candles(df_5m, "15m")
        if (df_1h is None or df_1h.empty) and df_5m is not None and not df_5m.empty:
            df_1h = HistoricalDataManager.resample_candles(df_5m, "1h")

        tf_1h = cls.analyze_1h_higher_timeframe(df_1h, now_ist=now_ist)
        tf_15m = cls.analyze_15m_intraday_trend(df_15m, htf_direction=tf_1h["direction"], now_ist=now_ist)
        tf_5m = cls.analyze_5m_entry_confirmation(df_5m, now_ist=now_ist)

        overall_bias = cls.combine_decisions(
            tf_1h, tf_15m, tf_5m, data_status=data_status, last_updated=last_updated
        )

        return {
            "symbol": symbol.upper(),
            "timeframes": {
                "1h": tf_1h,
                "15m": tf_15m,
                "5m": tf_5m,
            },
            "overall_bias": overall_bias,
            "data_status": overall_bias["data_status"],
            "last_updated": last_updated,
        }
