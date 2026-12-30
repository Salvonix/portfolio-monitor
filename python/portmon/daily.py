"""The daily jobs: risk and market outlook, before the open and after the close.

``run("pre")`` is meant for about 30 minutes before the US open, ``run("post")`` for after the close.
Task Scheduler starts the pre job at 22:00 and 23:00 Tokyo, and it only runs at the one that falls
between 08:45 and 09:30 New York time (23:00 in winter, 22:00 in summer, when New York is on daylight
time); the post job runs at 07:00 Tokyo. Both skip days the NYSE is closed. ``force=True`` runs anyway.

Each run writes ``reports/<NY date>-<pre|post>.json`` and ``reports/latest.json`` in the local folder
(see portmon.paths), which the window shows. The account part stays on this computer.
"""
from __future__ import annotations

import json
import math
import traceback
from datetime import time

import pandas as pd
from intraday.market_calendar import NY, session_bounds

from portmon import account as acct
from portmon import outlook, paths, prices, risk

KEEP = 120                       # report files kept (about two months of pre and post)


def due(when: str, now: pd.Timestamp) -> tuple[bool, str]:
    """Whether the job should run now, and why not."""
    ny = now.tz_convert(NY)
    try:
        _, close = session_bounds(ny.date())
    except ValueError:
        return False, f"{ny.date()} is not a NYSE trading day"
    t = ny.time()
    if when == "pre":
        if not (time(8, 45) <= t < time(9, 30)):
            return False, f"{t:%H:%M} ET is outside the pre-open window 08:45-09:30"
        return True, ""
    if t < pd.Timestamp(close).tz_convert(NY).time():
        return False, f"{t:%H:%M} ET is before today's close"
    return True, ""


def clean(x):
    """Make a structure JSON-safe: NaN and inf become None, numpy and pandas values plain ones."""
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if hasattr(x, "item") and not isinstance(x, (str, bytes)):
        x = x.item()
    if isinstance(x, float) and not math.isfinite(x):
        return None
    if isinstance(x, pd.Timestamp):
        return x.isoformat()
    return x


def option_chain(symbol: str, now: pd.Timestamp) -> pd.DataFrame:
    """The option chain (Yahoo, through intraday-quant's collector), cleaned.

    Outside market hours Yahoo's bids and asks are zero, which the collector rightly rejects; the
    outlook then prices each contract at its last trade instead (see :func:`last_trade_chain`).
    """
    from intraday.collect import chains

    raw = chains.fetch(symbol, now)
    try:
        return chains.clean(raw)
    except chains.ChainError:
        return last_trade_chain(raw)


def last_trade_chain(raw: pd.DataFrame, moneyness: float = 0.08, max_age_days: int = 5,
                     min_rows: int = 30) -> pd.DataFrame:
    """A chain priced at each contract's last trade (of the last few days), for when no quotes are live.

    Less precise than live quotes (the trades happened at different times), so the outlook says where
    the prices came from. Raises ValueError when too few contracts traded recently.
    """
    spot = float(raw["spot"].iloc[0])
    now = pd.Timestamp(raw["snapshot_ts"].iloc[0])
    age = now - pd.to_datetime(raw["last_trade_ts"], utc=True)
    keep = ((raw["strike"] - spot).abs().le(moneyness * spot) & raw["last"].gt(0) & raw["T"].gt(0)
            & age.le(pd.Timedelta(days=max_age_days)) & ~raw.duplicated(["expiry", "strike", "type"], keep="last"))
    out = raw[keep].copy()
    out["bid"] = out["ask"] = out["mid"] = out["last"]
    out = out.sort_values(["expiry", "type", "strike"]).reset_index(drop=True)
    if len(out) < min_rows or set(out["type"]) != {"C", "P"}:
        raise ValueError(f"only {len(out)} contracts traded in the last {max_age_days} days")
    out.attrs["source"] = "last trades"
    return out


def run(when: str, settings: dict | None = None, env: str | None = None, force: bool = False,
        now: pd.Timestamp | None = None, read_account=None, fetch_bars=None, fetch_snaps=None,
        fetch_chain=None) -> dict | None:
    """Run one job and write its report. Returns the report, or None when it was not due.

    The ``read_account``, ``fetch_bars``, ``fetch_snaps`` and ``fetch_chain`` hooks replace OpenD and
    Yahoo in the tests.
    """
    if when not in ("pre", "post"):
        raise ValueError("when is 'pre' or 'post'")
    st = settings or paths.settings()
    env = env or st["env"]
    now = now or pd.Timestamp.now(tz="UTC")
    ok, why = due(when, now)
    if not ok and not force:
        print(f"portmon {when}: skipped, {why}")
        return None
    host, port = st["opend_host"], st["opend_port"]
    errors: list[str] = []

    read_account = read_account or (lambda: acct.read_account(env, st["currency"], host, port))
    a = read_account()
    market = list(st["market_symbols"])
    symbols = [p.key for p in a.positions] + [risk.BENCH] + market
    failed: list[str] = []
    bars = prices.daily_bars(symbols, host=host, port=port, fetch=fetch_bars,
                             today=now.tz_convert(NY).date(), failed=failed)
    errors += [f"price history {f}" for f in failed]
    r = risk.compute(a, prices.closes(bars), st["limits"], st["sectors"], bars=bars, stops=st.get("stops"))

    try:
        snaps = (fetch_snaps or (lambda s: prices.snapshots(s, host, port)))(market)
    except Exception as exc:
        snaps = None
        errors.append(f"market snapshot: {exc}")
    chains = {}
    for s in market:
        try:
            chains[s] = (fetch_chain or option_chain)(s, now)
        except Exception as exc:
            errors.append(f"{s} option chain: {exc}")
    try:
        o = outlook.build(when, bars, snaps, chains, now, market)
    except Exception:
        o = None
        errors.append("outlook: " + traceback.format_exc(limit=2))

    report = clean({"when": when, "as_of": now.isoformat(), "ny_date": str(now.tz_convert(NY).date()),
                    "account": a.to_dict(), "risk": r, "outlook": o, "errors": errors})
    write(report)
    return report


def write(report: dict) -> None:
    d = paths.reports()
    text = json.dumps(report, indent=1)
    (d / f"{report['ny_date']}-{report['when']}.json").write_text(text, encoding="utf-8")
    tmp = d / "latest.json.tmp"
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(d / "latest.json")          # the window never reads a half-written file
    old = sorted(p for p in d.glob("*-*.json") if p.name != "latest.json")
    for p in old[:-KEEP]:
        p.unlink()


def latest() -> dict | None:
    p = paths.reports() / "latest.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
