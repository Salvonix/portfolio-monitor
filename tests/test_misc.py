import json
import socket

import pytest

from portmon import account, paths
from portmon.__main__ import main, show


def test_settings_merge_the_local_file_over_the_defaults(home):
    (paths.home() / "settings.local.json").write_text(json.dumps({"env": "real", "limits": {"beta": 2.0}}))
    st = paths.settings()
    assert st["env"] == "real" and st["limits"]["beta"] == 2.0
    assert st["limits"]["position_share"] == paths.DEFAULT_SETTINGS["limits"]["position_share"]


def test_the_local_folder_follows_portmon_home(home):
    assert paths.home() == home and paths.reports().parent == home


def test_demo_account_adds_up():
    a = account.demo_account()
    assert a.total_assets == pytest.approx(a.market_value + a.cash)
    assert account.Account.from_dict(a.to_dict()) == a


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_read_account_says_when_opend_is_not_running():
    with pytest.raises(account.OpenDError, match="not running"):
        account.read_account(port=free_port())


def test_show_without_a_report(capsys):
    assert "No report yet" in show(None)
    assert main(["show"]) == 0
    assert "No report yet" in capsys.readouterr().out


def test_daily_bars_are_cached_for_a_few_hours(home):
    import os
    import time
    from datetime import date

    import pandas as pd

    from portmon import prices

    calls = []

    def fetch(s, a, b):
        calls.append(s)
        idx = pd.bdate_range("2026-12-01", periods=5)
        return pd.DataFrame({"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5}, index=idx)

    today = date(2026, 12, 30)
    prices.daily_bars(["spy"], fetch=fetch, today=today)
    out = prices.daily_bars(["SPY"], fetch=fetch, today=today)
    assert calls == ["SPY"] and list(out["SPY"]["close"]) == [1.5] * 5
    f = paths.home() / "prices" / "SPY.csv"
    old = time.time() - 7 * 3600
    os.utime(f, (old, old))
    prices.daily_bars(["SPY"], fetch=fetch, today=today)
    assert calls == ["SPY", "SPY"]


def test_opend_codes():
    from portmon.prices import code

    assert code("SPY") == "US.SPY" and code("JP.1699") == "JP.1699" and code("BRK.B") == "US.BRK.B"


def test_positions_in_yen_are_converted_to_dollars():
    from portmon.account import Position, to_account_currency

    jp = Position("1699", "NF Crude Oil", 50, 50, 673.2, 684.5, 34225.0, 565.0, 1.68, 100.0, market="JP",
                  currency="JPY")
    us = Position("NVDA", "NVIDIA", 1, 1, 131.7, 140.48, 140.48, 8.78, 6.69, 1.0)
    hk = Position("700", "Tencent", 100, 100, 400.0, 410.0, 41000.0, 1000.0, 2.5, 0.0, market="HK", currency="HKD")
    assert to_account_currency([jp, us, hk], "USD", {"JPY": 156.25}) == ["700 (HKD)"]
    assert jp.value == pytest.approx(219.04) and jp.pl == pytest.approx(3.616) and us.value == 140.48
    assert hk.value == 41000.0
