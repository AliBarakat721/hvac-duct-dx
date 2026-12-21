"""Phase 3 application integration: room result -> confirmed selection -> project.

These tests drive the real ``main.App`` window (offscreen) so the whole
workflow is exercised: the validated room engineering result is turned into an
:class:`EquipmentRequirement`, the Phase 1 selection service evaluates the real
catalog, the user confirms a candidate, and the confirmed selection survives a
project save/open round-trip and is revalidated on reopen.
"""
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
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


def _room(**overrides):
    room = {
        "name": "AHU-1",
        "total_btu": 18_000.0,
        "sensible_btu": 13_000.0,
        "cfm": 750.0,
        "heating_btu": 0.0,
        "esp": 0.15,
        "status": "Pending",
        "model": "",
        "floor_area_ft2": 500.0,
        "warnings": [],
        "critical_errors": [],
    }
    room.update(overrides)
    return room


def _window_with_room(room=None):
    import main

    window = main.App()
    window.systems = [room or _room()]
    window.esp.setText("0.15")
    window.esp_source.setText("HAP test fixture / system schedule")
    window._p3_refresh_systems()
    return window


def _select_first_compatible(window):
    window._p3_load_requirement()
    assert window._p3_requirement is not None
    assert window._p3_requirement.status.value == "valid"
    window._p3_search_candidates()
    outcome = window._p3_outcome
    assert outcome is not None
    assert outcome.acceptable, "expected at least one compatible catalog unit"
    # Ranked candidates put acceptable units first.
    window.p3_table.selectRow(0)
    window._p3_on_candidate_selected()
    assert window.p3_confirm_btn.isEnabled()
    return outcome


def test_ui_workflow_confirms_and_persists_selection(qapp, tmp_path):
    window = _window_with_room()
    try:
        outcome = _select_first_compatible(window)
        chosen = outcome.acceptable[0]
        window._p3_confirm()
        assert len(window._confirmed_selections) == 1
        selection = next(iter(window._confirmed_selections.values()))
        assert selection.model == chosen.model
        assert selection.catalog_id == chosen.catalog_id
        assert selection.provenance.get("catalog_sha256")
        assert selection.available_esp_provenance["status"] in {
            "VERIFIED_CATALOG_OPERATING_POINT",
            "INTERPOLATED_CATALOG_OPERATING_POINT",
        }
        from equipment_selection.persistence import available_esp_evidence_is_valid
        assert available_esp_evidence_is_valid(
            selection.available_esp_inwg, selection.available_esp_provenance
        )
        assert selection.required_esp_provenance["status"] == "SOURCE_RECORDED"
        assert selection.required_esp_provenance["source_reference"] == (
            "HAP test fixture / system schedule"
        )

        # The downstream contract must carry the catalog's rated airflow, not
        # the room's required airflow.
        contract = selection.downstream_contract()
        assert contract["rated_airflow_cfm"] == selection.catalog_airflow_cfm
        assert contract["selected_equipment_id"] == selection.equipment_id
        assert contract["confirmed"] is True

        path = tmp_path / "phase3.ductdx"
        window._project_dirty = False
        assert window.save_project(str(path)) is True

        # Reopen: the confirmed selection must come back, not be recomputed.
        window._project_dirty = False
        assert window.open_project(str(path)) is True
        assert len(window._confirmed_selections) == 1
        restored = next(iter(window._confirmed_selections.values()))
        assert restored.model == selection.model
        assert restored.catalog_id == selection.catalog_id
        assert restored.catalog_sha256 == selection.catalog_sha256
        assert restored.room_id == selection.room_id
        assert restored.system_id == selection.system_id
        assert window.p3_saved_table.rowCount() == 1
        assert window._p3_revalidations
        assert all(
            result.status.value == "current"
            for result in window._p3_revalidations.values())
    finally:
        window.close()


def test_reopened_selection_is_flagged_when_requirement_changes(qapp, tmp_path):
    window = _window_with_room()
    try:
        _select_first_compatible(window)
        window._p3_confirm()
        original = next(iter(window._confirmed_selections.values()))
        path = tmp_path / "phase3-stale.ductdx"
        window._project_dirty = False
        assert window.save_project(str(path)) is True

        window._project_dirty = False
        assert window.open_project(str(path)) is True

        # The room load grows far beyond the confirmed unit's capacity.
        window.systems[0]["total_btu"] = 90_000.0
        window.systems[0]["sensible_btu"] = 70_000.0
        window._p3_revalidate_all()

        result = window._p3_revalidations[original.selection_id]
        assert result.needs_attention
        assert result.status.value in {"requirement_changed", "no_longer_compatible"}
        # No silent replacement: the confirmed model is still the saved one.
        assert window._confirmed_selections[original.key].model == original.model
    finally:
        window.close()


