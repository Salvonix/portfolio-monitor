"""Made-up data for ``--demo``: an account, a year of prices and a Black-Scholes option chain.

Nothing here touches OpenD or Yahoo; it is what the tests and ``python -m portmon overlay --demo`` use.
"""
from __future__ import annotations

import math
from datetime import date

import numpy as np
import pandas as pd
from intraday.market_calendar import NY, trading_days

from portmon.account import demo_account

DRIFT = {"SPY": (0.10, 0.16, 1.0), "QQQ": (0.14, 0.21, 1.2), "NVDA": (0.40, 0.48, 1.9),
         "AAPL": (0.12, 0.26, 1.1), "MSFT": (0.15, 0.24, 1.05)}
LAST = {"SPY": 688.20, "QQQ": 674.72, "NVDA": 140.11, "AAPL": 343.40, "MSFT": 531.69}


def bars(symbols, end: date, days: int = 260, seed: int = 7) -> dict[str, pd.DataFrame]:
    """Daily OHLC that share a market factor, ending at the demo account's prices."""
    rng = np.random.default_rng(seed)
    idx = pd.DatetimeIndex(trading_days(date(end.year - 2, 1, 1), end)[-days:])
    market = rng.standard_normal(len(idx))
    out = {}
    for s in symbols:
        mu, vol, beta = DRIFT.get(s, (0.08, 0.30, 1.0))
        own = rng.standard_normal(len(idx))
        mvol = 0.16 / math.sqrt(252)
        idio = math.sqrt(max((vol / math.sqrt(252)) ** 2 - (beta * mvol) ** 2, 1e-6))
        r = mu / 252 + beta * mvol * market + idio * own
        close = np.exp(np.cumsum(r))
        close *= LAST.get(s, 100.0) / close[-1]
        opn = close / np.exp(r) * np.exp(0.002 * rng.standard_normal(len(idx)))
        span = np.abs(rng.standard_normal(len(idx))) * vol / math.sqrt(252) * close * 0.6
        out[s] = pd.DataFrame({"open": opn, "high": np.maximum(opn, close) + span,
                               "low": np.minimum(opn, close) - span, "close": close}, index=idx)
    return out


def snaps(now: pd.Timestamp) -> pd.DataFrame:
    return pd.DataFrame({"last_price": [LAST["SPY"], LAST["QQQ"]],
                         "prev_close_price": [LAST["SPY"], LAST["QQQ"]],
                         "pre_price": [LAST["SPY"] * 1.0042, LAST["QQQ"] * 1.0061],
                         "after_price": [math.nan, math.nan],
                         "overnight_price": [LAST["SPY"] * 1.0031, LAST["QQQ"] * 1.0047]},
                        index=pd.Index(["SPY", "QQQ"], name="symbol"))


def chain(symbol: str, now: pd.Timestamp, sigma: float = 0.17) -> pd.DataFrame:
    """A Black-Scholes chain at one flat vol around the demo price, three weekly expiries, more put OI."""
    import optlib

    spot = LAST.get(symbol, 100.0)
    ny = now.tz_convert(NY)
    expiries = [d for d in trading_days(ny.date(), date(ny.year + 1, 3, 1)) if d.weekday() == 4][:3]
    rows = []
    for e in expiries:
        T = (pd.Timestamp(e).tz_localize(NY) + pd.Timedelta(hours=16) - now).total_seconds() / (365 * 86400)
        for K in np.round(np.arange(spot * 0.9, spot * 1.1, spot * 0.005)):
            for kind in ("C", "P"):
                ot = optlib.OptionType.Call if kind == "C" else optlib.OptionType.Put
                spec = optlib.OptionSpec(ot, optlib.ExerciseStyle.European, float(K), T)
                p = optlib.bs_price(spec, optlib.MarketData(spot, 0.04, 0.012, sigma)).price
                oi = int(4000 * math.exp(-((K / spot - 1) / 0.03) ** 2)) * (2 if kind == "P" else 1) + 50
                rows.append(dict(snapshot_ts=now, expiry=pd.Timestamp(e), T=T, strike=float(K), type=kind,
                                 bid=p, ask=p, mid=p, implied_vol=sigma, open_interest=oi, spot=spot))
    return pd.DataFrame(rows)


def report(when: str = "pre", now: pd.Timestamp | None = None) -> dict:
    """A full report from made-up data, written to the local folder like a real one."""
    from portmon import daily, paths

    if now is None:
        today = pd.Timestamp.now(tz=NY).normalize()
        now = (today + pd.Timedelta(hours=9)).tz_convert("UTC")
    end = now.tz_convert(NY).date()
    syms = ["NVDA", "AAPL", "MSFT", "QQQ", "SPY"]
    data = bars(syms, end)
    st = paths.settings()
    return daily.run(when, st, force=True, now=now, read_account=demo_account,
                     fetch_bars=lambda s, a, b: data.get(s), fetch_snaps=lambda s: snaps(now),
                     fetch_chain=chain)
