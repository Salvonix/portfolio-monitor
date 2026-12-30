"""Command line: the window, the daily jobs, and a text view of the latest report.

    python -m portmon overlay            the always-on-top window (paper account by default)
    python -m portmon overlay --real     ... on the real account (read-only)
    python -m portmon overlay --demo     ... with made-up data, no OpenD needed
    python -m portmon daily --when pre   the before-the-open job (skips outside 08:45-09:30 ET)
    python -m portmon daily --when post  the after-the-close job
    python -m portmon show               the latest report as text
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime


def _settings(args):
    from portmon import paths

    st = paths.settings()
    if getattr(args, "real", False):
        st["env"] = "real"
    if getattr(args, "currency", None):
        st["currency"] = args.currency
    return st


def show(report: dict | None) -> str:
    if not report:
        return "No report yet: run  python -m portmon daily --when pre --force"
    a, r, o = report["account"], report["risk"], report.get("outlook") or {}
    cur = "$" if a["currency"] == "USD" else "¥"
    lines = [f"{report['when']} report, {report['as_of']} ({a['env']} account)",
             f"  total assets {cur}{a['total_assets']:,.2f}   buying power {cur}{a['buying_power']:,.2f}"
             f"   cash {cur}{a['cash']:,.2f}"]
    for p in a["positions"]:
        lines.append(f"  {p['symbol']:<6} {p['qty']:>8g} @ {p['price']:>9,.2f}  {cur}{p['value']:>11,.2f}"
                     f"  {(p['pl_pct'] or 0):+6.2f}%")
    if r.get("beta") is not None:
        lines.append(f"  beta {r['beta']:.2f}   VaR95 {cur}{r['var95_hist']:,.0f}   vol {r['vol_annual']:.1%}/yr"
                     f"   avg corr {r['avg_correlation']:.2f}   SPY -5% -> {cur}{r['stress_spy_minus_5']:,.0f}")
    lines += [f"  ! {w}" for w in r.get("warnings", [])]
    if o:
        t = o["tone"]
        lines.append(f"  conditions: {t['label']} ({t['supportive']} supportive, {t['cautious']} cautious;"
                     " not a forecast)")
        for s in o["symbols"]:
            for tone, text in s["readings"]:
                lines.append(f"    {'+' if tone > 0 else '-' if tone < 0 else ' '} {text}")
    lines += [f"  error: {e.splitlines()[0]}" for e in report.get("errors", [])]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="portmon", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ov = sub.add_parser("overlay", help="the always-on-top window")
    ov.add_argument("--real", action="store_true", help="read the real account (default: paper)")
    ov.add_argument("--demo", action="store_true", help="made-up data, no OpenD")
    ov.add_argument("--currency", choices=["USD", "JPY"])
    dl = sub.add_parser("daily", help="compute risk and the outlook, write the report")
    dl.add_argument("--when", choices=["pre", "post"], required=True)
    dl.add_argument("--real", action="store_true")
    dl.add_argument("--force", action="store_true", help="run even outside its time window")
    dl.add_argument("--currency", choices=["USD", "JPY"])
    sub.add_parser("show", help="print the latest report")
    args = ap.parse_args(argv)
    if sys.stdout is None or sys.stderr is None:     # started by pythonw (Task Scheduler): no console
        from portmon import paths
        log = open(paths.home() / "portmon.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stderr = log
        print(f"--- {datetime.now():%Y-%m-%d %H:%M:%S} portmon {' '.join(argv or sys.argv[1:])}")

    if getattr(args, "demo", False):
        from pathlib import Path

        from portmon import paths
        os.environ["PORTMON_HOME"] = str(Path(paths.home()) / "demo")   # keep made-up data apart

    if args.cmd == "overlay":
        from portmon import window
        return window.run(_settings(args), demo=args.demo)
    if args.cmd == "daily":
        from portmon import daily
        try:
            rep = daily.run(args.when, _settings(args), force=args.force)
        except Exception as exc:          # OpenD not running, refused, network
            print(f"portmon {args.when}: failed: {exc}")
            return 1
        if rep is not None:
            print(show(rep))
        return 0
    from portmon import daily
    print(show(daily.latest()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
