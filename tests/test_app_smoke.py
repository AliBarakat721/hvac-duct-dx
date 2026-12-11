"""GUI smoke tests; skipped locally when optional PySide6 is unavailable."""
import os
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
HAP_FIXTURE = ROOT / "tests" / "hap" / "fixtures" / "G01.RTF"
sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def no_modal_dialogs(monkeypatch):
    for name in ("warning", "information", "critical"):
        monkeypatch.setattr(
            QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.Ok))
    monkeypatch.setattr(
        QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))


def _load_g01(window):
    window._start_extraction(str(HAP_FIXTURE), True)
    for _ in range(300):
        QApplication.processEvents()
        time.sleep(0.1)
        if getattr(window, "systems", None):
            window.esp.setText("0.15")
            window.esp_source.setText("HAP fixture / schedule")
            window.indoor_db_temp.setText("27")
            window.indoor_wb_temp.setText("19")
            window.heating_outdoor_condition.setText("2/1°C")
            window.outdoor_temp.setCurrentText("43")
            return
    pytest.fail("G01 extraction did not finish within 30 seconds")


def _wait_for_search(window, timeout_ms=15_000):
    """Wait for the asynchronous search without holding Python's GIL."""
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.025)
        if window.table.rowCount() > 0:
            return
        worker = getattr(window, "_search_worker", None)
        if worker is not None and worker.isFinished():
            QApplication.processEvents()
            if window.table.rowCount() > 0:
                return
            break
    pytest.fail(
        "Equipment search did not populate results: "
        f"status={window.status.text()!r}"
    )


@pytest.mark.skipif(not HAP_FIXTURE.exists(), reason="G01.RTF fixture missing")
def test_g01_loads_and_search_does_not_raise(qapp):
    import main
    window = main.App()
    _load_g01(window)
    assert window.systems
    window.search()
    _wait_for_search(window)


def test_invalid_hap_data_blocks_equipment_search_until_overridden(qapp):
    import main

    window = main.App()
    window._apply_result({
        "total_btu": 10_000.0,
        "sensible_btu": 12_000.0,
        "cfm": 400,
        "heating_btu": 0.0,
        "esp": None,
        "warnings": [],
        "critical_errors": ["Sensible load exceeds total."],
        "validation_status": "INVALID",
        "validation_override_reason": None,
    })
    window.search()
    assert window.table.rowCount() == 0
    assert window._last_search_blocked is True
    assert "HAP import is INVALID" in window.status.text()

    window._hap_validation_override_reason = "User confirmed review override"
    window.esp.setText("0.15")
    window.esp_source.setText("Reviewed equipment schedule")
    window.search()
    assert window._last_search_blocked is False


def test_hap_system_switch_replaces_zero_and_missing_fields(qapp, monkeypatch):
    import main

    window = main.App()
    monkeypatch.setattr(window, "search", lambda: None)
    window.systems = [
        {
            "name": "System A",
            "total_btu": 10_000.0,
            "sensible_btu": 8_000.0,
            "cfm": 500.0,
            "heating_btu": 4_000.0,
            "esp": 0.5,
            "status": "Pending",
            "model": "",
            "warnings": [],
            "critical_errors": [],
        },
        {
            "name": "System B",
            "total_btu": 0.0,
            "sensible_btu": None,
            "cfm": 0.0,
            "heating_btu": None,
            "esp": None,
            "status": "Pending",
            "model": "",
            "warnings": [],
            "critical_errors": [],
        },
    ]

    window._load_system_into_fields(0)
    assert (window.btu.text(), window.sens.text(), window.cfm.text(),
            window.heat.text()) == ("10000", "8000", "500", "4000")

    window._load_system_into_fields(1)
    assert (window.btu.text(), window.sens.text(), window.cfm.text(),
            window.heat.text()) == ("0", "", "0", "")

    window._load_system_into_fields(0)
    assert (window.btu.text(), window.sens.text(), window.cfm.text(),
            window.heat.text()) == ("10000", "8000", "500", "4000")


