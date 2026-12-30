import json

import pandas as pd
import pytest

from portmon import daily, demo, paths
from portmon.account import demo_account

NY = "America/New_York"


def at(ny):
    return pd.Timestamp(ny, tz=NY).tz_convert("UTC")


@pytest.mark.parametrize("tokyo, ok", [
    ("2026-12-30 23:00", True),        # winter: 09:00 New York
    ("2026-12-30 22:00", False),       # 08:00: too early
    ("2026-07-15 22:00", True),        # summer (daylight time): 09:00 New York
    ("2026-07-15 23:00", False),       # 10:00: the market is open
    ("2026-12-25 23:00", False),       # Christmas
    ("2027-01-02 23:00", False),       # a Saturday in New York
])
def test_pre_runs_only_before_the_open(tokyo, ok):
    assert daily.due("pre", pd.Timestamp(tokyo, tz="Asia/Tokyo").tz_convert("UTC"))[0] is ok


def test_post_runs_after_the_close_and_after_an_early_one():
    assert daily.due("post", at("2026-12-30 17:00"))[0]
    assert not daily.due("post", at("2026-12-30 15:00"))[0]
    assert daily.due("post", at("2026-12-24 13:30"))[0]          # early close at 13:00


def fakes(now, chain_fails=False):
    data = demo.bars(["NVDA", "AAPL", "MSFT", "QQQ", "SPY"], now.tz_convert(NY).date())

    def chain(s, n):
        if chain_fails:
            raise RuntimeError("Yahoo is down")
        return demo.chain(s, n)

    return dict(read_account=demo_account, fetch_bars=lambda s, a, b: data.get(s),
                fetch_snaps=lambda s: demo.snaps(now), fetch_chain=chain)


def test_run_writes_the_report_and_latest():
    pytest.importorskip("optlib")
    now = at("2026-12-30 09:00")
    rep = daily.run("pre", paths.settings(), now=now, **fakes(now))
    files = sorted(p.name for p in paths.reports().iterdir())
    assert files == ["2026-12-30-pre.json", "latest.json"]
    saved = json.loads((paths.reports() / "latest.json").read_text())
    assert saved == rep and saved["errors"] == []
    assert saved["account"]["positions"][0]["symbol"] == "NVDA"
    assert saved["risk"]["beta"] > 0 and saved["outlook"]["tone"]["label"] in ("supportive", "mixed", "cautious")
    assert "NaN" not in (paths.reports() / "latest.json").read_text()


def test_run_outside_its_window_does_nothing():
    now = at("2026-12-30 11:00")
    assert daily.run("pre", paths.settings(), now=now, **fakes(now)) is None
    assert not (paths.reports() / "latest.json").exists()


def test_a_failing_option_chain_is_reported_and_the_rest_still_runs():
    now = at("2026-12-30 17:00")
    rep = daily.run("post", paths.settings(), now=now, **fakes(now, chain_fails=True))
    assert any("Yahoo is down" in e for e in rep["errors"])
    assert rep["risk"]["beta"] > 0 and rep["outlook"]["symbols"][0]["options"] == {}


def test_old_reports_are_pruned(monkeypatch):
    monkeypatch.setattr(daily, "KEEP", 2)
    for d in ("2026-12-01", "2026-12-02", "2026-12-03"):
        daily.write({"ny_date": d, "when": "pre", "x": 1})
    assert sorted(p.name for p in paths.reports().iterdir()) == ["2026-12-02-pre.json", "2026-12-03-pre.json",
                                                                 "latest.json"]
