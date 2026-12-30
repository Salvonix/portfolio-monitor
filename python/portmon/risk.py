"""Portfolio risk from the positions and a year of daily prices.

All numbers use the weights of today's positions over total assets (cash included), applied to past
daily returns: "if you had held exactly this for the last year". They describe the portfolio's risk,
not a forecast of tomorrow.

* exposure: invested share, cash share, the largest position, sectors;
* beta to SPY: per stock (covariance over variance of daily returns), and the weighted sum;
* volatility: daily and per year, from the covariance of the stocks' returns;
* Value-at-Risk 95%: the loss on a 1-in-20 bad day, from the history (5th percentile of the portfolio's
  past daily returns) and from the normal approximation (1.645 x daily vol); expected shortfall is the
  average loss on the days beyond it;
* correlation: the average pairwise correlation of the holdings (near 1: they all move together);
* stress: what a 5% SPY drop would cost through beta.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from portmon.account import Account

BENCH = "SPY"
Z95 = 1.6448536269514722

# Common US symbols' sectors (GICS level 1); anything else is "Other" unless settings["sectors"] names it.
SECTORS = {
    **dict.fromkeys(["AAPL", "MSFT", "NVDA", "AVGO", "AMD", "ORCL", "CRM", "ADBE", "INTC", "QCOM", "TXN",
                     "MU", "ARM", "PLTR", "CSCO", "IBM", "NOW", "AMAT", "LRCX", "SMCI", "TSM"], "Technology"),
    **dict.fromkeys(["GOOGL", "GOOG", "META", "NFLX", "DIS", "T", "VZ"], "Communication"),
    **dict.fromkeys(["AMZN", "TSLA", "HD", "MCD", "NKE", "SBUX", "BKNG"], "Consumer discretionary"),
    **dict.fromkeys(["WMT", "COST", "PG", "KO", "PEP"], "Consumer staples"),
    **dict.fromkeys(["JPM", "BAC", "GS", "MS", "V", "MA", "BRK.B", "WFC", "C", "COIN", "HOOD"], "Financials"),
    **dict.fromkeys(["UNH", "JNJ", "LLY", "PFE", "MRK", "ABBV"], "Health care"),
    **dict.fromkeys(["XOM", "CVX"], "Energy"),
    **dict.fromkeys(["SPY", "QQQ", "IWM", "DIA", "VOO", "VTI", "SOXL", "TQQQ", "SQQQ", "TLT", "GLD"], "ETF"),
}

LABELS = {
    "position_share": "Largest position",
    "sector_share": "Largest sector",
    "beta": "Beta to SPY",
    "var95_share": "VaR 95% (1 day)",
    "power_used": "Buying power used",
}


def returns(closes: pd.DataFrame) -> pd.DataFrame:
    return closes.sort_index().pct_change(fill_method=None).iloc[1:]


def betas(rets: pd.DataFrame, bench: str = BENCH) -> pd.Series:
    if bench not in rets:
        return pd.Series(dtype=float)
    out = {}
    for s in rets.columns:
        if s == bench:
            out[s] = 1.0
            continue
        pair = rets[[s, bench]].dropna()
        var = pair[bench].var()
        out[s] = float(pair[s].cov(pair[bench]) / var) if len(pair) > 20 and var > 0 else math.nan
    return pd.Series(out)


def compute(account: Account, closes: pd.DataFrame, limits: dict | None = None,
            sectors: dict | None = None, bench: str = BENCH) -> dict:
    """Every risk number for the account, as a JSON-ready dict (see the module docstring)."""
    total = account.total_assets
    pos = [p for p in account.positions if p.value == p.value and p.value != 0]
    values = pd.Series({p.symbol: p.value for p in pos}, dtype=float)
    w = values / total if total > 0 else values * 0
    sector_map = {**SECTORS, **(sectors or {})}
    by_sector = w.groupby(lambda s: sector_map.get(s, "Other")).sum().sort_values(ascending=False)

    out: dict = {
        "total_assets": total,
        "invested_share": float(w.sum()),
        "cash_share": float(account.cash / total) if total > 0 else math.nan,
        "positions": int(len(w)),
        "weights": {s: float(x) for s, x in w.sort_values(ascending=False).items()},
        "largest_position": [w.idxmax(), float(w.max())] if len(w) else [None, 0.0],
        "sectors": {s: float(x) for s, x in by_sector.items()},
        "largest_sector": [by_sector.index[0], float(by_sector.iloc[0])] if len(by_sector) else [None, 0.0],
        "power_used": float(account.market_value / (account.market_value + account.buying_power))
        if account.market_value + account.buying_power > 0 else 0.0,
    }

    held = [s for s in w.index if s in closes]
    missing = [s for s in w.index if s not in closes]
    out["no_history"] = missing
    rets = returns(closes[[c for c in dict.fromkeys([*held, bench]) if c in closes]])
    rets = rets.dropna(how="all")
    out["history_days"] = int(len(rets))
    if held and len(rets) > 20:
        r = rets[held].fillna(0.0)
        wv = w[held].to_numpy()
        port = r.to_numpy() @ wv                         # past daily returns of today's portfolio
        cov = np.cov(r.to_numpy(), rowvar=False, ddof=1).reshape(len(held), len(held))
        vol_d = float(math.sqrt(max(wv @ cov @ wv, 0.0)))
        var_hist = float(-np.percentile(port, 5))
        tail = port[port <= -var_hist]
        b = betas(rets, bench)
        beta = float(np.nansum([w[s] * b.get(s, math.nan) for s in held]))
        corr = r.corr().to_numpy()
        pairs = corr[np.triu_indices(len(held), 1)]
        out.update({
            "beta": beta,
            "betas": {s: float(b.get(s, math.nan)) for s in held},
            "vol_daily": vol_d,
            "vol_annual": vol_d * math.sqrt(252),
            "var95_hist": var_hist * total,
            "var95_normal": Z95 * vol_d * total,
            "var95_share": var_hist,
            "es95": float(-tail.mean()) * total if len(tail) else math.nan,
            "worst_day": [str(rets.index[int(np.argmin(port))].date()), float(port.min()) * total],
            "avg_correlation": float(np.nanmean(pairs)) if len(pairs) else math.nan,
            "correlation": {s: {t: float(corr[i, j]) for j, t in enumerate(held)} for i, s in enumerate(held)},
            "stress_spy_minus_5": -0.05 * beta * total,
        })
    out["warnings"] = warnings(out, limits or {})
    return out


def warnings(risk: dict, limits: dict) -> list[str]:
    """Plain-language lines for every number above its limit (paths.DEFAULT_SETTINGS["limits"])."""
    lines = []

    def over(key: str, value, text: str):
        lim = limits.get(key)
        if lim is not None and value is not None and value == value and value > lim:
            lines.append(text)

    sym, share = risk["largest_position"]
    over("position_share", share, f"{sym} is {share:.0%} of total assets (limit {limits.get('position_share', 0):.0%})")
    sec, sshare = risk["largest_sector"]
    over("sector_share", sshare, f"{sec} is {sshare:.0%} of total assets (limit {limits.get('sector_share', 0):.0%})")
    over("beta", risk.get("beta"), f"beta {risk.get('beta', 0):.2f}: moves more than the market "
                                   f"(limit {limits.get('beta', 0):.2f})")
    over("var95_share", risk.get("var95_share"), f"a 1-in-20 bad day loses {risk.get('var95_share', 0):.1%} "
                                                 f"(limit {limits.get('var95_share', 0):.1%})")
    over("power_used", risk["power_used"], f"{risk['power_used']:.0%} of buying power in use "
                                           f"(limit {limits.get('power_used', 0):.0%})")
    if risk.get("no_history"):
        lines.append("no price history for " + ", ".join(risk["no_history"]) + ": left out of beta and VaR")
    return lines