def test_project_without_selections_opens_as_empty(qapp):
    from project_persistence import create_project_document, restore_selections

    settings = {
        "diffuser_application": "Office",
        "diffuser_type": "Square",
        "diffuser_max_nc": 30.0,
        "diffuser_max_dp_inwg": 0.1,
        "energy_hours_per_year": 2000,
        "energy_tariff": "0.15",
        "energy_currency": "$",
        "diffuser_room_width_ft": 20.0,
        "diffuser_room_length_ft": 20.0,
        "diffuser_ceiling_height_ft": 9.0,
    }
    document = create_project_document({}, settings, [], project_name="legacy")
    assert "selections" not in document
    assert restore_selections(document) == []


def test_incomplete_requirement_does_not_claim_a_match(qapp):
    window = _window_with_room(_room(total_btu=0.0, sensible_btu=0.0, cfm=0.0))
    try:
        window._p3_load_requirement()
        assert window._p3_requirement is not None
        assert window._p3_requirement.status.value == "incomplete"
        window._p3_search_candidates()
        assert window._p3_outcome is not None
        assert window._p3_outcome.acceptable == ()
    finally:
        window.close()


def test_phase3_room_picker_and_sidebar_stay_on_the_same_system(qapp, monkeypatch):
    window = _window_with_room(_room(name="G01", total_btu=24_000.0))
    try:
        window.systems = [
            _room(name="G01", total_btu=24_000.0, sensible_btu=18_000.0,
                  cfm=800.0, esp=0.15),
            _room(name="G03", total_btu=36_000.0, sensible_btu=27_000.0,
                  cfm=1_200.0, esp=0.20),
        ]
        window._current_system_idx = 0
        window._p3_refresh_systems()

        assert window.p3_system_combo.currentData() == "G01"
        assert window.p3_system_combo.currentText() == "G01"

        window._p3_load_requirement()
        assert window._p3_requirement.system_id == "G01"

        # Phase 3 navigation updates engineering context without running
        # the independent legacy catalog search.
        legacy_search_calls = []
        monkeypatch.setattr(window, "search", lambda: legacy_search_calls.append(True))

        # Selecting G03 in Phase 3 must also select/load G03 in the main UI.
        window.p3_system_combo.setCurrentIndex(
            window.p3_system_combo.findData("G03")
        )
        assert window._current_system_idx == 1
        assert window.btu.text() == "36000"
        assert window.p3_system_combo.currentData() == "G03"
        assert window._p3_requirement is None
        assert not window.p3_confirm_btn.isEnabled()
        assert legacy_search_calls == []

        # Main/legacy navigation retains its original explicit search behavior.
        window._load_system_into_fields(0)
        assert legacy_search_calls == [True]
        assert window.p3_system_combo.currentData() == "G01"
        assert window._p3_requirement is None
        assert not window.p3_confirm_btn.isEnabled()
    finally:
        window.close()



def test_phase3_does_not_auto_select_a_room_from_another_system(qapp):
    window = _window_with_room(_room(name="G01"))
    try:
        window.systems = [
            _room(name="G01", total_btu=24_000.0),
            _room(name="G03", total_btu=36_000.0),
        ]
        window.room_engineering_result = _phase2_payload()
        window._current_system_idx = 1

        window._p3_refresh_systems()

        assert window.p3_system_combo.count() == 1
        assert window.p3_system_combo.currentIndex() == -1
        assert window.p3_system_combo.currentData() is None
        assert window._p3_selected_room() is None
    finally:
        window.close()


def test_phase3_never_accepts_generated_rooftop_rows(qapp):
    window = _window_with_room(_room(
        total_btu=50_000.0,
        sensible_btu=30_000.0,
        cfm=2_000.0,
        esp=0.20,
    ))
    try:
        window.p3_application.setCurrentText("rooftop")
        window._p3_load_requirement()
        window._p3_search_candidates()

        outcome = window._p3_outcome
        assert outcome is not None
        assert outcome.acceptable == ()
        assert outcome.rejected
        assert all(
            item.status.value == "unverified_catalog_data"
            for item in outcome.rejected
            if item.provenance.get("performance_data_status") == "generated_unverified"
        )
        assert any(
            item.provenance.get("performance_data_status") == "generated_unverified"
            for item in outcome.rejected
        )
    finally:
        window.close()


