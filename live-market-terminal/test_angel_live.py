"""
Live Angel One SmartAPI Connection & Data-Pipeline Diagnostic Script.
Tests all 5 stages:
  1. TOTP Authentication
  2. REST Market Data (ltpData & getCandleData)
  3. Dynamic Futures Resolution & Option Chain Batch Poll
  4. SmartWebSocketV2 Live Tick Flow (10-second capture)
  5. FastAPI Endpoint Check (/api/version, /api/health, /api/overview)
"""

import os
import sys
import time
import traceback
from pathlib import Path

TERMINAL_DIR = Path(__file__).resolve().parent
if str(TERMINAL_DIR) not in sys.path:
    sys.path.insert(0, str(TERMINAL_DIR))

from dotenv import load_dotenv

load_dotenv(TERMINAL_DIR / ".env")
load_dotenv(TERMINAL_DIR.parent / ".env")

from data.angel_provider import get_angel_provider
from data.market_cache import get_global_cache
from data.market_status_manager import get_market_status_manager


def run_diagnostics():
    results = []
    ap = get_angel_provider()

    def record(stage: str, passed: bool, detail: str):
        results.append((stage, "PASS" if passed else "FAIL", detail))

    # Stage 1: TOTP Authentication
    auth_ok = False
    try:
        auth_ok = ap.authenticate()
        has_tokens = bool(ap.jwt_token and ap.feed_token)
        if auth_ok and has_tokens:
            record("1. TOTP Authentication", True, f"jwt_token len={len(ap.jwt_token)}, feed_token len={len(ap.feed_token)}")
        else:
            missing = [k for k in ("ANGEL_API_KEY", "ANGEL_CLIENT_ID", "ANGEL_MPIN", "ANGEL_TOTP_SECRET") if not os.getenv(k)]
            record("1. TOTP Authentication", False, f"authenticate()={auth_ok}, has_tokens={has_tokens}, missing_env={missing}")
    except Exception as e:
        record("1. TOTP Authentication", False, f"{type(e).__name__}: {e}\n{traceback.format_exc()}")

    # Stage 2: REST Market Data (ltpData & getCandleData)
    try:
        if not auth_ok or not ap.smart_api:
            raise RuntimeError("Skipped/Failed: Angel One SmartAPI not authenticated.")
        ltp_res = ap.smart_api.ltpData("NSE", "NIFTY", "99926000")
        ltp_val = float((ltp_res or {}).get("data", {}).get("ltp", 0.0) or 0.0)
        df_5m = ap.get_historical_candles("NIFTY", interval="5m", days=5)
        if ltp_val > 0 and df_5m is not None and not df_5m.empty:
            last_ts = df_5m.index[-1]
            last_close = float(df_5m["Close"].iloc[-1])
            record("2. REST Market Data (ltpData & getCandleData)", True, f"LTP={ltp_val}, 5m_bars={len(df_5m)}, last_ts={last_ts}, close={last_close}")
        else:
            record("2. REST Market Data (ltpData & getCandleData)", False, f"ltp_res={ltp_res}, candles={0 if df_5m is None else len(df_5m)}")
    except Exception as e:
        record("2. REST Market Data (ltpData & getCandleData)", False, f"{type(e).__name__}: {e}\n{traceback.format_exc()}")

    # Stage 3: Dynamic Futures Resolution & Option Chain Batch Poll
    fut_info = None
    try:
        if not auth_ok or not ap.smart_api:
            raise RuntimeError("Skipped/Failed: Angel One SmartAPI not authenticated.")
        fut_info = ap.resolve_nearest_nifty_future()
        opt_res = ap.poll_options_data(force=True)
        nifty_opt = (opt_res or {}).get("NIFTY", {})
        pcr = nifty_opt.get("pcr_oi")
        total_oi = (nifty_opt.get("total_call_oi", 0) or 0) + (nifty_opt.get("total_put_oi", 0) or 0)
        if fut_info and fut_info.get("token") and pcr is not None and total_oi > 0:
            record("3. Futures & Option Chain Poll", True, f"fut={fut_info.get('symbol')}({fut_info.get('token')}), PCR={pcr}, total_OI={total_oi}")
        else:
            record("3. Futures & Option Chain Poll", False, f"fut_info={fut_info}, nifty_opt={nifty_opt}")
    except Exception as e:
        record("3. Futures & Option Chain Poll", False, f"{type(e).__name__}: {e}\n{traceback.format_exc()}")

    # Stage 4: SmartWebSocketV2 Live Tick Flow (10-second capture)
    try:
        if not auth_ok or not ap.smart_api:
            raise RuntimeError("Skipped/Failed: Angel One SmartAPI not authenticated.")
        cache = get_global_cache()
        before_ts = cache.quotes.get("NIFTY", {}).get("timestamp")
        ap.start_websocket_stream()
        time.sleep(10.0)
        q_nifty = cache.quotes.get("NIFTY", {})
        fut_metrics = ap.get_futures_metrics()
        ws_connected = get_market_status_manager().websocket_connected
        spot_price = float(q_nifty.get("price", 0.0) or 0.0)
        if ws_connected and spot_price > 0 and (q_nifty.get("timestamp") != before_ts or fut_metrics.get("volume", 0) > 0):
            record("4. SmartWebSocketV2 (10s capture)", True, f"ws_connected={ws_connected}, NIFTY_price={spot_price}, fut_metrics={fut_metrics}")
        else:
            record("4. SmartWebSocketV2 (10s capture)", False, f"ws_connected={ws_connected}, q_nifty={q_nifty}, fut_metrics={fut_metrics}")
    except Exception as e:
        record("4. SmartWebSocketV2 (10s capture)", False, f"{type(e).__name__}: {e}\n{traceback.format_exc()}")
    finally:
        ap.ws_running = False

    # Stage 5: FastAPI Endpoint Check
    try:
        from fastapi.testclient import TestClient
        import web_server

        tc = TestClient(web_server.app)
        r_ver = tc.get("/api/version").json()
        r_health = tc.get("/api/health").json()
        r_over = tc.get("/api/overview").json()

        nifty_stat = r_health.get("market_data_status", {}).get("NIFTY", {})
        prov_conn = bool(nifty_stat.get("provider_connected", False))
        ws_conn = bool(nifty_stat.get("websocket_connected", False))
        tick_delta = float(nifty_stat.get("last_tick_delta_seconds", 9999.0))
        session_active = bool(nifty_stat.get("session_active", False))

        if prov_conn and (not session_active or (ws_conn and tick_delta < 15.0)) and "version" in r_ver and "quotes" in r_over:
            record("5. FastAPI Endpoints", True, f"version={r_ver.get('version')}, provider_connected={prov_conn}, ws_connected={ws_conn}, tick_delta={tick_delta}s, session_active={session_active}")
        else:
            record("5. FastAPI Endpoints", False, f"provider_connected={prov_conn}, ws_connected={ws_conn}, tick_delta={tick_delta}s, session_active={session_active}, version={r_ver}")
    except Exception as e:
        record("5. FastAPI Endpoints", False, f"{type(e).__name__}: {e}\n{traceback.format_exc()}")

    print("\n" + "=" * 90)
    print(f"{'STAGE':<46} | {'STATUS':<6} | DETAIL")
    print("-" * 90)
    for stage, status, detail in results:
        first_line = detail.splitlines()[0] if detail else ""
        print(f"{stage:<46} | {status:<6} | {first_line}")
        if status == "FAIL" and "\n" in detail:
            print(detail)
    print("=" * 90)


if __name__ == "__main__":
    run_diagnostics()
