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
    market: str = "US"            # the exchange's market: US, JP, HK...
    currency: str = "USD"         # the currency of price and avg_cost (value and P&L are in the account's)

    @property
    def key(self) -> str:
        """The name used for price history: the symbol for US stocks, "JP.1699" for others."""
        return self.symbol if self.market == "US" else f"{self.market}.{self.symbol}"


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
    rates: dict = field(default_factory=dict)          # e.g. {"JPY": 156.2}: yen per account dollar
    unconverted: list = field(default_factory=list)    # positions left in their own currency

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> Account:
        d = dict(d)
        d["positions"] = [Position(**p) for p in d.get("positions", [])]
        return cls(**d)


class OpenDError(RuntimeError):
    pass


MARKET_CURRENCY = {"US": "USD", "JP": "JPY", "HK": "HKD", "SG": "SGD", "AU": "AUD", "CA": "CAD", "MY": "MYR",
                   "SH": "CNH", "SZ": "CNH"}


def to_account_currency(positions: list[Position], currency: str, rates: dict[str, float]) -> list[str]:
    """Convert each position's value and P&L into the account's currency, in place.

    OpenD gives a position's value and P&L in the stock's own currency (a Japanese ETF in yen).
    ``rates[c]`` is how many units of currency c one unit of the account's currency buys. Returns the
    positions that could not be converted (no rate for their currency).
    """
    missing = []
    for p in positions:
        if p.currency == currency:
            continue
        r = rates.get(p.currency)
        if not r:
            missing.append(f"{p.symbol} ({p.currency})")
            continue
        p.value, p.pl, p.today_pl = p.value / r, p.pl / r, p.today_pl / r
    return missing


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
    """The account's summary and positions now, through OpenD (queries only).

    Positions of every market are returned (a Japanese universal account holds US and JP stocks);
    their value and P&L are converted to the account's ``currency`` (OpenD gives them in the stock's own,
    yen for a Japanese ETF), with the rate implied by the account's total assets asked in both
    currencies. The price stays in the stock's own currency.
    """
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

        def assets(cur):
            ret, info = ctx.accinfo_query(trd_env=trd_env, acc_id=acc_id, refresh_cache=True,
                                          currency=getattr(mm.Currency, cur))
            if ret != mm.RET_OK:
                raise OpenDError(f"account info: {info}")
            return info

        info = assets(currency)
        # every market the account holds (position_market defaults to all of them)
        ret, pos = ctx.position_list_query(trd_env=trd_env, acc_id=acc_id, refresh_cache=True,
                                           currency=getattr(mm.Currency, currency))
        if ret != mm.RET_OK:
            raise OpenDError(f"positions: {pos}")
        r = info.iloc[0]
        # exchange rates: the same total assets asked in each currency the positions are held in
        needed = {str(p.get("currency") or MARKET_CURRENCY.get(str(p["code"]).split(".")[0], ""))
                  for _, p in pos.iterrows()} - {currency, ""} if len(pos) else set()
        rates = {}
        for cur in needed:
            try:
                other = _num(assets(cur).iloc[0].get("total_assets"))
                if other > 0 and _num(r.get("total_assets")) > 0:
                    rates[cur] = other / _num(r.get("total_assets"))
            except (OpenDError, AttributeError):
                pass
    finally:
        ctx.close()
    positions = []
    for _, p in (pos if len(pos) else pd.DataFrame()).iterrows():
        if _num(p.get("qty")) == 0:
            continue
        market, _, symbol = str(p["code"]).partition(".")
        positions.append(Position(
            symbol=symbol, name=str(p.get("stock_name", "")), qty=_num(p["qty"]),
            sellable=_num(p.get("can_sell_qty")), avg_cost=_num(p.get("average_cost", p.get("cost_price"))),
            price=_num(p.get("nominal_price")), value=_num(p.get("market_val")), pl=_num(p.get("pl_val")),
            pl_pct=_num(p.get("pl_ratio")), today_pl=_num(p.get("today_pl_val")), market=market,
            currency=str(p.get("currency") or MARKET_CURRENCY.get(market, ""))))
    unconverted = to_account_currency(positions, currency, rates)
    return Account(env=env, acc_id=acc_id, currency=currency, total_assets=_num(r.get("total_assets")),
                   cash=_num(r.get("cash")), market_value=_num(r.get("market_val")),
                   buying_power=_num(r.get("power")), cash_buying_power=_num(r.get("net_cash_power")),
                   withdrawable=_num(r.get("avl_withdrawal_cash")), unrealized_pl=_num(r.get("unrealized_pl")),
                   realized_pl=_num(r.get("realized_pl")), positions=positions,
                   as_of=pd.Timestamp.now(tz="UTC").isoformat(), rates=rates, unconverted=unconverted)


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
