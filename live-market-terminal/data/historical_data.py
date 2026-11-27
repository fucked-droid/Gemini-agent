"""
Historical Data & Multi-Timeframe Resampling Manager.
Prepares, validates, and aggregates raw minute bars into 5m, 15m, 30m, and 60m
OHLCV datasets with strict invariant guarantees.
"""

import logging
from datetime import datetime, timedelta
from typing import Dict, Optional
import pandas as pd
import numpy as np

from config import get_ist_now

logger = logging.getLogger("HistoricalDataManager")

class HistoricalDataManager:
    """
    Handles candle validation, timestamp alignment, and multi-timeframe aggregation.
    """

    @staticmethod
    def validate_ohlc(df: pd.DataFrame) -> pd.DataFrame:
        """
        Validates and fixes basic OHLC invariants:
        - High >= Low
        - High >= max(Open, Close)
        - Low <= min(Open, Close)
        - Volume >= 0
        """
        if df.empty:
            return df

        df = df.copy()
        # Ensure column casing
        rename_map = {c: c.capitalize() for c in df.columns if c.lower() in ["open", "high", "low", "close", "volume"]}
        df.rename(columns=rename_map, inplace=True)

        for col in ["Open", "High", "Low", "Close"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")

        df["Volume"] = pd.to_numeric(df.get("Volume", 0), errors="coerce").fillna(0).astype(int)

        # Drop NaN closes
        df.dropna(subset=["Close"], inplace=True)
        if df.empty:
            return df

        # Invariant corrections
        df["High"] = np.maximum(df["High"], np.maximum(df["Open"], df["Close"]))
        df["Low"] = np.minimum(df["Low"], np.minimum(df["Open"], df["Close"]))
        df["Volume"] = np.maximum(df["Volume"], 0)

        return df

    @classmethod
    def resample_candles(cls, df_1m: pd.DataFrame, target_timeframe: str) -> pd.DataFrame:
        """
        Resamples 1-minute OHLCV data to target timeframe ('5m', '15m', '30m', '60m').
        """
        if df_1m.empty:
            return df_1m

        df = cls.validate_ohlc(df_1m)
        if not isinstance(df.index, pd.DatetimeIndex):
            if "Timestamp" in df.columns or "Datetime" in df.columns:
                col = "Timestamp" if "Timestamp" in df.columns else "Datetime"
                df[col] = pd.to_datetime(df[col])
                df.set_index(col, inplace=True)
            else:
                return df

        rule_map = {
            "1m": "1min",
            "3m": "3min",
            "5m": "5min",
            "15m": "15min",
            "30m": "30min",
            "60m": "60min",
            "1h": "60min",
        }
        rule = rule_map.get(target_timeframe.lower(), "5min")
        if rule == "1min":
            return df

        agg_spec = {
            "Open": "first",
            "High": "max",
            "Low": "min",
            "Close": "last",
            "Volume": "sum",
        }

        # Group by trading day and align intraday bars to NSE 09:15 IST session boundaries
        # (offset="15min" produces 09:15, 10:15, ..., 15:15 for 60min and 09:15, 09:30, ... for 15min)
        use_session_offset = rule in ("15min", "30min", "60min")
        daily_groups = []
        for _, day_df in df.groupby(df.index.date):
            if day_df.empty:
                continue
            if use_session_offset:
                part = day_df.resample(rule, closed="left", label="left", offset="15min").agg(agg_spec)
            else:
                part = day_df.resample(rule, closed="left", label="left").agg(agg_spec)
            part = part.dropna(subset=["Close"])
            if not part.empty:
                daily_groups.append(part)

        if not daily_groups:
            return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])

        resampled = pd.concat(daily_groups).sort_index()
        return cls.validate_ohlc(resampled)

    @staticmethod
    def drop_incomplete_candle(
        df: pd.DataFrame,
        timeframe: str,
        now_ist: Optional[datetime] = None,
    ) -> pd.DataFrame:
        """
        Excludes the trailing candle if its bar window has not yet closed relative to now_ist,
        preventing incomplete live candles from triggering premature candle-close signals.
        """
        if df is None or df.empty or len(df) < 2 or not isinstance(df.index, pd.DatetimeIndex):
            return df

        tf_minutes_map = {
            "1m": 1,
            "3m": 3,
            "5m": 5,
            "15m": 15,
            "30m": 30,
            "60m": 60,
            "1h": 60,
        }
        tf_mins = tf_minutes_map.get(timeframe.lower())
        if not tf_mins:
            return df

        ref_now = now_ist or get_ist_now()
        last_ts = df.index[-1]
        if hasattr(last_ts, "to_pydatetime"):
            last_dt = last_ts.to_pydatetime()
        else:
            last_dt = last_ts

        # Align timezone awareness
        if last_dt.tzinfo is None and ref_now.tzinfo is not None:
            ref_now = ref_now.replace(tzinfo=None)
        elif last_dt.tzinfo is not None and ref_now.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=None)

        bar_end = last_dt + timedelta(minutes=tf_mins)
        # Only drop if we are currently inside [last_dt, bar_end)
        if last_dt <= ref_now < bar_end:
            return df.iloc[:-1]
        return df

    @classmethod
    def build_timeframe_suite(cls, base_candles: pd.DataFrame, timeframes=None) -> Dict[str, pd.DataFrame]:
        """
        Given a base DataFrame of intraday candles, builds all supported timeframes.
        """
        if timeframes is None:
            timeframes = ["1m", "3m", "5m", "15m", "30m", "60m"]

        suite = {}
        for tf in timeframes:
            suite[tf] = cls.resample_candles(base_candles, tf)
        return suite
