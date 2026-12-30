"""The day's market conditions, before the open and after the close.

This is **not** a forecast of a bull or bear day: nothing here has shown it can tell one in advance
(intraday-quant's night study found that even the overnight move does not predict the regular session).
It lists the conditions a trader looks at, each with a plain reading:

* the move since the last close (overnight and pre-market before the open, the session after the close);
* the trend: the price against its 20- and 50-day averages, and the last 5 days;
* the move options expect for the next session (optlib, through intraday-quant's options signals);
* implied against realized volatility: options pricing more or less movement than recent days;
* dealer gamma: above the flip, dealers' hedging tends to damp moves; below it, to amplify them.

``tone`` counts the supportive and cautious readings. It is a summary of conditions, labelled as such.
"""
from __future__ import annotations

import math

import pandas as pd
from intraday.market_calendar import NY

RATE = 0.04


def session_now(now: pd.Timestamp) -> str:
    """Which US session ``now`` is in: overnight (20:00-04:00 ET), pre, regular, after, or closed."""
    ny = now.tz_convert(NY)
    if ny.weekday() == 5 or (ny.weekday() == 4 and ny.hour >= 20) or (ny.weekday() == 6 and ny.hour < 20):
        return "closed"
    m = ny.hour * 60 + ny.minute
    if m >= 20 * 60 or m < 4 * 60:
        return "overnight"
    if m < 9 * 60 + 30:
        return "pre"
    if m < 16 * 60:
        return "regular"
    return "after"


def latest_price(snap: pd.Series, session: str) -> tuple[float, str]:
    """The most recent price in a snapshot row for the session, and where it came from."""
    order = {"overnight": ["overnight_price", "after_price"], "pre": ["pre_price", "overnight_price"],
             "after": ["after_price"], "regular": [], "closed": ["after_price"]}[session]
    for col in [*order, "last_price"]:
        v = snap.get(col)
        if v is not None and v == v and float(v) > 0:
            return float(v), col.replace("_price", "")
    return math.nan, ""


def trend(bars: pd.DataFrame) -> dict:
    c = bars["close"].dropna()
    if len(c) < 50:
        return {}
    last = float(c.iloc[-1])
    return {"close": last, "ma20": float(c.iloc[-20:].mean()), "ma50": float(c.iloc[-50:].mean()),
            "ret5": float(last / c.iloc[-6] - 1), "ret20": float(last / c.iloc[-21] - 1),
            "close_date": str(c.index[-1].date())}


def options_view(chain: pd.DataFrame | None, bars: pd.DataFrame) -> dict:
    """Expected move, IV/RV and dealer gamma from an option chain, through intraday-quant and optlib."""
    if chain is None or not len(chain):
        return {}
    from intraday import options_signals as osig

    daily = bars.tail(21)
    s = osig.summary(chain, daily=daily)
    spot = s["spot"]
    return {
        "spot": spot,
        "iv_1d": s["atm_iv_trading_1d"],
        "expected_move": s["expected_move_1d"],
        "expected_move_pct": s["expected_move_1d"] / spot if spot else math.nan,
        "rv20": s.get("realized_vol_daily", math.nan),
        "iv_rv": s.get("iv_rv_daily", math.nan),
        "gex_total": s["gex_total"],
        "gamma_flip": s["gamma_flip"],
        "top_gamma_strike": s["top_gamma_strike"],
        "source": chain.attrs.get("source", "live quotes"),
    }


