"""Daily price history for the risk numbers, and the market's latest prices for the outlook.

Daily bars come from OpenD (``request_history_kline``, one year, split-adjusted) and are cached in the
local folder for a few hours, so a rerun does not ask OpenD again (moomoo limits how many symbols'
history an account can download in 30 days), while the pre-open and post-close jobs, 8 hours apart,
each get fresh prices.
"""
from __future__ import annotations

import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from portmon import paths
from portmon.account import OpenDError, opend_listening

OHLC = ["open", "high", "low", "close"]


def _cache_file(symbol: str) -> Path:
    d = paths.home() / "prices"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{symbol.upper()}.csv"


def daily_bars(symbols, days: int = 365, host: str = "127.0.0.1", port: int = 11111,
               fetch=None, today: date | None = None, max_age_hours: float = 6.0) -> dict[str, pd.DataFrame]:
    """Daily open/high/low/close per symbol (index: dates), cached per symbol for ``max_age_hours``.

    ``fetch(symbol, start, end) -> DataFrame with OHLC columns indexed by date`` replaces OpenD (tests).
    A symbol OpenD has no history for is left out.
    """
    today = today or date.today()
    start = pd.Timestamp(today - timedelta(days=days))
    out, missing = {}, []
    for s in dict.fromkeys(x.upper() for x in symbols):
        f = _cache_file(s)
        if f.exists() and time.time() - f.stat().st_mtime < max_age_hours * 3600:
            b = pd.read_csv(f, index_col=0, parse_dates=True)
            out[s] = b[b.index >= start]
        else:
            missing.append(s)
    if missing:
        fetch = fetch or _opend_fetch(host, port)
        for s in missing:
            b = fetch(s, start.date(), today)
            if b is None or not len(b):
                continue
            b = b[OHLC].astype(float).sort_index()
            b.index = pd.to_datetime(b.index)
            b.to_csv(_cache_file(s))
            out[s] = b
    return out


def closes(bars: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """The close columns side by side (index: dates, columns: symbols)."""
    return pd.DataFrame({s: b["close"] for s, b in bars.items()}).sort_index()


def _opend_fetch(host: str, port: int):
    if not opend_listening(host, port):
        raise OpenDError(f"OpenD is not running on {host}:{port}")
    import moomoo as mm

    def fetch(symbol: str, start: date, end: date) -> pd.DataFrame:
        ctx = mm.OpenQuoteContext(host=host, port=port)
        try:
            frames, key = [], None
            for _ in range(20):
                ret, data, key = ctx.request_history_kline(f"US.{symbol}", start=str(start), end=str(end),
                                                           ktype=mm.KLType.K_DAY, autype=mm.AuType.QFQ,
                                                           max_count=1000, page_req_key=key)
                if ret != mm.RET_OK:
                    raise OpenDError(f"{symbol}: {data}")
                frames.append(data)
                if key is None:
                    break
        finally:
            ctx.close()
        k = pd.concat(frames, ignore_index=True)
        k.index = pd.to_datetime(k["time_key"]).dt.normalize()
        return k[OHLC]

    return fetch


def snapshots(symbols, host: str = "127.0.0.1", port: int = 11111) -> pd.DataFrame:
    """Latest prices from OpenD's market snapshot: last, previous close, pre-market, after-hours, overnight."""
    if not opend_listening(host, port):
        raise OpenDError(f"OpenD is not running on {host}:{port}")
    import moomoo as mm

    ctx = mm.OpenQuoteContext(host=host, port=port)
    try:
        ret, snap = ctx.get_market_snapshot([f"US.{s}" for s in symbols])
    finally:
        ctx.close()
    if ret != mm.RET_OK:
        raise OpenDError(f"snapshot: {snap}")
    cols = ["code", "last_price", "prev_close_price", "pre_price", "after_price", "overnight_price"]
    snap = snap[[c for c in cols if c in snap.columns]].copy()
    snap["symbol"] = snap["code"].str.split(".", n=1).str[-1]
    return snap.set_index("symbol").drop(columns="code")
