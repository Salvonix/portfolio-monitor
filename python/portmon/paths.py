"""Where the monitor keeps its files: a local folder outside any repository.

Windows: %LOCALAPPDATA%\\portfolio-monitor; elsewhere ~/.portfolio-monitor. ``PORTMON_HOME`` overrides
it (the tests use a temporary folder). It holds the daily reports (risk and outlook, as JSON), the
cache of daily prices and the optional settings file; your account data never goes to GitHub.
"""
from __future__ import annotations

import json
import os
from pathlib import Path


def home() -> Path:
    if os.environ.get("PORTMON_HOME"):
        p = Path(os.environ["PORTMON_HOME"])
    elif os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        p = Path(os.environ["LOCALAPPDATA"]) / "portfolio-monitor"
    else:
        p = Path.home() / ".portfolio-monitor"
    p.mkdir(parents=True, exist_ok=True)
    return p


def reports() -> Path:
    p = home() / "reports"
    p.mkdir(parents=True, exist_ok=True)
    return p


DEFAULT_SETTINGS = {
    "env": "paper",                 # "paper" or "real": which account the window and the reports read
    "currency": "USD",
    "refresh_seconds": 60,
    "opend_host": "127.0.0.1",
    "opend_port": 11111,
    "market_symbols": ["SPY", "QQQ"],
    "limits": {                     # risk warnings: a line turns orange above these
        "position_share": 0.25,     # one stock above 25% of total assets
        "sector_share": 0.40,       # one sector above 40%
        "beta": 1.3,
        "var95_share": 0.02,        # a 1-in-20 bad day losing more than 2% of total assets
        "power_used": 0.8,          # more than 80% of buying power in use
        "position_risk": 0.02,      # one position losing more than 2% of total assets at its stop
        "open_risk": 0.06,          # all stops hit losing more than 6% ("portfolio heat")
    },
    "stops": {},                    # your stop prices, e.g. {"NVDA": 120, "JP.1699": 640}; else 2 x ATR
    "sectors": {},                  # your own overrides, e.g. {"ARM": "Technology"}
}


def settings() -> dict:
    """Settings from settings.local.json in the home folder, over the defaults."""
    out = json.loads(json.dumps(DEFAULT_SETTINGS))
    path = home() / "settings.local.json"
    if path.exists():
        user = json.loads(path.read_text(encoding="utf-8"))
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(out.get(k), dict):
                out[k].update(v)
            else:
                out[k] = v
    return out