def test_apply_result_replaces_zero_and_missing_fields(qapp):
    """F3 / S3-03: re-import must not leave previous HAP values visible.

    Positive → zero must show "0". Positive → missing (None) must clear the
    field. A subsequent positive import must restore values.
    """
    import main

    window = main.App()

    window._apply_result({
        "total_btu": 20_000.0,
        "sensible_btu": 16_000.0,
        "cfm": 1_000.0,
        "heating_btu": 5_000.0,
        "esp": 0.25,
        "warnings": [],
        "critical_errors": [],
    })
    assert (window.btu.text(), window.sens.text(), window.cfm.text(),
            window.heat.text()) == ("20000", "16000", "1000", "5000")

    # Zero and missing must overwrite previous positive values.
    window._apply_result({
        "total_btu": 0.0,
        "sensible_btu": None,
        "cfm": 0.0,
        "heating_btu": None,
        "esp": None,
        "warnings": [],
        "critical_errors": [],
    })
    assert (window.btu.text(), window.sens.text(), window.cfm.text(),
            window.heat.text()) == ("0", "", "0", "")

    # Positive again restores fields.
    window._apply_result({
        "total_btu": 12_000.0,
        "sensible_btu": 9_000.0,
        "cfm": 600.0,
        "heating_btu": 3_000.0,
        "esp": 0.15,
        "warnings": [],
        "critical_errors": [],
    })
    assert (window.btu.text(), window.sens.text(), window.cfm.text(),
            window.heat.text()) == ("12000", "9000", "600", "3000")

    # Key omitted entirely is treated as missing (clear), not as zero.
    window._apply_result({
        "total_btu": 8_000.0,
        "warnings": [],
        "critical_errors": [],
    })
    assert window.btu.text() == "8000"
    assert window.sens.text() == ""
    assert window.cfm.text() == ""
    assert window.heat.text() == ""


def test_hap_validation_metadata_survives_project_round_trip(qapp, tmp_path):
    import main

    invalid_path = tmp_path / "invalid-hap.ductdx"
    saver = main.App()
    saver._apply_result({
        "total_btu": 10_000.0,
        "sensible_btu": 12_000.0,
        "cfm": 400.0,
        "heating_btu": 0.0,
        "esp": None,
        "warnings": ["Sensible load requires review."],
        "critical_errors": ["Sensible load exceeds total."],
        "validation_status": "INVALID",
        "validation_override_reason": None,
    })
    assert saver.save_project(str(invalid_path)) is not False

    reopened = main.App()
    assert reopened.open_project(str(invalid_path)) is not False
    assert reopened._hap_validation_status == "INVALID"
    assert reopened._hap_validation_issues == (
        "Sensible load requires review.", "Sensible load exceeds total.")
    assert reopened._hap_validation_override_reason is None

    overridden_path = tmp_path / "overridden-hap.ductdx"
    saver._hap_validation_status = "MANUALLY_OVERRIDDEN"
    saver._hap_validation_override_reason = "Engineer reviewed source report."
    assert saver.save_project(str(overridden_path)) is not False

    reopened_override = main.App()
    assert reopened_override.open_project(str(overridden_path)) is not False
    assert reopened_override._hap_validation_status == "MANUALLY_OVERRIDDEN"
    assert reopened_override._hap_validation_issues == (
        "Sensible load requires review.", "Sensible load exceeds total.")
    assert reopened_override._hap_validation_override_reason == (
        "Engineer reviewed source report.")


def test_catalog_status_is_persistent_tooltipped_and_read_only(qapp, monkeypatch):
    import main
    from catalog_verification import CatalogVerificationResult, VerificationStatus

    calls = []
    results = (
        CatalogVerificationResult(
            "qdmt", "Carrier / Miraco", VerificationStatus.SOURCE_CHANGED,
            "Historical QDMT source does not match.", (), details=("Historical hash preserved.",),
        ),
        CatalogVerificationResult(
            "miraco", "Carrier / Miraco", VerificationStatus.MATCH,
            "Source matches legacy hash.", (),
        ),
        CatalogVerificationResult(
            "rooftop", "Carrier", VerificationStatus.DATABASE_PROVENANCE_MISSING,
            "No historical source hash exists.", (),
        ),
    )

    def verify(*args, **kwargs):
        calls.append((args, kwargs))
        return results

    monkeypatch.setattr(main, "verify_all_catalogs", verify)
    window = main.App()
    window.show()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.025)
        worker = window._catalog_verification_worker
        if calls and worker is not None and worker.isFinished():
            QApplication.processEvents()
            break

    assert len(calls) == 1
    assert window.catalog_status_indicator.text() == "Catalogs: 1/3 OK · 2 review"
    tooltip = window.catalog_status_indicator.toolTip()
    assert "QDMT — SOURCE_CHANGED: Historical QDMT source does not match." in tooltip
    assert "Historical hash preserved." in tooltip
    assert "MIRACO — MATCH: Source matches legacy hash." in tooltip
    assert "ROOFTOP — DATABASE_PROVENANCE_MISSING: No historical source hash exists." in tooltip
    assert window.statusBar().isAncestorOf(window.catalog_status_indicator)


