import math

import numpy as np
import pandas as pd
import pytest

from portmon import risk
from portmon.account import Account, Position


def account(positions, cash=1000.0, power=None):
    pos = [Position(s, s, q, q, px, px, q * px, 0.0, 0.0, 0.0) for s, q, px in positions]
    mv = sum(p.value for p in pos)
    return Account("paper", 1, "USD", mv + cash, cash, mv, cash if power is None else power, cash, cash,
                   0.0, 0.0, pos)


def closes(n=300, seed=1):
    rng = np.random.default_rng(seed)
    spy = rng.normal(0.0004, 0.01, n)
    idx = pd.bdate_range("2025-01-01", periods=n + 1)
    lev = 2 * spy                                       # a stock that moves exactly twice SPY
    own = rng.normal(0, 0.02, n)                        # one unrelated to SPY
    to_px = lambda r: 100 * np.concatenate([[1.0], np.cumprod(1 + r)])  # noqa: E731
    return pd.DataFrame({"SPY": to_px(spy), "LEV": to_px(lev), "OWN": to_px(own)}, index=idx)


def test_beta_exposure_and_stress():
    a = account([("LEV", 10, 100.0)], cash=1000.0)      # half invested in a beta-2 stock
    r = risk.compute(a, closes())
    assert r["betas"]["LEV"] == pytest.approx(2.0, abs=1e-9)
    assert r["beta"] == pytest.approx(1.0, abs=1e-9)    # 0.5 x 2
    assert r["invested_share"] == pytest.approx(0.5)
    assert r["cash_share"] == pytest.approx(0.5)
    assert r["stress_spy_minus_5"] == pytest.approx(-0.05 * 1.0 * 2000)


def test_var_matches_the_history_and_the_normal_approximation():
    c = closes(2000, seed=3)
    a = account([("OWN", 10, 100.0)], cash=0.0)
    r = risk.compute(a, c)
    rets = c["OWN"].pct_change().dropna()
    assert r["var95_hist"] == pytest.approx(-np.percentile(rets, 5) * 1000)
    assert r["var95_normal"] == pytest.approx(risk.Z95 * rets.std() * 1000)
    assert r["es95"] >= r["var95_hist"]
    assert r["var95_hist"] == pytest.approx(r["var95_normal"], rel=0.1)   # normal returns: both agree


def test_correlation_of_unrelated_and_related_holdings():
    r = risk.compute(account([("LEV", 5, 100.0), ("SPY", 5, 100.0)]), closes())
    assert r["avg_correlation"] == pytest.approx(1.0)
    r = risk.compute(account([("OWN", 5, 100.0), ("SPY", 5, 100.0)]), closes())
    assert abs(r["avg_correlation"]) < 0.15


def test_warnings_name_what_is_over_its_limit():
    limits = {"position_share": 0.25, "sector_share": 0.4, "beta": 1.3, "var95_share": 0.02, "power_used": 0.8}
    a = account([("LEV", 30, 100.0)], cash=500.0, power=500.0)
    r = risk.compute(a, closes(), limits, sectors={"LEV": "Technology"})
    text = " | ".join(r["warnings"])
    assert "LEV is 86%" in text and "Technology is 86%" in text
    assert "beta 1.71" in text and "buying power" in text


def test_positions_without_history_are_reported_not_hidden():
    a = account([("LEV", 10, 100.0), ("NEWIPO", 1, 50.0)])
    r = risk.compute(a, closes())
    assert r["no_history"] == ["NEWIPO"]
    assert any("NEWIPO" in w for w in r["warnings"])
    assert "beta" in r


def test_an_empty_account():
    r = risk.compute(account([], cash=500.0), closes())
    assert r["positions"] == 0 and r["invested_share"] == 0
    assert "beta" not in r and r["warnings"] == []
    assert not math.isnan(r["cash_share"])


def test_stop_risk_per_position_and_open_risk():
    idx = pd.bdate_range("2026-11-01", periods=30)
    flat = pd.DataFrame({"open": 100.0, "high": 102.0, "low": 98.0, "close": 100.0}, index=idx)   # ATR 4
    a = account([("AAA", 10, 100.0), ("BBB", 5, 100.0)], cash=500.0)                            # 2000 total
    r = risk.position_risk(a, {"AAA": flat, "BBB": flat}, stops={"bbb": 90})
    aaa, bbb = r["positions"]["AAA"], r["positions"]["BBB"]
    assert aaa["source"] == "2 ATR" and aaa["stop"] == pytest.approx(92.0)
    assert aaa["risk"] == pytest.approx(80.0) and aaa["risk_pct"] == pytest.approx(0.04)
    assert bbb["source"] == "yours" and bbb["risk"] == pytest.approx(50.0)
    assert r["open_risk_pct"] == pytest.approx(0.065)
    w = risk.warnings({"largest_position": [None, 0], "largest_sector": [None, 0], "power_used": 0,
                       "stop_risk": r}, {"open_risk": 0.06, "position_risk": 0.02})
    assert any("open risk 6.5%" in x for x in w) and any("AAA risks 4.0%" in x for x in w)


def test_stop_risk_of_a_yen_position_is_in_dollars():
    idx = pd.bdate_range("2026-11-01", periods=30)
    bars = pd.DataFrame({"open": 680.0, "high": 690.0, "low": 670.0, "close": 680.0}, index=idx)  # ATR 20 yen
    jp = Position("1699", "NF", 50, 50, 673.0, 684.5, 219.04, 3.6, 1.7, 0.0, market="JP", currency="JPY")
    a = Account("real", 1, "USD", 2000.0, 100.0, 1900.0, 100.0, 100.0, 100.0, 0.0, 0.0, [jp])
    r = risk.position_risk(a, {"JP.1699": bars})["positions"]["JP.1699"]
    assert r["stop"] == pytest.approx(644.5)                                  # yen
    assert r["risk"] == pytest.approx(40 * 50 * 219.04 / (684.5 * 50))       # dollars
