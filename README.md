# portfolio-monitor

A small always-on-top window with your moomoo account: positions, total assets, buying power, the
portfolio's risk, and the day's market conditions before the US open and after the close.

![window](docs/window.png)

It builds on two other projects of mine:

* [optlib-quant](https://github.com/Salvonix/optlib-quant): implied volatility, Greeks and realized
  volatility, for the expected move and dealer gamma;
* [intraday-quant](https://github.com/Salvonix/intraday-quant): the NYSE calendar, option-chain
  collection and the options signals.

**Read-only.** The monitor queries the account through moomoo OpenD; nothing in it can place, change or
cancel an order, and it never needs the trade password. **Your account data stays on your computer**: the
reports, the price cache and the settings live in a local folder outside the repository
(`%LOCALAPPDATA%\portfolio-monitor` on Windows).

## What it shows

| Section | What | How |
|---|---|---|
| Account | total assets, cash, buying power, invested, unrealized and today's P&L | OpenD `accinfo_query`, refreshed every 60 s |
| Positions | quantity, price, value, weight, P&L % | OpenD `position_list_query` (US) |
| Risk | beta to SPY, VaR 95% (1 day), bad-day average (expected shortfall), volatility, a 5% SPY drop, average correlation, largest position and sector | a year of daily prices, today's weights; recalculated by the daily jobs |
| Outlook | the move overnight and in the pre-market (or on the day, after the close), trend, the move options expect, implied vs realized vol, dealer gamma | OpenD snapshot, daily prices, Yahoo option chains through optlib |

Numbers above your limits (largest position 25%, sector 40%, beta 1.3, VaR 2% of assets, 80% of buying
power used: change them in the settings) turn orange, with a line saying why.

### The outlook is not a forecast

Nothing here can say in advance whether the day will be up or down; intraday-quant's night study found
that even the overnight move doesn't predict the regular session. The outlook lists the **conditions** a
trader checks, each marked ▲ (supportive), ▼ (cautious) or • (neutral), and counts them: "supportive",
"mixed" or "cautious" describes today's conditions, not where the market will close.

## Install

```powershell
git clone https://github.com/Salvonix/portfolio-monitor.git
cd portfolio-monitor
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

intraday-quant and optlib install from GitHub (optlib builds from C++: Visual Studio's compiler and CMake).

## Use

```powershell
.venv\Scripts\python.exe -m portmon overlay --demo        # made-up data, no OpenD needed
.venv\Scripts\python.exe -m portmon overlay               # paper account (OpenD running)
.venv\Scripts\python.exe -m portmon overlay --real        # real account, read-only
.venv\Scripts\python.exe -m portmon daily --when pre --force   # compute risk and the outlook now
.venv\Scripts\python.exe -m portmon show                  # the latest report as text
```

Drag the window by any empty spot; it remembers where it was. **▾** switches to a one-line view,
**⟳** refreshes, right-click for opacity and the reports folder.

### Every day, automatically

```powershell
.\scripts\install_tasks.ps1          # or -Real for the real account; -Remove to undo
```

registers three Windows scheduled tasks, all through `pythonw.exe` (no console window):

| Task | When (Tokyo) | What |
|---|---|---|
| window | at logon | the overlay |
| pre-open | 22:00 and 23:00, Mon–Fri | risk + outlook; runs only at the one between 08:45 and 09:30 New York time (23:00 in winter, 22:00 in summer) |
| post-close | 07:00, Tue–Sat | risk on the closing prices, the day's moves |

Both jobs skip NYSE holidays. The window picks up each new report as soon as it is written. OpenD has to
be running for the jobs; if it isn't, the job logs it to `portmon.log` in the local folder.

### Settings

Optional: `%LOCALAPPDATA%\portfolio-monitor\settings.local.json`, any of

```json
{"env": "real", "currency": "JPY", "refresh_seconds": 30, "market_symbols": ["SPY", "QQQ", "IWM"],
 "limits": {"position_share": 0.30}, "sectors": {"ARM": "Technology"}}
```

## How the risk numbers are computed

All of them apply **today's weights** (position value over total assets, cash included) to the last
year's daily returns: "if you had held exactly this for a year".

* **Beta** per stock is cov(stock, SPY) / var(SPY); the portfolio's is the weighted sum.
* **VaR 95%** is the 5th percentile of those past daily portfolio returns, in dollars: the loss on a
  1-in-20 bad day. The normal approximation (1.645 × daily volatility) is in the report too; when the two
  differ a lot, the returns have fat tails. **Expected shortfall** is the average loss beyond the VaR.
* **Volatility** is √(wᵀΣw) from the covariance of the stocks' returns, × √252 per year.
* **Average correlation** is the mean of the pairwise correlations of the holdings: near 1, they all move
  together and diversification does little.
* **SPY −5%** is −5% × beta × total assets.

A position with no price history (a recent IPO) is left out of beta and VaR, and the window says so.

## Layout

```
python/portmon/
  account.py    OpenD account and positions (read-only), and a demo account
  prices.py     daily bars from OpenD (cached for the day), market snapshots
  risk.py       exposure, beta, volatility, VaR, correlation, stress, warnings
  outlook.py    the day's conditions, through intraday-quant's options signals and optlib
  daily.py      the pre-open and post-close jobs, reports
  window.py     the always-on-top window (PySide6)
  demo.py       made-up data for --demo and the tests
  paths.py      the local folder and settings
scripts/install_tasks.ps1
```