def test_open_project_in_fresh_session(qapp, tmp_path):
    import main
    path = tmp_path / "project.ductdx"
    saver = main.App()
    assert saver.save_project(str(path)) is not False
    assert path.exists()
    opener = main.App()  # nothing loaded yet: _loaded_path must exist
    assert opener.open_project(str(path)) is not False


# ── Equipment page features ───────────────────────────────────────────
def _searched_window(qapp):
    import main
    window = main.App()
    window.show()
    _load_g01(window)
    for _ in range(100):
        if window.table.rowCount():
            break
        QApplication.processEvents()
        time.sleep(0.1)
    if not window.table.rowCount():
        window.search()
        _wait_for_search(window)
    assert window.table.rowCount() > 0
    return window


@pytest.mark.skipif(not HAP_FIXTURE.exists(), reason="G01.RTF fixture missing")
def test_results_sort_by_eer_and_reset(qapp):
    window = _searched_window(qapp)
    default = [window.table.item(r, 2).text()
               for r in range(window.table.rowCount())]
    window._on_result_header_clicked(7)  # EER, high to low
    eer = [window.table.item(r, 7).text() for r in range(window.table.rowCount())]
    values = [float(v) for v in eer if v != "—"]
    assert values == sorted(values, reverse=True)
    assert all(v == "—" for v in eer[len(values):])  # missing values last
    window._on_result_header_clicked(7)
    window._on_result_header_clicked(7)  # third click restores best-first
    assert [window.table.item(r, 2).text()
            for r in range(window.table.rowCount())] == default


@pytest.mark.skipif(not HAP_FIXTURE.exists(), reason="G01.RTF fixture missing")
def test_stale_banner_follows_inputs(qapp):
    window = _searched_window(qapp)
    assert window.stale_banner.isHidden()
    original = window.btu.text()
    window.btu.setText("99999")
    assert not window.stale_banner.isHidden()
    window.btu.setText(original)
    assert window.stale_banner.isHidden()
    window.cfm.setText("1234")
    assert not window.stale_banner.isHidden()
    window.search()
    deadline = time.monotonic() + 15
    while not window.stale_banner.isHidden() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.025)
    assert window.stale_banner.isHidden()
    window.indoor_db_temp.setText("28")
    assert not window.stale_banner.isHidden()
    window.search()
    _wait_for_search(window)
    assert window.stale_banner.isHidden()


@pytest.mark.skipif(not HAP_FIXTURE.exists(), reason="G01.RTF fixture missing")
def test_results_context_menu_and_copy(qapp):
    import ui_shell
    window = _searched_window(qapp)
    table = window.table
    pos = table.visualRect(table.model().index(2, 2)).center()
    menu = ui_shell._build_table_menu(window, table, pos)
    labels = [a.text() for a in menu.actions() if not a.isSeparator()]
    assert any("Add to cart" in t for t in labels)
    assert window.selected_row == 2  # right-click selected the row
    next(a for a in menu.actions() if a.text() == "Copy row").trigger()
    copied = QApplication.clipboard().text()
    assert table.item(2, 2).text() in copied
    assert len(copied.split("\t")) == table.columnCount()


def test_drop_filters_and_window_accepts_drops(qapp):
    from PySide6.QtCore import QMimeData, QPoint, Qt, QUrl
    from PySide6.QtGui import QDragEnterEvent
    import main
    window = main.App()
    assert window.acceptDrops()
    assert not window.debug.acceptDrops()  # text box must not swallow drops

    def accepted(path):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        event = QDragEnterEvent(
            QPoint(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        window.dragEnterEvent(event)
        return event.isAccepted()

    assert accepted(HAP_FIXTURE)
    assert accepted(ROOT / "project.ductdx")
    assert not accepted(ROOT / "requirements.txt")