def read_symbol(symbol: str, bars: pd.DataFrame, snap: pd.Series | None, chain: pd.DataFrame | None,
                now: pd.Timestamp) -> dict:
    """Every condition for one index ETF, with its readings: list of (tone, text), tone in +1, 0, -1."""
    sess = session_now(now)
    out: dict = {"symbol": symbol, "session": sess, **trend(bars)}
    readings: list[tuple[int, str]] = []
    if snap is not None:
        prev = float(snap.get("prev_close_price", math.nan))
        px, src = latest_price(snap, sess)
        if sess in ("regular", "after", "closed") and snap.get("last_price") == snap.get("last_price"):
            # after the close: the session's own move, then the after-hours one
            last = float(snap["last_price"])
            out.update(price=last, move=last / prev - 1 if prev else math.nan, source="session")
            readings.append((_sign(out["move"], 0.003), f"{symbol} {out['move']:+.2%} on the day"))
            if src == "after" and last:
                ah = px / last - 1
                out["after_move"] = ah
                if abs(ah) >= 0.002:
                    readings.append((_sign(ah, 0.003), f"{ah:+.2%} after hours"))
        elif px == px and prev:
            out.update(price=px, move=px / prev - 1, source=src)
            where = {"overnight": "overnight", "pre": "in the pre-market"}.get(src, "since the close")
            readings.append((_sign(out["move"], 0.003), f"{symbol} {out['move']:+.2%} {where}"))
    if "ma50" in out:
        c, m20, m50 = out["close"], out["ma20"], out["ma50"]
        if c > m20 > m50:
            readings.append((1, f"uptrend: above its 20- and 50-day averages ({out['ret20']:+.1%} in 20 days)"))
        elif c < m20 < m50:
            readings.append((-1, f"downtrend: below its 20- and 50-day averages ({out['ret20']:+.1%} in 20 days)"))
        else:
            readings.append((0, f"no clear trend ({out['ret20']:+.1%} in 20 days)"))
    opt = options_view(chain, bars)
    out["options"] = opt
    if opt:
        src = "" if opt["source"] == "live quotes" else " (from last trades: market closed)"
        readings.append((0, f"options expect ±{opt['expected_move_pct']:.1%} (±${opt['expected_move']:.2f}) "
                            f"next session{src}"))
        ivrv = opt["iv_rv"]
        if ivrv == ivrv:
            if ivrv > 1.25:
                readings.append((-1, f"implied vol {ivrv:.2f}x realized: options price more movement "
                                     "than recent days (worry)"))
            elif ivrv < 0.85:
                readings.append((0, f"implied vol {ivrv:.2f}x realized: options price less movement "
                                    "than recent days"))
            else:
                readings.append((0, f"implied vol {ivrv:.2f}x realized: in line with recent days"))
        flip, spot = opt["gamma_flip"], opt["spot"]
        if flip == flip:
            if spot > flip:
                readings.append((1, f"above the gamma flip ({flip:.0f}): dealer hedging tends to damp moves"))
            else:
                readings.append((-1, f"below the gamma flip ({flip:.0f}): dealer hedging tends to amplify moves"))
        else:
            long = opt["gex_total"] > 0
            readings.append((1 if long else -1, "dealers net " + ("long" if long else "short")
                             + " gamma: moves tend to be " + ("damped" if long else "amplified")))
    out["readings"] = readings
    return out


def _sign(x: float, band: float) -> int:
    if x != x:
        return 0
    return 1 if x > band else -1 if x < -band else 0


def tone(symbols: list[dict]) -> dict:
    up = sum(1 for s in symbols for t, _ in s["readings"] if t > 0)
    down = sum(1 for s in symbols for t, _ in s["readings"] if t < 0)
    label = "supportive" if up >= down + 2 else "cautious" if down >= up + 2 else "mixed"
    return {"label": label, "supportive": up, "cautious": down,
            "note": "a count of today's conditions, not a forecast of the day"}


def build(when: str, bars: dict, snaps: pd.DataFrame | None, chains: dict, now: pd.Timestamp | None = None,
          symbols=("SPY", "QQQ")) -> dict:
    """The outlook report: one entry per symbol and the overall tone. ``when``: "pre" or "post"."""
    now = now or pd.Timestamp.now(tz="UTC")
    rows = []
    for s in symbols:
        if s not in bars:
            continue
        snap = snaps.loc[s] if snaps is not None and s in snaps.index else None
        rows.append(read_symbol(s, bars[s], snap, chains.get(s), now))
    return {"when": when, "as_of": now.isoformat(), "ny_time": now.tz_convert(NY).strftime("%a %H:%M ET"),
            "symbols": rows, "tone": tone(rows)}

