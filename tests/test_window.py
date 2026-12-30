import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")
pytest.importorskip("optlib")


def test_the_window_shows_the_demo_account_risk_and_outlook():
    from PySide6.QtWidgets import QApplication

    from portmon import demo, paths, window

    app = QApplication.instance() or QApplication([])
    demo.report("pre")
    w = window.Monitor(paths.settings(), demo.demo_account, paths.reports() / "latest.json", "test")
    w._got_account(demo.demo_account(), "")            # what the background read hands back
    assert w.total.text() == "$17,413.12"
    assert w.table.rowCount() == 4 and w.table.item(0, 0).text() == "NVDA"
    assert "Conditions:" in w.out_title.text()
    assert "Technology" in w.warn.text()
    assert w.table.columnCount() == 7 and w.table.item(0, 5).text().endswith("%")
    assert w.cells["open_risk"].text().endswith("%")
    w.toggle_compact()
    assert w.summary.isVisibleTo(w) and not w.body.isVisibleTo(w)
    w._got_account(None, "OpenD is not running")       # keeps the last account, shows the error
    assert w.total.text() == "$17,413.12" and "OpenD" in w.clock.text()
    w.close()
    app.processEvents()
