"""The always-on-top window: account, positions, risk and the day's outlook.

A small frameless window that stays above other apps. Drag it anywhere by its title; the position
is remembered. It reads the account from OpenD every ``refresh_seconds`` (in a background thread, so
the window never freezes) and shows the latest daily report (risk and outlook) as soon as a job writes
it. Right-click for: refresh, compact view, opacity, the reports folder, quit.

Read-only: nothing in the window can place, change or cancel an order.
"""
from __future__ import annotations

import html
import json
import math
import os
import sys

import pandas as pd
from PySide6.QtCore import QFileSystemWatcher, QObject, QPoint, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from portmon import account as acct
from portmon import paths

BG, PANEL, LINE = "#16181d", "#1e2128", "#2b2f38"
TEXT, MUTED, FAINT = "#e7e9ee", "#9aa1ad", "#6b7280"
UP, DOWN, WARN = "#3fb27f", "#e5534b", "#e0a03a"
MAX_ROWS = 10           # positions shown before the table scrolls
WIDTH = 440

STYLE = f"""
QWidget#root {{ background: {BG}; border: 1px solid {LINE}; border-radius: 10px; }}
QLabel {{ color: {TEXT}; }}
QLabel[role="muted"] {{ color: {MUTED}; }}
QLabel[role="faint"] {{ color: {FAINT}; font-size: 10px; }}
QLabel[role="section"] {{ color: {MUTED}; font-size: 10px; font-weight: 600; letter-spacing: 1px; }}
QLabel[role="value"] {{ font-size: 13px; font-weight: 600; }}
QLabel[role="big"] {{ font-size: 20px; font-weight: 700; }}
QFrame[role="panel"] {{ background: {PANEL}; border-radius: 8px; }}
QPushButton {{ color: {MUTED}; background: transparent; border: none; font-size: 14px; padding: 0 4px; }}
QPushButton:hover {{ color: {TEXT}; }}
QTableWidget {{ background: transparent; color: {TEXT}; border: none; gridline-color: transparent;
               font-size: 11px; }}
QHeaderView {{ background: transparent; }}
QTableCornerButton::section {{ background: transparent; border: none; }}
QHeaderView::section {{ background: transparent; color: {MUTED}; border: none; font-size: 10px;
                        padding: 2px 4px; }}
QMenu {{ background: {PANEL}; color: {TEXT}; border: 1px solid {LINE}; }}
QMenu::item:selected {{ background: {LINE}; }}
"""


def money(x, cur: str = "USD", sign: bool = False) -> str:
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return "–"
    sym = "¥" if cur == "JPY" else "$"
    digits = 0 if cur == "JPY" or abs(x) >= 100_000 else 2
    s = f"{abs(x):,.{digits}f}"
    pre = ("+" if x > 0 else "−" if x < 0 else "") if sign else ("−" if x < 0 else "")
    return f"{pre}{sym}{s}"


def pct(x, sign: bool = False, digits: int = 1) -> str:
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return "–"
    return f"{x:+.{digits}%}" if sign else f"{x:.{digits}%}"


def tone_color(x) -> str:
    if x is None or (isinstance(x, float) and not math.isfinite(x)) or x == 0:
        return TEXT
    return UP if x > 0 else DOWN


def label(text: str = "", role: str | None = None) -> QLabel:
    w = QLabel(text)
    if role:
        w.setProperty("role", role)
    w.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
    return w


class _Signals(QObject):
    done = Signal(object, str)


class _Read(QRunnable):
    """Reads the account in a pool thread and hands the result back to the window."""

    def __init__(self, fn):
        super().__init__()
        self.fn, self.signals = fn, _Signals()

    def run(self):
        try:
            self.signals.done.emit(self.fn(), "")
        except Exception as exc:  # OpenD down, network, refused
            self.signals.done.emit(None, str(exc))


