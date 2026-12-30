"""Your account through moomoo OpenD: assets, cash, buying power and positions. Read-only.

``read_account`` only queries: it sends no order and never needs the trade password. ``demo_account``
returns a made-up account, for the tests and for ``python -m portmon overlay --demo``.
"""
from __future__ import annotations

import math
import socket
from dataclasses import asdict, dataclass, field

import pandas as pd


@dataclass
class Position:
    symbol: str
    name: str
    qty: float
    sellable: float
    avg_cost: float
    price: float
    value: float
    pl: float
    pl_pct: float
    today_pl: float


@dataclass
class Account:
    env: str                       # "paper" or "real"
    acc_id: int
    currency: str
    total_assets: float
    cash: float
    market_value: float
    buying_power: float
    cash_buying_power: float
    withdrawable: float
    unrealized_pl: float
    realized_pl: float
    positions: list[Position] = field(default_factory=list)
    as_of: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> Account:
        d = dict(d)
        d["positions"] = [Position(**p) for p in d.get("positions", [])]
        return cls(**d)


class OpenDError(RuntimeError):
    pass


def opend_listening(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _num(v) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return math.nan
    return x


def read_account(env: str = "paper", currency: str = "USD", host: str = "127.0.0.1", port: int = 11111,
                 acc_id: int = 0) -> Account:
    """The account's summary and US positions now, through OpenD (queries only)."""
    if not opend_listening(host, port):
        raise OpenDError(f"OpenD is not running on {host}:{port}")
    import moomoo as mm

    trd_env = mm.TrdEnv.REAL if env == "real" else mm.TrdEnv.SIMULATE
    ctx = mm.OpenSecTradeContext(filter_trdmarket=mm.TrdMarket.US, host=host, port=port,
                                 security_firm=mm.SecurityFirm.FUTUJP)
    try:
        if not acc_id:
            ret, accs = ctx.get_acc_list()
            if ret != mm.RET_OK:
                raise OpenDError(f"accounts: {accs}")
            mine = accs[accs["trd_env"] == trd_env]
            if mine.empty:
                raise OpenDError(f"no {env} account in OpenD")
            acc_id = int(mine["acc_id"].iloc[0])
        ret, info = ctx.accinfo_query(trd_env=trd_env, acc_id=acc_id, refresh_cache=True,
                                      currency=getattr(mm.Currency, currency))
        if ret != mm.RET_OK:
            raise OpenDError(f"account info: {info}")
        ret, pos = ctx.position_list_query(trd_env=trd_env, acc_id=acc_id, refresh_cache=True)
        if ret != mm.RET_OK:
            raise OpenDError(f"positions: {pos}")
    finally:
        ctx.close()
    r = info.iloc[0]
    positions = []
    for _, p in (pos if len(pos) else pd.DataFrame()).iterrows():
        if _num(p.get("qty")) == 0:
            continue
        positions.append(Position(
            symbol=str(p["code"]).split(".", 1)[-1], name=str(p.get("stock_name", "")), qty=_num(p["qty"]),
            sellable=_num(p.get("can_sell_qty")), avg_cost=_num(p.get("average_cost", p.get("cost_price"))),
            price=_num(p.get("nominal_price")), value=_num(p.get("market_val")), pl=_num(p.get("pl_val")),
            pl_pct=_num(p.get("pl_ratio")), today_pl=_num(p.get("today_pl_val"))))
    return Account(env=env, acc_id=acc_id, currency=currency, total_assets=_num(r.get("total_assets")),
                   cash=_num(r.get("cash")), market_value=_num(r.get("market_val")),
                   buying_power=_num(r.get("power")), cash_buying_power=_num(r.get("net_cash_power")),
                   withdrawable=_num(r.get("avl_withdrawal_cash")), unrealized_pl=_num(r.get("unrealized_pl")),
                   realized_pl=_num(r.get("realized_pl")), positions=positions,
                   as_of=pd.Timestamp.now(tz="UTC").isoformat())


def demo_account() -> Account:
    """A made-up account (no connection needed): for the tests and the window's demo mode."""
    rows = [("NVDA", "NVIDIA", 30, 128.40, 140.11), ("AAPL", "Apple", 12, 318.00, 343.40),
            ("MSFT", "Microsoft", 6, 512.10, 531.69), ("QQQ", "Invesco QQQ", 4, 640.00, 674.72)]
    positions = []
    for sym, name, qty, cost, px in rows:
        value = qty * px
        positions.append(Position(sym, name, qty, qty, cost, px, round(value, 2), round(qty * (px - cost), 2),
                                  round((px / cost - 1) * 100, 2), round(value * 0.004, 2)))
    mv = sum(p.value for p in positions)
    cash = 3_200.0
    return Account(env="demo", acc_id=0, currency="USD", total_assets=round(mv + cash, 2), cash=cash,
                   market_value=round(mv, 2), buying_power=cash, cash_buying_power=cash, withdrawable=cash,
                   unrealized_pl=round(sum(p.pl for p in positions), 2), realized_pl=0.0, positions=positions,
                   as_of=pd.Timestamp.now(tz="UTC").isoformat())
