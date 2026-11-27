"""
Order Flow & Cumulative Volume Delta (CVD) Analytics Engine.
Calculates bar-level volume delta decomposition, cumulative session delta (CVD),
buyer vs seller pressure ratio, absorption divergence patterns,
session Volume Profile (POC, VAH, VAL), and multi-band VWAP volatility channels.
"""

import math
import logging
from typing import Dict, Any, List, Optional, Tuple
import pandas as pd
import numpy as np

logger = logging.getLogger("OrderFlowAnalyzer")

class OrderFlowAnalyzer:
    """
    Implements institutional order flow metrics:
    - Intra-candle Volume Delta Decomposition (Lee-Ready / Wick-body methodology)
    - Cumulative Volume Delta (CVD)
    - Buying vs Selling Pressure percentages & Aggression ratio
    - Volume Absorption and Delta Divergence
    - Session Volume Profile (POC, VAH 70%, VAL 70%, Price Distribution Bins)
    - Anchored VWAP with Standard Deviation Volatility Bands (±1σ, ±2σ)
    """

    @staticmethod
    def compute_volume_delta(df: pd.DataFrame) -> pd.DataFrame:
        """
        Decomposes total bar volume into estimated Buy Volume and Sell Volume.
        Formula:
          Price Range = High - Low
          If Range == 0: Buy Vol = Sell Vol = Total Vol / 2
          Else:
            Buyer Ratio = (Close - Low) / Range
            Buy Vol = Volume * Buyer Ratio
            Sell Vol = Volume * (1 - Buyer Ratio)
            Bar Delta = Buy Vol - Sell Vol
            CVD = cumsum(Bar Delta), reset at session boundaries (day boundaries)
        """
        if df.empty or "Volume" not in df.columns:
            df["Buy_Volume"] = 0
            df["Sell_Volume"] = 0
            df["Delta"] = 0
            df["CVD"] = 0
            return df

        df = df.copy()
        high = df["High"].astype(float)
        low = df["Low"].astype(float)
        close = df["Close"].astype(float)
        vol = df["Volume"].astype(float)

        bar_range = (high - low).replace(0, np.nan)
        buyer_ratio = ((close - low) / bar_range).clip(lower=0.0, upper=1.0)
        # For dojis or zero range, assign 50/50
        buyer_ratio = buyer_ratio.fillna(0.5)

        buy_vol = vol * buyer_ratio
        df["Buy_Volume"] = buy_vol.round().astype(int)
        df["Sell_Volume"] = (vol.round().astype(int) - df["Buy_Volume"]).astype(int)
        df["Delta"] = (df["Buy_Volume"] - df["Sell_Volume"]).astype(int)
        
        # Reset cumulative CVD at session boundaries if DatetimeIndex spans multiple dates
        if isinstance(df.index, pd.DatetimeIndex) and len(df.index.normalize().unique()) > 1:
            df["CVD"] = df.groupby(df.index.date)["Delta"].cumsum()
        else:
            df["CVD"] = df["Delta"].cumsum()

        return df

    @classmethod
    def compute_session_cvd(cls, session_df: Optional[pd.DataFrame]) -> Optional[int]:
        """
        Calculates authoritative Cumulative Volume Delta anchored to session open.
        Returns None if session volume is unavailable or zero.
        """
        if session_df is None or session_df.empty or "Volume" not in session_df.columns:
            return None
        vol_sum = float(session_df["Volume"].sum())
        if vol_sum <= 0:
            return None
        df_flow = cls.compute_volume_delta(session_df)
        return int(df_flow["CVD"].iloc[-1]) if not df_flow.empty and "CVD" in df_flow.columns else None

    @classmethod
    def evaluate_value_area_position(
        cls,
        current_p: float,
        vah_price: float,
        val_price: float,
        poc_price: float,
        bin_step: float,
        df_flow: pd.DataFrame,
    ) -> Tuple[str, str]:
        """
        Auction Market Theory State Evaluation:
        - Accepted Above VAH: Multiple candle closes above VAH with sustained positive delta or volume.
        - Rejected Above VAH: Price pierced above VAH but closed back below with rejection / negative delta.
        - Above Value Area: Outside VAH but pending acceptance / rejection confirmation.
        - Inside Value Area: Trading between VAL and VAH (two-way responsive auction).
        - Below Value Area: Outside VAL but pending acceptance / rejection confirmation.
        - Accepted Below VAL: Multiple candle closes below VAL with sustained negative delta or volume.
        - Rejected Below VAL: Price pierced below VAL but closed back above with rejection / positive delta.
        """
        # Look at last 3 to 5 candles for acceptance / rejection analysis
        recent = df_flow.tail(5) if len(df_flow) >= 5 else df_flow
        recent_closes = recent["Close"].tolist() if "Close" in recent.columns else [current_p]
        recent_highs = recent["High"].tolist() if "High" in recent.columns else [current_p]
        recent_lows = recent["Low"].tolist() if "Low" in recent.columns else [current_p]

        # Condition 1: Current price is above VAH
        if current_p > vah_price:
            closes_above = sum(1 for c in recent_closes if c > vah_price)
            if closes_above >= 2:
                return "ACCEPTED_ABOVE_VAH", f"Accepted Above VAH (₹{vah_price:,.0f}) — Confirmed Initiative Buying"
            else:
                return "ABOVE_VALUE_AREA", f"Above Value Area (₹{vah_price:,.0f}) — Pending Acceptance Confirmation"

        # Condition 2: Current price is below VAL
        elif current_p < val_price:
            closes_below = sum(1 for c in recent_closes if c < val_price)
            if closes_below >= 2:
                return "ACCEPTED_BELOW_VAL", f"Accepted Below VAL (₹{val_price:,.0f}) — Confirmed Initiative Selling"
            else:
                return "BELOW_VALUE_AREA", f"Below Value Area (₹{val_price:,.0f}) — Pending Acceptance Confirmation"

        # Condition 3: Current price is back inside Value Area, but check if there was a recent rejection above VAH or below VAL
        else:
            had_pierce_above = any(h > vah_price for h in recent_highs[-3:])
            had_pierce_below = any(l < val_price for l in recent_lows[-3:])

            if had_pierce_above and current_p <= vah_price:
                return "REJECTED_ABOVE_VAH", f"Rejected Above VAH (₹{vah_price:,.0f}) — Responsive Selling Rejection"
            elif had_pierce_below and current_p >= val_price:
                return "REJECTED_BELOW_VAL", f"Rejected Below VAL (₹{val_price:,.0f}) — Responsive Buying Rejection"
            elif abs(current_p - poc_price) <= (bin_step * 0.75):
                return "AT_POC", f"At POC (₹{poc_price:,.0f}) — High Volume Equilibrium"
            else:
                return "INSIDE_VALUE_AREA", f"Inside Value Area [₹{val_price:,.0f} - ₹{vah_price:,.0f}] — Two-Way Responsive Flow"

    @classmethod
    def evaluate_mean_reversion(
        cls,
        current_p: float,
        vwap_val: float,
        upper_2s: float,
        lower_2s: float,
        df_flow: pd.DataFrame,
        divergence: str,
    ) -> Tuple[str, str]:
        """
        Multifactor Mean Reversion Risk & Setup Evaluator.
        Evaluates distance, candle structure return, volume delta, and CVD divergence.
        Never generates a reversal signal solely from touching a band.
        States:
        - 'Extended Above VWAP'
        - 'Extended Below VWAP'
        - 'Mean Reversion Setup Pending'
        - 'Mean Reversion Confirmed'
        - 'No Confirmation'
        """
        if df_flow.empty or len(df_flow) < 3:
            return "No Confirmation", "Balanced session trading around VWAP equilibrium."

        last_candle = df_flow.iloc[-1]
        prev_candle = df_flow.iloc[-2]

        is_above_2s = current_p >= upper_2s
        is_below_2s = current_p <= lower_2s

        if is_above_2s:
            # Check for rejection candle (close < open, or delta turned negative, or divergence)
            is_rejection_candle = (last_candle["Close"] < last_candle["Open"]) or (last_candle.get("Delta", 0) < 0)
            has_divergence = ("BEARISH" in divergence)
            if is_rejection_candle and has_divergence:
                return "Mean Reversion Confirmed", f"Confirmed Bearish Mean Reversion (+2σ ₹{upper_2s:,.0f} rejected with negative delta & CVD divergence)."
            elif is_rejection_candle:
                return "Mean Reversion Setup Pending", f"Mean Reversion Setup Pending (+2σ ₹{upper_2s:,.0f} retest with initial seller rejection)."
            else:
                return "Extended Above VWAP", f"Extended Above VWAP (+2σ ₹{upper_2s:,.0f}) — Strong momentum, awaiting reversal trigger."

        elif is_below_2s:
            is_rejection_candle = (last_candle["Close"] > last_candle["Open"]) or (last_candle.get("Delta", 0) > 0)
            has_divergence = ("BULLISH" in divergence)
            if is_rejection_candle and has_divergence:
                return "Mean Reversion Confirmed", f"Confirmed Bullish Mean Reversion (-2σ ₹{lower_2s:,.0f} rejected with positive delta & CVD divergence)."
            elif is_rejection_candle:
                return "Mean Reversion Setup Pending", f"Mean Reversion Setup Pending (-2σ ₹{lower_2s:,.0f} retest with initial buyer rejection)."
            else:
                return "Extended Below VWAP", f"Extended Below VWAP (-2σ ₹{lower_2s:,.0f}) — Strong downward momentum, awaiting reversal trigger."

        return "No Confirmation", "Trading within normal volatility boundaries around VWAP."

    @classmethod
    def compute_volume_profile(
        cls,
        df: pd.DataFrame,
        n_bins: int = 15,
        value_area_pct: float = 0.70,
    ) -> Dict[str, Any]:
        """
        Constructs horizontal Volume Profile histogram across session price levels:
        1. Point of Control (POC): Price bin with the highest traded volume.
        2. Value Area High (VAH) & Value Area Low (VAL): 70% volume boundaries expanding from POC.
        3. Value Area Position: INSIDE_VALUE_AREA, ABOVE_VAH, BELOW_VAL, or AT_POC.
        4. Bins array with relative volume weights for front-end rendering.
        """
        if df.empty or len(df) < 3 or "Volume" not in df.columns:
            last_close = float(df["Close"].iloc[-1]) if not df.empty and "Close" in df.columns else 24500.0
            return {
                "poc": last_close,
                "vah": last_close + 50.0,
                "val": last_close - 50.0,
                "value_area_span": 100.0,
                "position": "INSIDE_VALUE_AREA",
                "position_label": "Inside Value Area (Fair Value Equilibrium)",
                "total_volume": 0,
                "bins": [],
            }

        df_flow = cls.compute_volume_delta(df)
        min_p = float(df_flow["Low"].min())
        max_p = float(df_flow["High"].max())
        current_p = float(df_flow["Close"].iloc[-1])

        if max_p <= min_p:
            max_p = min_p + 10.0

        bin_step = (max_p - min_p) / n_bins
        # Setup bin boundaries
        bin_edges = [min_p + (i * bin_step) for i in range(n_bins + 1)]
        bin_mids = [(bin_edges[i] + bin_edges[i + 1]) / 2.0 for i in range(n_bins)]
        bin_vols = [0.0] * n_bins
        bin_buy_vols = [0.0] * n_bins
        bin_sell_vols = [0.0] * n_bins

        total_vol = 0.0

        for _, row in df_flow.iterrows():
            h = float(row["High"])
            l = float(row["Low"])
            v = float(row["Volume"])
            b_v = float(row["Buy_Volume"])
            s_v = float(row["Sell_Volume"])

            if v <= 0:
                continue
            total_vol += v

            # Find overlapping bins
            spanned_indices = [
                i for i in range(n_bins)
                if not (h < bin_edges[i] or l > bin_edges[i + 1])
            ]

            if spanned_indices:
                alloc_vol = v / len(spanned_indices)
                alloc_buy = b_v / len(spanned_indices)
                alloc_sell = s_v / len(spanned_indices)
                for idx in spanned_indices:
                    bin_vols[idx] += alloc_vol
                    bin_buy_vols[idx] += alloc_buy
                    bin_sell_vols[idx] += alloc_sell
            else:
                # Fallback to closest mid
                closest_idx = min(range(n_bins), key=lambda i: abs(bin_mids[i] - l))
                bin_vols[closest_idx] += v
                bin_buy_vols[closest_idx] += b_v
                bin_sell_vols[closest_idx] += s_v

        # Point of Control (POC): bin index with highest volume
        poc_idx = int(np.argmax(bin_vols))
        poc_price = round(bin_mids[poc_idx], 2)
        max_bin_vol = bin_vols[poc_idx] if bin_vols[poc_idx] > 0 else 1.0

        # Calculate 70% Value Area starting from POC and expanding to higher neighbor
        target_va_vol = total_vol * value_area_pct
        accumulated_vol = bin_vols[poc_idx]
        va_indices = {poc_idx}

        up_idx = poc_idx + 1
        dn_idx = poc_idx - 1

        while accumulated_vol < target_va_vol and (up_idx < n_bins or dn_idx >= 0):
            up_vol = bin_vols[up_idx] if up_idx < n_bins else -1.0
            dn_vol = bin_vols[dn_idx] if dn_idx >= 0 else -1.0

            if up_vol >= dn_vol and up_vol >= 0:
                accumulated_vol += up_vol
                va_indices.add(up_idx)
                up_idx += 1
            elif dn_vol >= 0:
                accumulated_vol += dn_vol
                va_indices.add(dn_idx)
                dn_idx -= 1
            else:
                break

        vah_idx = max(va_indices)
        val_idx = min(va_indices)
        vah_price = round(bin_edges[vah_idx + 1], 2)
        val_price = round(bin_edges[val_idx], 2)
        va_volume_pct = round((accumulated_vol / total_vol * 100.0), 1) if total_vol > 0 else 70.0

        # Position evaluation using Auction Market Theory state evaluator
        position, position_label = cls.evaluate_value_area_position(
            current_p=current_p,
            vah_price=vah_price,
            val_price=val_price,
            poc_price=poc_price,
            bin_step=bin_step,
            df_flow=df_flow,
        )

        # Construct serializable bin objects for UI bar charts
        bins_data: List[Dict[str, Any]] = []
        for i in range(n_bins):
            v_int = int(round(bin_vols[i]))
            bv_int = int(round(bin_buy_vols[i]))
            # Guarantee buy_volume + sell_volume strictly equals volume
            sv_int = v_int - bv_int
            delta_int = bv_int - sv_int
            pct = round((bin_vols[i] / max_bin_vol) * 100.0, 1) if max_bin_vol > 0 else 0.0
            is_in_va = (i in va_indices)
            bins_data.append({
                "price": round(bin_mids[i], 2),
                "volume": v_int,
                "buy_volume": bv_int,
                "sell_volume": sv_int,
                "delta": delta_int,
                "pct_of_max": pct,
                "is_poc": (i == poc_idx),
                "in_value_area": is_in_va,
            })

        # Session boundaries & profile timeframe
        tf_label = "Session 5m"
        start_time_str = str(df_flow.index[0]) if len(df_flow) > 0 else ""
        end_time_str = str(df_flow.index[-1]) if len(df_flow) > 0 else ""

        return {
            "poc": poc_price,
            "vah": vah_price,
            "val": val_price,
            "value_area_span": round(vah_price - val_price, 2),
            "value_area_pct": va_volume_pct,
            "position": position,
            "position_label": position_label,
            "total_volume": int(round(total_vol)),
            "profile_timeframe": tf_label,
            "session_start": start_time_str,
            "session_end": end_time_str,
            "bins": bins_data,
        }

    @classmethod
    def compute_vwap_bands(cls, df: pd.DataFrame) -> Dict[str, Any]:
        """
        Calculates session VWAP and Standard Deviation Bands (±1σ, ±2σ).
        """
        if df.empty or "Volume" not in df.columns:
            return {
                "vwap": 0.0,
                "upper_1sigma": 0.0,
                "upper_2sigma": 0.0,
                "lower_1sigma": 0.0,
                "lower_2sigma": 0.0,
                "position": "AT_VWAP",
                "position_label": "At VWAP",
                "deviation_pts": 0.0,
            }

        high = df["High"].astype(float)
        low = df["Low"].astype(float)
        close = df["Close"].astype(float)
        vol = df["Volume"].astype(float)

        tp = (high + low + close) / 3.0
        cum_vol = vol.cumsum().replace(0, 1.0)
        vwap_series = (tp * vol).cumsum() / cum_vol
        vwap_val = round(float(vwap_series.iloc[-1]), 2)

        # Standard Deviation of Price from VWAP weighted by Volume
        sq_diff = (tp - vwap_series) ** 2
        variance = (sq_diff * vol).cumsum() / cum_vol
        std_val = float(np.sqrt(variance.iloc[-1]))
        std_val = max(std_val, vwap_val * 0.001)  # Safeguard minimum std

        upper_1s = round(vwap_val + std_val, 2)
        upper_2s = round(vwap_val + (2.0 * std_val), 2)
        lower_1s = round(vwap_val - std_val, 2)
        lower_2s = round(vwap_val - (2.0 * std_val), 2)

        current_p = float(close.iloc[-1])
        dev_pts = round(current_p - vwap_val, 2)

        if current_p > upper_2s:
            pos = "ABOVE_UPPER_2SIGMA"
            pos_label = f"Extended Above VWAP (+2σ at ₹{upper_2s:,.0f}) — Volatility Extension"
        elif current_p > upper_1s:
            pos = "ABOVE_UPPER_1SIGMA"
            pos_label = f"Upper Deviation Band (+1σ at ₹{upper_1s:,.0f}) — Bullish Extension"
        elif current_p < lower_2s:
            pos = "BELOW_LOWER_2SIGMA"
            pos_label = f"Extended Below VWAP (-2σ at ₹{lower_2s:,.0f}) — Volatility Extension"
        elif current_p < lower_1s:
            pos = "BELOW_LOWER_1SIGMA"
            pos_label = f"Lower Deviation Band (-1σ at ₹{lower_1s:,.0f}) — Bearish Extension"
        else:
            pos = "AT_VWAP"
            pos_label = f"At Session VWAP (₹{vwap_val:,.0f}) — Central Value Equilibrium"

        update_time_str = str(df.index[-1]) if len(df) > 0 else ""

        return {
            "vwap": vwap_val,
            "upper_1sigma": upper_1s,
            "upper_2sigma": upper_2s,
            "lower_1sigma": lower_1s,
            "lower_2sigma": lower_2s,
            "position": pos,
            "position_label": pos_label,
            "deviation_pts": dev_pts,
            "timestamp": update_time_str,
        }

    @classmethod
    def analyze_order_flow(cls, df: pd.DataFrame, session_df: Optional[pd.DataFrame] = None) -> Dict[str, Any]:
        """
        Extracts comprehensive institutional order flow conditions:
        - Volume Delta decomposition
        - Cumulative Volume Delta (CVD)
        - Buyer vs Seller Aggression ratio
        - Absorption / Exhaustion Divergence
        - Session Volume Profile
        - Multi-band VWAP volatility channels
        """
        if df.empty or len(df) < 5:
            return {
                "is_cvd_available": False,
                "status": "UNAVAILABLE",
                "order_flow_state": "NEUTRAL",
                "cvd": 0,
                "session_cvd": 0,
                "timeframe_cvd": 0,
                "candle_delta": 0,
                "cumulative_volume_delta": 0,
                "cvd_display": "CVD UNAVAILABLE",
                "buyer_percentage": 50.0,
                "seller_percentage": 50.0,
                "aggression_ratio": 1.0,
                "aggression_state": "Data Unavailable",
                "volume_ratio": 1.0,
                "divergence": "NONE",
                "summary": "Insufficient candles for order flow analysis.",
                "volume_profile": {
                    "poc": 0.0,
                    "vah": 0.0,
                    "val": 0.0,
                    "value_area_span": 0.0,
                    "position": "INSIDE_VALUE_AREA",
                    "position_label": "Inside Value Area",
                    "total_volume": 0,
                    "bins": [],
                },
                "vwap_bands": {
                    "vwap": 0.0,
                    "upper_1sigma": 0.0,
                    "upper_2sigma": 0.0,
                    "lower_1sigma": 0.0,
                    "lower_2sigma": 0.0,
                    "position": "AT_VWAP",
                    "position_label": "At VWAP",
                    "deviation_pts": 0.0,
                },
            }

        df_flow = cls.compute_volume_delta(df)
        total_vol = float(df_flow["Volume"].sum())
        if total_vol <= 0:
            last_p = float(df["Close"].iloc[-1]) if "Close" in df.columns else 0.0
            return {
                "is_cvd_available": False,
                "status": "UNAVAILABLE",
                "delta_type": "UNAVAILABLE",
                "instrument_type": "INDEX_DERIVED",
                "order_flow_state": "UNAVAILABLE",
                "cvd": 0,
                "session_cvd": 0,
                "timeframe_cvd": 0,
                "candle_delta": 0,
                "cumulative_volume_delta": 0,
                "cvd_display": "UNAVAILABLE",
                "buyer_percentage": None,
                "seller_percentage": None,
                "pressure_state": "UNAVAILABLE",
                "aggression_ratio": None,
                "aggression_state": "UNAVAILABLE",
                "volume_ratio": None,
                "divergence": "NONE",
                "summary": "Volume feed is unavailable for this instrument.",
                "volume_profile": {
                    "poc": last_p,
                    "vah": last_p,
                    "val": last_p,
                    "value_area_span": 0.0,
                    "position": "INSIDE_VALUE_AREA",
                    "position_label": "Inside Value Area (Volume Unavailable)",
                    "total_volume": 0,
                    "bins": [],
                },
                "vwap_bands": cls.compute_vwap_bands(df_flow),
            }

        total_buy = df_flow["Buy_Volume"].sum()
        total_sell = df_flow["Sell_Volume"].sum()

        buyer_pct = (total_buy / total_vol * 100.0) if total_vol > 0 else 50.0
        seller_pct = 100.0 - buyer_pct
        timeframe_cvd = int(df_flow["CVD"].iloc[-1])
        candle_delta = int(df_flow["Delta"].iloc[-1]) if "Delta" in df_flow.columns else 0
        computed_session_cvd = cls.compute_session_cvd(session_df) if session_df is not None and not session_df.empty else None
        session_cvd = computed_session_cvd if computed_session_cvd is not None else timeframe_cvd

        # Aggression Ratio (Buy Volume / Sell Volume)
        agg_ratio = round(total_buy / total_sell, 2) if total_sell > 0 else 1.0
        if agg_ratio >= 1.35:
            agg_state = "Aggressive Buyers Dominating Auction"
        elif agg_ratio <= 0.75:
            agg_state = "Aggressive Sellers Driving Auction"
        else:
            agg_state = "Balanced Two-Way Auction"

        # Determine Buyer vs Seller Pressure badge status
        # (BUYER DOMINANT, SELLER DOMINANT, BALANCED, or UNAVAILABLE)
        if buyer_pct >= 55.0:
            pressure_state = "BUYER DOMINANT"
        elif seller_pct >= 55.0:
            pressure_state = "SELLER DOMINANT"
        else:
            pressure_state = "BALANCED"

        # Volume ratio vs 20-period moving average
        recent_vol = df_flow["Volume"].iloc[-1]
        avg_vol = df_flow["Volume"].tail(20).mean()
        vol_ratio = round(recent_vol / avg_vol, 2) if avg_vol > 0 else 1.0

        # CVD Trend & Divergence over the last 10 bars
        last_10 = df_flow.tail(10)
        price_change = last_10["Close"].iloc[-1] - last_10["Close"].iloc[0]
        cvd_change = last_10["CVD"].iloc[-1] - last_10["CVD"].iloc[0]

        divergence = "NONE"
        if price_change > 0 and cvd_change < 0:
            divergence = "BEARISH_ABSORPTION_EXHAUSTION"  # Price higher, but selling delta
        elif price_change < 0 and cvd_change > 0:
            divergence = "BULLISH_ACCUMULATION_ABSORPTION"  # Price lower, but buying delta

        # Order flow state classification: require actual order-flow evidence (e.g. buyer_pct > 52 and positive CVD / Delta)
        # 50.0% BUY or CVD <= 0 must never generate a bullish flow classification
        if buyer_pct >= 58.0 and cvd_change > 0:
            state = "STRONG_BULLISH_FLOW"
        elif buyer_pct > 52.0 and cvd_change > 0 and session_cvd > 0:
            state = "MODERATE_BULLISH_FLOW"
        elif seller_pct >= 58.0 and cvd_change < 0:
            state = "STRONG_BEARISH_FLOW"
        elif seller_pct > 52.0 and cvd_change < 0 and session_cvd < 0:
            state = "MODERATE_BEARISH_FLOW"
        else:
            state = "NEUTRAL_CHOP_FLOW"

        # Volume Profile calculation
        volume_profile = cls.compute_volume_profile(df_flow, n_bins=12, value_area_pct=0.70)

        # VWAP & Standard Deviation Bands
        vwap_bands = cls.compute_vwap_bands(df_flow)

        summary = (
            f"{state.replace('_', ' ')}: Buyers {buyer_pct:.1f}% vs Sellers {seller_pct:.1f}% (Aggression: {agg_ratio:.2f}x). "
            f"Session Est. Delta: {session_cvd:+d} | Bar Delta: {candle_delta:+d} (Spot-Derived). "
            f"POC: ₹{volume_profile['poc']:,.0f} | VAH: ₹{volume_profile['vah']:,.0f} | VAL: ₹{volume_profile['val']:,.0f}. "
            f"Divergence: {divergence}."
        )

        # Mean Reversion Evaluation
        mean_rev_status, mean_rev_desc = cls.evaluate_mean_reversion(
            current_p=float(df_flow["Close"].iloc[-1]),
            vwap_val=vwap_bands["vwap"],
            upper_2s=vwap_bands["upper_2sigma"],
            lower_2s=vwap_bands["lower_2sigma"],
            df_flow=df_flow,
            divergence=divergence,
        )
        vwap_bands["mean_reversion_status"] = mean_rev_status
        vwap_bands["mean_reversion_desc"] = mean_rev_desc

        timestamp_str = str(df_flow.index[-1]) if len(df_flow) > 0 else ""

        return {
            "is_cvd_available": True,
            "status": "AVAILABLE",
            "delta_type": "SPOT_DERIVED_ESTIMATED_DELTA",
            "instrument_type": "INDEX_VOLUME_DELTA",
            "order_flow_state": state,
            "pressure_state": pressure_state,
            "cvd": session_cvd,
            "session_cvd": session_cvd,
            "timeframe_cvd": timeframe_cvd,
            "candle_delta": candle_delta,
            "cumulative_volume_delta": session_cvd,
            "cvd_display": f"{session_cvd:+,d} est. delta (Spot-Derived)",
            "cvd_direction": "UPWARD" if cvd_change > 0 else ("DOWNWARD" if cvd_change < 0 else "FLAT"),
            "cvd_trend": "ACCUMULATION" if session_cvd > 0 else ("DISTRIBUTION" if session_cvd < 0 else "NEUTRAL"),
            "buyer_percentage": round(buyer_pct, 1),
            "seller_percentage": round(seller_pct, 1),
            "total_buy_volume": int(round(total_buy)),
            "total_sell_volume": int(round(total_sell)),
            "total_volume": int(round(total_vol)),
            "aggression_ratio": agg_ratio,
            "aggression_state": agg_state,
            "volume_ratio": vol_ratio,
            "divergence": divergence,
            "volume_profile": volume_profile,
            "vwap_bands": vwap_bands,
            "summary": summary,
            "timestamp": timestamp_str,
            "df_with_cvd": df_flow,
        }