def _phase2_payload(total_w=5275.0, sensible_w=3810.0, airflow_m3_s=0.354):
    """A real Phase 2 room result, as persisted under engineering_data."""
    from room_engineering import (
        EngineeringValue, RoomAirflow, RoomEngineering, RoomEngineeringResult, RoomLoads,
    )

    def ev(value, unit):
        return EngineeringValue(value, unit, "hap_report", "Cooling", 12, "G01.RTF#x")

    room = RoomEngineering(
        room_id="G01:zone-1:space-g01",
        room_name="Office",
        system_id="G01",
        zone_id="zone-1",
        loads=RoomLoads(
            total_cooling_w=ev(total_w, "W") if total_w is not None else None,
            sensible_cooling_w=ev(sensible_w, "W") if sensible_w is not None else None,
        ),
        airflow=RoomAirflow(
            supply_m3_s=ev(airflow_m3_s, "m³/s") if airflow_m3_s is not None else None),
        source_report="G01.RTF#x",
        validation_status="passed",
    )
    return RoomEngineeringResult((room,), "G01.RTF#x", "passed").to_dict()


def test_app_builds_requirement_from_real_phase2_contract(qapp):
    window = _window_with_room()
    try:
        window.room_engineering_result = _phase2_payload()
        window._p3_refresh_systems()

        # The combo now lists the official Phase 2 room id, not the legacy name.
        assert window.p3_system_combo.currentData() == "G01:zone-1:space-g01"

        window._p3_load_requirement()
        requirement = window._p3_requirement
        assert requirement is not None
        assert requirement.status.value == "valid"
        assert requirement.room_id == "G01:zone-1:space-g01"
        assert requirement.provenance["contract"] == "room-engineering/v1"
        assert requirement.provenance["values"]["total_cooling"]["si_unit"] == "W"
        # 5275 W -> Btu/h via the documented factor.
        assert requirement.required_total_capacity_btuh == pytest.approx(
            5275.0 * 3.412141633)
    finally:
        window.close()


def test_app_reports_incomplete_when_phase2_room_has_no_load(qapp):
    window = _window_with_room()
    try:
        window.room_engineering_result = _phase2_payload(total_w=None, sensible_w=None)
        window._p3_refresh_systems()
        window._p3_load_requirement()
        requirement = window._p3_requirement
        assert requirement is not None
        assert requirement.status.value == "incomplete"
        # A search is still permitted, but it must never claim a match.
        window._p3_search_candidates()
        assert window._p3_outcome is not None
        assert window._p3_outcome.acceptable == ()
    finally:
        window.close()


def test_switching_room_invalidates_previous_phase3_candidates(qapp):
    window = _window_with_room(_room(name="G01", total_btu=18_000.0))
    try:
        window.systems.append(_room(
            name="G03", total_btu=42_000.0, sensible_btu=31_000.0,
            cfm=1_500.0, esp=0.18,
            # Explicit fixture-only provenance: G03 has its own documented
            # system ESP reference; never inherit G01's source on a room switch.
            esp_source_reference="TEST FIXTURE: G03 system ESP design schedule",
        ))
        window._p3_refresh_systems()
        assert window.p3_system_combo.currentData() == "G01"

        window._p3_load_requirement()
        assert window._p3_requirement.room_name == "G01"
        window._p3_search_candidates()
        assert window._p3_outcome is not None

        # Changing the visible room must also change the loaded requirement,
        # clear old candidates, and disable confirmation before another action.
        window.p3_system_combo.setCurrentIndex(1)
        assert window.p3_system_combo.currentData() == "G03"
        assert window._p3_requirement is not None
        assert window._p3_requirement.room_name == "G03"
        assert window._p3_requirement_room_id == "G03"
        assert window._p3_outcome is None
        assert window._p3_rows == []
        assert window.p3_table.rowCount() == 0
        assert not window.p3_confirm_btn.isEnabled()

        # Changing a requirement input invalidates even the newly loaded room.
        window.p3_application.setCurrentText("rooftop")
        assert window._p3_requirement is None
        assert window._p3_requirement_room_id is None
        assert window.p3_table.rowCount() == 0
        assert not window.p3_search_btn.isEnabled()
        assert not window.p3_confirm_btn.isEnabled()
    finally:
        window.close()
