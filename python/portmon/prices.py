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


def code(key: str) -> str:
    """OpenD's code for a key: "SPY" -> "US.SPY", "JP.1699" stays as it is."""
    return key if "." in key and key.split(".", 1)[0] in MARKETS else f"US.{key}"


MARKETS = {"US", "JP", "HK", "SH", "SZ", "SG", "AU", "MY", "CA"}


def _cache_file(key: str) -> Path:
    d = paths.home() / "prices"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{key.upper().replace('.', '_')}.csv"


def daily_bars(symbols, days: int = 365, host: str = "127.0.0.1", port: int = 11111,
               fetch=None, today: date | None = None, max_age_hours: float = 6.0,
               failed: list | None = None) -> dict[str, pd.DataFrame]:
    """Daily open/high/low/close per symbol (index: dates), cached per symbol for ``max_age_hours``.

    Keys are US symbols ("SPY") or market-prefixed codes ("JP.1699"). ``fetch(key, start, end) ->
    DataFrame with OHLC columns indexed by date`` replaces OpenD (tests). A symbol whose history fails
    (unknown to OpenD, no quote rights for its market) is left out and named in ``failed``.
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
            try:
                b = fetch(s, start.date(), today)
            except OpenDError as exc:
                if failed is not None:
                    failed.append(f"{s}: {exc}")
                continue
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
        try:
            return opend(symbol, start, end)
        except OpenDError:
            if code(symbol).startswith("US."):
                raise
            return yahoo(symbol, start, end)       # no OpenD quote rights for that market: try Yahoo

    def opend(symbol: str, start: date, end: date) -> pd.DataFrame:
        ctx = mm.OpenQuoteContext(host=host, port=port)
        try:
            frames, key = [], None
            for _ in range(20):
                ret, data, key = ctx.request_history_kline(code(symbol), start=str(start), end=str(end),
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


YAHOO_SUFFIX = {"JP": ".T", "HK": ".HK", "SG": ".SI", "AU": ".AX", "CA": ".TO"}


def yahoo(key: str, start: date, end: date) -> pd.DataFrame:
    """Daily bars from Yahoo for a non-US code ("JP.1699" -> "1699.T"), split-adjusted."""
    market, _, symbol = code(key).partition(".")
    if market not in YAHOO_SUFFIX:
        raise OpenDError(f"{key}: no Yahoo symbol for market {market}")
    try:
        import yfinance as yf
    except ImportError as exc:
        raise OpenDError(f"{key}: yfinance is not installed") from exc
    try:
        df = yf.Ticker(symbol + YAHOO_SUFFIX[market]).history(start=str(start), end=str(end + timedelta(days=1)),
                                                               interval="1d", auto_adjust=True)
    except Exception as exc:  # network, rate limit
        raise OpenDError(f"{key}: Yahoo: {exc}") from exc
    if df is None or df.empty:
        raise OpenDError(f"{key}: Yahoo has no history for {symbol + YAHOO_SUFFIX[market]}")
    df.columns = [c.lower() for c in df.columns]
    df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
    return df[OHLC]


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