class Monitor(QWidget):
    def __init__(self, settings: dict, reader, report_path, title: str):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.settings, self.reader, self.report_path, self.title = settings, reader, report_path, title
        self.account: acct.Account | None = None
        self.report: dict | None = None
        self.error = ""
        self.compact = False
        self._drag: QPoint | None = None
        self._busy = False
        self._build()
        self._restore()
        self.timer = QTimer(self, interval=max(10, int(settings["refresh_seconds"])) * 1000,
                        timeout=self.refresh)
        self.timer.start()
        self.watch = QFileSystemWatcher(self)
        self.watch.addPath(str(report_path.parent))
        self.watch.directoryChanged.connect(lambda _: self.load_report())
        self.load_report()
        self.refresh()

    # ------------------------------------------------------------------ layout

    def _build(self):
        self.setStyleSheet(STYLE)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.root = QWidget(objectName="root")
        outer.addWidget(self.root)
        v = QVBoxLayout(self.root)
        v.setContentsMargins(12, 8, 12, 10)
        v.setSpacing(8)

        bar = QHBoxLayout()
        self.dot = label("●")
        self.head = label(self.title, "muted")
        self.clock = label("", "faint")
        bar.addWidget(self.dot)
        bar.addWidget(self.head)
        bar.addStretch(1)
        bar.addWidget(self.clock)
        for text, tip, fn in (("⟳", "Refresh now", self.refresh), ("▾", "Compact view", self.toggle_compact),
                              ("×", "Close", self.close)):
            b = QPushButton(text, toolTip=tip, cursor=Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(fn)
            bar.addWidget(b)
            if text == "▾":
                self.compact_button = b
        v.addLayout(bar)

        self.summary = label("", "muted")           # the compact view's single line
        self.summary.hide()
        v.addWidget(self.summary)

        self.body = QWidget()
        b = QVBoxLayout(self.body)
        b.setContentsMargins(0, 0, 0, 0)
        b.setSpacing(8)
        v.addWidget(self.body)

        top = QHBoxLayout()
        left = QVBoxLayout()
        left.setSpacing(0)
        left.addWidget(label("TOTAL ASSETS", "section"))
        self.total = label("–", "big")
        left.addWidget(self.total)
        self.today = label("", "muted")
        left.addWidget(self.today)
        top.addLayout(left)
        top.addStretch(1)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(2)
        self.cells = {}
        for i, (key, name) in enumerate((("buying_power", "Buying power"), ("market_value", "Invested"),
                                         ("unrealized_pl", "Unrealized"), ("open_risk", "Open risk"))):
            grid.addWidget(label(name, "faint"), (i // 2) * 2, i % 2)
            self.cells[key] = label("–", "value")
            grid.addWidget(self.cells[key], (i // 2) * 2 + 1, i % 2)
        top.addLayout(grid)
        b.addLayout(top)

        b.addWidget(label("POSITIONS", "section"))
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Symbol", "Qty", "Price", "Value", "Weight", "Risk", "P&L"])
        self.table.horizontalHeaderItem(5).setToolTip("% of total assets lost if the stock falls to its stop")
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.verticalHeader().setDefaultSectionSize(20)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        b.addWidget(self.table)

        self.risk_head = label("RISK", "section")
        b.addWidget(self.risk_head)
        self.risk_box = QFrame()
        self.risk_box.setProperty("role", "panel")
        self.risk_grid = QGridLayout(self.risk_box)
        self.risk_grid.setContentsMargins(10, 8, 10, 8)
        self.risk_grid.setHorizontalSpacing(14)
        self.risk_grid.setVerticalSpacing(3)
        b.addWidget(self.risk_box)
        self.warn = label("")
        self.warn.setWordWrap(True)
        self.warn.setStyleSheet(f"color: {WARN}; font-size: 11px;")
        b.addWidget(self.warn)

        self.out_head = label("OUTLOOK", "section")
        b.addWidget(self.out_head)
        self.out_box = QFrame()
        self.out_box.setProperty("role", "panel")
        self.out_layout = QVBoxLayout(self.out_box)
        self.out_layout.setContentsMargins(10, 8, 10, 8)
        self.out_layout.setSpacing(3)
        self.out_title = label("", "value")
        self.out_body = label("")
        self.out_body.setTextFormat(Qt.TextFormat.RichText)
        self.out_body.setStyleSheet("font-size: 11px;")
        self.out_note = label("A count of today's conditions, not a forecast: no indicator here has shown it can "
                              "tell a bull day in advance.", "faint")
        self.out_errors = label("", "faint")
        for w in (self.out_title, self.out_body, self.out_note, self.out_errors):
            w.setWordWrap(True)
            self.out_layout.addWidget(w)
        b.addWidget(self.out_box)

        self.foot = label("", "faint")
        self.foot.setWordWrap(True)
        v.addWidget(self.foot)
        self.setFixedWidth(WIDTH)

    # ------------------------------------------------------------------ data

    def refresh(self):
        if self._busy:
            return
        self._busy = True
        job = _Read(self.reader)
        job.signals.done.connect(self._got_account)
        QThreadPool.globalInstance().start(job)

    def _got_account(self, a, error: str):
        self._busy = False
        self.error = error
        if a is not None:
            self.account = a
        self.render()

    def load_report(self):
        try:
            self.report = json.loads(self.report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.render()

    # ------------------------------------------------------------------ drawing

    def render(self):
        a, rep = self.account, self.report
        live = a is not None and not self.error
        self.dot.setStyleSheet(f"color: {UP if live else WARN if a is not None else DOWN}; font-size: 10px;")
        now = pd.Timestamp.now(tz="Asia/Tokyo")
        self.clock.setText(now.strftime("%H:%M") + (" · " + self.error[:40] if self.error else ""))
        self.clock.setToolTip(self.error)
        cur = a.currency if a else "USD"
        if a is not None:
            self.total.setText(money(a.total_assets, cur))
            day = sum(p.today_pl for p in a.positions if p.today_pl == p.today_pl)
            base = a.total_assets - day
            self.today.setText(f"Today {money(day, cur, sign=True)} ({pct(day / base if base else 0, True, 2)})")
            self.today.setStyleSheet(f"color: {tone_color(day)};")
            unreal = a.unrealized_pl
            if unreal != unreal:                      # OpenD left it empty: add up the positions
                unreal = sum(p.pl for p in a.positions if p.pl == p.pl)
            values = {"buying_power": a.buying_power, "market_value": a.market_value, "unrealized_pl": unreal}
            for key, x in values.items():
                self.cells[key].setText(money(x, cur, sign=key == "unrealized_pl"))
            self.cells["unrealized_pl"].setStyleSheet(f"color: {tone_color(unreal)};")
            self.cells["buying_power"].setToolTip(f"Cash {money(a.cash, cur)}; buying power can be higher on "
                                                  "a margin account")
            self._open_risk(rep, cur)
            self._positions(a)
        self._risk(rep, a)
        self._outlook(rep)
        tone = ((rep or {}).get("outlook") or {}).get("tone", {}).get("label", "")
        if a is not None:
            day = sum(p.today_pl for p in a.positions if p.today_pl == p.today_pl)
            self.summary.setText(f"{money(a.total_assets, cur)}   today {money(day, cur, sign=True)}"
                                 f"   power {money(a.buying_power, cur)}" + (f"   · {tone}" if tone else ""))
        when = {"pre": "before the open", "post": "after the close"}.get((rep or {}).get("when"), "")
        stamp = ""
        if rep:
            t = pd.Timestamp(rep["as_of"]).tz_convert("Asia/Tokyo")
            stamp = f"Report {when}, {t:%a %d %b %H:%M} Tokyo. "
        self.foot.setText(stamp + "Risk is recalculated by the daily jobs; positions refresh every "
                          f"{self.settings['refresh_seconds']} s. Read-only.")
        self._fit()

    def _open_risk(self, rep: dict | None, cur: str):
        sr = ((rep or {}).get("risk") or {}).get("stop_risk")
        cell = self.cells["open_risk"]
        if not sr or sr.get("open_risk_pct") is None:
            cell.setText("–")
            return
        x = sr["open_risk_pct"]
        over = x > self.settings["limits"].get("open_risk", math.inf)
        cell.setText(("⚠ " if over else "") + pct(x))
        cell.setStyleSheet(f"color: {WARN};" if over else "")
        cell.setToolTip(f"{money(sr['open_risk'], cur)} lost if every position falls to its stop "
                        "(your stops from the settings, else 2 x ATR below the close)")

    def _positions(self, a: acct.Account):
        rows = sorted(a.positions, key=lambda p: -(p.value if p.value == p.value else 0))
        self.table.setRowCount(len(rows))
        for i, p in enumerate(rows):
            w = p.value / a.total_assets if a.total_assets else math.nan
            pl = p.pl_pct / 100 if p.pl_pct == p.pl_pct else math.nan
            name = p.symbol if p.market == "US" else f"{p.symbol} {p.market}"
            px = f"¥{p.price:,.0f}" if p.currency == "JPY" else f"{p.price:,.2f}"
            sr = (((self.report or {}).get("risk") or {}).get("stop_risk") or {}).get("positions", {}).get(p.key)
            rk = sr.get("risk_pct") if sr else None
            cells = [name, f"{p.qty:g}", px, money(p.value, a.currency), pct(w), pct(rk), pct(pl, True)]
            for j, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setTextAlignment(Qt.AlignmentFlag.AlignVCenter
                                    | (Qt.AlignmentFlag.AlignLeft if j == 0 else Qt.AlignmentFlag.AlignRight))
                if j == 0:
                    f = QFont()
                    f.setBold(True)
                    it.setFont(f)
                    it.setToolTip(p.name)
                if j == 5 and sr:
                    if sr.get("stop") is not None:
                        stop = f"¥{sr['stop']:,.0f}" if p.currency == "JPY" else f"{sr['stop']:,.2f}"
                        it.setToolTip(f"Stop {stop} ({sr['source']}), {pct(sr.get('distance_pct'))} below; "
                                      f"loses {money(sr['risk'], a.currency)}")
                    else:
                        it.setToolTip("No price history: no stop")
                    if rk is not None and rk > self.settings["limits"].get("position_risk", math.inf):
                        it.setForeground(QColor(WARN))
                if j == 6:
                    it.setForeground(QColor(tone_color(pl)))
                self.table.setItem(i, j, it)
        for j, wd in enumerate((62, 36, 62, 80, 54, 48, 62)):
            self.table.setColumnWidth(j, wd)
        shown = min(max(len(rows), 1), MAX_ROWS)                       # more rows scroll
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if len(rows) > MAX_ROWS
                                              else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.resizeRowsToContents()
        rows_h = sum(self.table.rowHeight(i) for i in range(shown))
        h = self.table.horizontalHeader().sizeHint().height() + rows_h + 2 * self.table.frameWidth() + 2
        self.table.setFixedHeight(h)
        if not rows:
            self.table.setRowCount(1)
            self.table.setItem(0, 0, QTableWidgetItem("no positions"))

    def _clear(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _risk(self, rep: dict | None, a):
        self._clear(self.risk_grid)
        r = (rep or {}).get("risk")
        if not r:
            self.risk_grid.addWidget(label("No report yet: run  python -m portmon daily --when pre --force",
                                           "muted"), 0, 0)
            self.warn.setText("")
            return
        lim = self.settings["limits"]
        cur = a.currency if a else "USD"
        sec, sshare = r.get("largest_sector") or [None, 0]
        items = [
            ("Beta to SPY", f"{r['beta']:.2f}" if r.get("beta") is not None else "–", "beta", r.get("beta")),
            ("VaR 95% · 1 day", money(r.get("var95_hist"), cur), "var95_share", r.get("var95_share")),
            ("Volatility / year", pct(r.get("vol_annual")), None, None),
            ("SPY −5% →", money(r.get("stress_spy_minus_5"), cur, sign=True), None, None),
            ("Avg correlation", f"{r['avg_correlation']:.2f}" if r.get("avg_correlation") is not None else "–",
             None, None),
            ("Open risk · stops", pct((r.get("stop_risk") or {}).get("open_risk_pct")), "open_risk",
             (r.get("stop_risk") or {}).get("open_risk_pct")),
            ("Bad-day average", money(r.get("es95"), cur), None, None),
            (f"Sector · {sec or '–'}", pct(sshare), "sector_share", sshare),
        ]
        for i, (name, value, key, raw) in enumerate(items):
            row, col = divmod(i, 2)
            self.risk_grid.addWidget(label(name, "faint"), row, col * 2)
            v = label(value, "value")
            if key and raw is not None and raw > lim.get(key, math.inf):
                v.setStyleSheet(f"color: {WARN};")
                v.setText("⚠ " + value)
            v.setAlignment(Qt.AlignmentFlag.AlignRight)
            self.risk_grid.addWidget(v, row, col * 2 + 1)
        self.warn.setText("\n".join("⚠ " + w for w in r.get("warnings", [])))
        self.warn.setVisible(bool(r.get("warnings")))
        self.risk_head.setText(f"RISK  ·  {r.get('history_days', 0)} days of history")

    def _outlook(self, rep: dict | None):
        o = (rep or {}).get("outlook")
        if not o:
            self.out_title.setText("No outlook yet.")
            self.out_body.setText("")
            self.out_errors.setText("")
            return
        t = o["tone"]
        self.out_title.setText(f"Conditions: {t['label']}  ({t['supportive']} supportive, {t['cautious']} "
                               f"cautious)  · {o.get('ny_time', '')}")
        rows = []
        for k, s in enumerate(o["symbols"]):
            for i, (tone, text) in enumerate(s["readings"]):
                mark, color = ("▲", UP) if tone > 0 else ("▼", DOWN) if tone < 0 else ("•", FAINT)
                if k and i == 0:
                    rows.append("")
                rows.append(f'<span style="color:{color};">{mark}</span>&nbsp; {html.escape(text)}')
        self.out_body.setText("<br>".join(rows))
        errors = (rep or {}).get("errors", [])[:3]
        self.out_errors.setText("\n".join("⚠ " + e.splitlines()[0][:90] for e in errors))
        self.out_errors.setVisible(bool(errors))

    # ------------------------------------------------------------------ behaviour

    def toggle_compact(self):
        self.compact = not self.compact
        self.body.setVisible(not self.compact)
        self.foot.setVisible(not self.compact)
        self.summary.setVisible(self.compact)
        self.compact_button.setText("▸" if self.compact else "▾")
        self._fit()

    def _fit(self):
        """Resize to the content. Qt sizes a word-wrapped label for one line until told its width, so each
        one gets the height it needs at its current width first."""
        self.layout().activate()
        for lab in self.findChildren(QLabel):
            if lab.wordWrap() and not lab.isHidden() and lab.width() > 0:
                lab.setMinimumHeight(lab.heightForWidth(lab.width()))
        self.layout().activate()
        h = self.layout().totalSizeHint().height()
        screen = self.screen().availableGeometry() if self.screen() else None
        if screen is not None and h > screen.height() - 20 and not self.compact:
            h = screen.height() - 20                  # never taller than the screen
        self.setFixedHeight(h)

    def contextMenuEvent(self, e):
        m = QMenu(self)
        m.addAction(QAction("Refresh now", self, triggered=self.refresh))
        m.addAction(QAction("Compact view", self, checkable=True, checked=self.compact,
                            triggered=self.toggle_compact))
        sub = m.addMenu("Opacity")
        for v in (1.0, 0.9, 0.8, 0.65):
            sub.addAction(QAction(f"{v:.0%}", self, triggered=lambda _=False, v=v: self.setWindowOpacity(v)))
        m.addAction(QAction("Open reports folder", self, triggered=self._open_reports))
        m.addSeparator()
        m.addAction(QAction("Quit", self, triggered=self.close))
        m.exec(e.globalPos())

    def _open_reports(self):
        if os.name == "nt":
            os.startfile(paths.reports())  # noqa: S606

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        self._drag = None

    def _geometry_file(self):
        return paths.home() / "window.local.json"

    def _restore(self):
        try:
            g = json.loads(self._geometry_file().read_text(encoding="utf-8"))
            self.move(g["x"], g["y"])
            self.setWindowOpacity(g.get("opacity", 1.0))
            if g.get("compact"):
                self.toggle_compact()
        except (OSError, ValueError, KeyError):
            screen = QGuiApplication.primaryScreen().availableGeometry()
            self.move(screen.right() - WIDTH - 20, screen.top() + 40)

    def closeEvent(self, e):
        try:
            self._geometry_file().write_text(json.dumps({"x": self.x(), "y": self.y(), "compact": self.compact,
                                                         "opacity": self.windowOpacity()}), encoding="utf-8")
        except OSError:
            pass
        super().closeEvent(e)
        QApplication.quit()


def run(settings: dict, demo: bool = False) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)
    if demo:
        from portmon import demo as d

        d.report("pre")
        reader, title = d.demo_account, "Portfolio · DEMO"
    else:
        env, cur = settings["env"], settings["currency"]

        def reader():
            return acct.read_account(env, cur, settings["opend_host"], settings["opend_port"])

        title = f"Portfolio · {env.upper()}"
    w = Monitor(settings, reader, paths.reports() / "latest.json", title)
    w.show()
    return app.exec()

