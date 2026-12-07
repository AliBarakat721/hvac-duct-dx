"""TEMPORARY CI diagnostic for the equipment-search failure. Not a real test.

Prints environment details, the resolved database, and the worker lifecycle so
the CI log explains why the results table stays empty on GitHub runners.
"""
import os
import sqlite3
import sys
import threading
import traceback
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import qVersion  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


_LINES = []


def _p(*args):
    line = "DIAG: " + " ".join(str(a) for a in args)
    _LINES.append(line)
    print(line, flush=True)


@pytest.fixture(scope="module")
def _app():
    return QApplication.instance() or QApplication([])


def test_diag_equipment_search(_app):
    threading.excepthook = lambda a: _p(
        "THREAD EXCEPTION:", a.exc_type.__name__, a.exc_value)

    import app_meta
    import main

    _p("python", sys.version.split()[0], "Qt", qVersion())
    _p("cwd", os.getcwd())
    _p("main.__file__", main.__file__)
    _p("app_meta.__file__", app_meta.__file__)
    db = app_meta.database_path()
    _p("database_path", db, "exists", Path(db).is_file(),
       "size", Path(db).stat().st_size if Path(db).is_file() else None)
    try:
        conn = sqlite3.connect(str(db))
        _p("equipment_model rows",
           conn.execute("select count(*) from equipment_model").fetchone()[0])
        _p("miraco rows",
           conn.execute("select count(*) from miraco_equipment_model").fetchone()[0])
        conn.close()
    except Exception:
        _p("DB ERROR", traceback.format_exc())

    window = main.App()
    _p("App created; CATALOGS", window.CATALOGS)
    fixture = ROOT / "tests" / "hap" / "fixtures" / "G01.RTF"
    _p("fixture exists", fixture.is_file())
    window._start_extraction(str(fixture), True)
    for _ in range(300):
        QTest.qWait(100)
        if getattr(window, "systems", None):
            break
    _p("systems", len(getattr(window, "systems", []) or []),
       "btu", window.btu.text(), "cfm", window.cfm.text())

    window.search()
    _p("search started; generation", window._search_generation,
       "worker", window._search_worker)
    for i in range(24):
        QTest.qWait(500)
        worker = window._search_worker
        state = None if worker is None else (
            "running" if worker.isRunning() else "finished")
        _p(f"t={0.5 * (i + 1):4.1f}s rows={window.table.rowCount()} "
           f"worker={state} gen={window._search_generation} "
           f"status={window.status.text()[:80]!r}")
        if window.table.rowCount():
            break
    _p("final rows", window.table.rowCount())
    _p("summary", window.summary.text()[:200])
    _p("last_render None", getattr(window, "_last_render", None) is None)

    try:
        b = float(window.btu.text().replace(",", "") or 0)
        c = float(window.cfm.text().replace(",", "") or 0)
        active = [(lbl, p) for lbl, p in window.CATALOGS if p is not None]
        request = {
            "required_capacity": b * 1.15,
            "required_sensible_capacity": 0,
            "required_airflow": c * 1.1,
            "required_esp": 0.24,
            "heating_load": 0,
            "fan_speed": window.fan_speed.currentText(),
            "phase_filter": window.phase.currentText(),
            "outdoor_db_c": 43,
            "max_sound_dba": float(window.max_sound.text() or 0),
            "capacity_margin_percent": 15,
            "ceiling_void_mm": 0,
            "ceiling_clearance_mm": 0,
            "drain_run_mm": 0,
            "enforce_ceiling": False,
        }
        rows, warnings = main._search_catalogs_in_worker(main.DB, active, request)
        _p("direct call rows", len(rows), "warnings", warnings)
    except Exception:
        _p("DIRECT CALL ERROR", traceback.format_exc())

    window._shutdown_requested = True
    window.close()
    pytest.fail("\n".join(_LINES))
