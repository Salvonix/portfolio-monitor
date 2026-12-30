import pandas as pd
import pytest

from portmon import demo, outlook

NY = "America/New_York"


@pytest.mark.parametrize("ny, session", [
    ("2026-12-30 08:00", "pre"), ("2026-12-30 10:00", "regular"), ("2026-12-30 17:00", "after"),
    ("2026-12-30 21:00", "overnight"), ("2026-12-31 03:00", "overnight"), ("2027-01-01 21:00", "closed"),
    ("2027-01-02 12:00", "closed"), ("2027-01-03 21:00", "overnight"),
])
def test_session_now(ny, session):
    assert outlook.session_now(pd.Timestamp(ny, tz=NY).tz_convert("UTC")) == session


def test_latest_price_prefers_the_current_session():
    snap = pd.Series({"last_price": 100.0, "pre_price": 101.0, "overnight_price": 100.5, "after_price": None})
    assert outlook.latest_price(snap, "pre") == (101.0, "pre")
    assert outlook.latest_price(snap, "overnight") == (100.5, "overnight")
    assert outlook.latest_price(pd.Series({"last_price": 99.0}), "pre") == (99.0, "last")


def bars(trend):
    idx = pd.bdate_range("2026-09-01", periods=80)
    close = pd.Series([100 * (1 + trend) ** i for i in range(80)], index=idx)
    return pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close})


def test_trend_readings():
    now = pd.Timestamp("2026-12-30 09:00", tz=NY).tz_convert("UTC")
    up = outlook.read_symbol("SPY", bars(0.003), None, None, now)
    down = outlook.read_symbol("SPY", bars(-0.003), None, None, now)
    assert up["readings"][0][0] == 1 and up["readings"][0][1].startswith("uptrend")
    assert down["readings"][0][0] == -1 and down["readings"][0][1].startswith("downtrend")


def test_pre_open_move_and_tone():
    now = pd.Timestamp("2026-12-30 09:00", tz=NY).tz_convert("UTC")
    snap = pd.Series({"last_price": 100.0, "prev_close_price": 100.0, "pre_price": 101.0})
    s = outlook.read_symbol("SPY", bars(0.003), snap, None, now)
    assert s["move"] == pytest.approx(0.01) and s["source"] == "pre"
    assert "+1.00% in the pre-market" in s["readings"][0][1]
    t = outlook.tone([s])
    assert t["label"] == "supportive" and "not a forecast" in t["note"]


def test_options_conditions_from_a_chain():
    pytest.importorskip("optlib")
    now = pd.Timestamp("2026-12-30 09:00", tz=NY).tz_convert("UTC")
    b = demo.bars(["SPY"], now.tz_convert(NY).date())["SPY"]
    s = outlook.read_symbol("SPY", b, None, demo.chain("SPY", now, sigma=0.16), now)
    o = s["options"]
    assert o["iv_1d"] == pytest.approx(0.16, rel=0.15)        # the chain was priced at 16% vol
    assert o["expected_move_pct"] == pytest.approx(o["iv_1d"] / 252 ** 0.5, rel=1e-6)
    assert o["gex_total"] < 0                    # the demo chain has twice the put open interest
    assert any("options expect" in t for _, t in s["readings"])
