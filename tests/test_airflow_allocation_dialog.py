import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _options():
    equipment = [{
        "equipment_id": "EQ-1",
        "system_id": "SYS-1",
        "model": "IDU-24",
        "equipment_airflow_cfm": 900.0,
        "selection_id": "SEL-1",
        "indoor_unit_id": "IDU-1",
    }]
    rooms = [{
        "project_room_id": "ROOM-1",
        "system_id": "SYS-1",
        "name": "Office",
        "required_airflow_cfm": 420.0,
        "room_source": "CAD",
        "hap_source": "HAP-ROOM-1",
        "hap_source_report": "office.RTF",
        "hap_airflow_provenance": {"source": "hap_report", "raw_value": 0.198, "raw_unit": "m3/s"},
    }]
    return equipment, rooms


def test_allocation_dialog_adds_explicit_cfm_with_hap_requirement(qapp):
    from duct_design.airflow_allocation_dialog import AirflowAllocationDialog

    equipment, rooms = _options()
    dialog = AirflowAllocationDialog(equipment, rooms)
    try:
        assert dialog.room_combo.count() == 1
        assert dialog.room_combo.itemData(0) == "ROOM-1"
        assert "420.00 CFM" in dialog.required_label.text()
        dialog.airflow_spin.setValue(400.0)
        dialog.add_button.click()

        assert len(dialog.allocations) == 1
        record = dialog.allocations[0]
        assert record["equipment_id"] == "EQ-1"
        assert record["project_room_id"] == "ROOM-1"
        assert record["system_id"] == "SYS-1"
        assert record["allocated_airflow"] == pytest.approx(400.0)
        assert record["room_required_airflow_cfm"] == pytest.approx(420.0)
        assert record["confirmed_selection_id"] == "SEL-1"
        assert record["indoor_unit_id"] == "IDU-1"
        assert record["provenance"]["hap_source"] == "HAP-ROOM-1"
        assert record["provenance"]["hap_source_report"] == "office.RTF"
        assert record["provenance"]["hap_airflow"]["raw_value"] == pytest.approx(0.198)
        assert "400.00 / 900.00 CFM" in dialog.summary_label.text()
        assert "variance -20.00 CFM" in dialog.summary_label.text()
    finally:
        dialog.close()


def test_allocation_dialog_updates_existing_pair_without_duplicate(qapp):
    from duct_design.airflow_allocation_dialog import AirflowAllocationDialog

    equipment, rooms = _options()
    existing = [{
        "equipment_id": "EQ-1",
        "project_room_id": "ROOM-1",
        "allocated_airflow": 400.0,
        "airflow_unit": "CFM",
        "system_id": "SYS-1",
        "allocation_revision": 2,
        "room_required_airflow_cfm": 420.0,
    }]
    dialog = AirflowAllocationDialog(equipment, rooms, existing)
    try:
        dialog.table.selectRow(0)
        dialog.airflow_spin.setValue(410.0)
        dialog.add_button.click()
        assert len(dialog.allocations) == 1
        assert dialog.allocations[0]["allocated_airflow"] == pytest.approx(410.0)
        assert dialog.allocations[0]["allocation_revision"] == 3
    finally:
        dialog.close()


def test_allocation_dialog_does_not_offer_rooms_from_other_system(qapp):
    from duct_design.airflow_allocation_dialog import AirflowAllocationDialog

    equipment, rooms = _options()
    rooms.append({
        "project_room_id": "ROOM-2",
        "system_id": "SYS-2",
        "name": "Other system room",
        "required_airflow_cfm": 300.0,
    })
    dialog = AirflowAllocationDialog(equipment, rooms)
    try:
        assert dialog.room_combo.count() == 1
        assert dialog.room_combo.itemData(0) == "ROOM-1"
    finally:
        dialog.close()


def test_duplicate_canonical_room_options_preserve_exact_hap_requirement(qapp):
    from duct_design.airflow_allocation_dialog import AirflowAllocationDialog

    equipment, rooms = _options()
    rooms.append({
        "project_room_id": "ROOM-1",
        "system_id": "SYS-1",
        "name": "Office",
        "required_airflow_cfm": None,
        "room_source": "CAD",
        "hap_source": None,
    })
    dialog = AirflowAllocationDialog(equipment, rooms)
    try:
        assert dialog.room_combo.count() == 1
        assert "420.00 CFM" in dialog.required_label.text()
    finally:
        dialog.close()


def test_duplicate_canonical_room_options_reject_conflicting_hap_requirements(qapp):
    from duct_design.airflow_allocation_dialog import AirflowAllocationDialog

    equipment, rooms = _options()
    rooms.append({
        "project_room_id": "ROOM-1",
        "system_id": "SYS-1",
        "name": "Office",
        "required_airflow_cfm": 430.0,
    })
    with pytest.raises(ValueError, match="Conflicting HAP airflow requirements"):
        AirflowAllocationDialog(equipment, rooms)



def test_existing_non_cfm_allocation_is_normalized_before_editing(qapp):
    from airflow_utils import convert_airflow
    from duct_design.airflow_allocation_dialog import AirflowAllocationDialog

    equipment, rooms = _options()
    existing = [{
        "equipment_id": "EQ-1",
        "project_room_id": "ROOM-1",
        "allocated_airflow": 100.0,
        "airflow_unit": "L/s",
        "system_id": "SYS-1",
        "allocation_revision": 1,
        "room_required_airflow_cfm": 420.0,
    }]
    dialog = AirflowAllocationDialog(equipment, rooms, existing)
    try:
        expected_cfm = convert_airflow(100.0, "L/s", "CFM")
        assert dialog.allocations[0]["airflow_unit"] == "CFM"
        assert dialog.allocations[0]["allocated_airflow"] == pytest.approx(expected_cfm)
        assert dialog.airflow_spin.value() == pytest.approx(0.0)
        dialog.table.selectRow(0)
        assert dialog.airflow_spin.value() == pytest.approx(expected_cfm, abs=0.01)
        assert f"{expected_cfm:,.2f} / 900.00 CFM" in dialog.summary_label.text()
    finally:
        dialog.close()


def test_allocation_dialog_displays_over_capacity_without_adjusting_airflow(qapp):
    from duct_design.airflow_allocation_dialog import AirflowAllocationDialog

    equipment, rooms = _options()
    dialog = AirflowAllocationDialog(equipment, rooms)
    try:
        dialog.airflow_spin.setValue(910.0)
        dialog.add_button.click()
        assert dialog.allocations[0]["allocated_airflow"] == pytest.approx(910.0)
        assert "OVER CAPACITY" in dialog.summary_label.text()
    finally:
        dialog.close()


def test_allocation_dialog_requires_explicit_airflow_and_does_not_prefill_hap(qapp):
    from duct_design.airflow_allocation_dialog import AirflowAllocationDialog

    equipment, rooms = _options()
    dialog = AirflowAllocationDialog(equipment, rooms)
    try:
        assert dialog.airflow_spin.value() == pytest.approx(0.0)
        assert dialog.airflow_spin.specialValueText() == "Not entered"
        dialog.add_button.click()
        assert not dialog.allocations
        dialog.airflow_spin.setValue(400.0)
        dialog.add_button.click()
        assert len(dialog.allocations) == 1
        assert dialog.allocations[0]["allocated_airflow"] == pytest.approx(400.0)
    finally:
        dialog.close()

def test_allocation_dialog_does_not_infer_missing_hap_requirement(qapp):
    from duct_design.airflow_allocation_dialog import AirflowAllocationDialog

    equipment, rooms = _options()
    rooms[0]["required_airflow_cfm"] = None
    rooms[0]["hap_source"] = None
    dialog = AirflowAllocationDialog(equipment, rooms)
    try:
        dialog.airflow_spin.setValue(300.0)
        dialog.add_button.click()
        assert "HAP requirement unavailable (not inferred)." in dialog.summary_label.text()
    finally:
        dialog.close()



def test_hap_airflow_can_be_copied_as_proposal_but_requires_explicit_add(qapp):
    from duct_design.airflow_allocation_dialog import AirflowAllocationDialog

    equipment, rooms = _options()
    dialog = AirflowAllocationDialog(equipment, rooms)
    try:
        assert dialog.use_hap_button.isEnabled()
        assert not dialog.allocations
        dialog.use_hap_button.click()

        assert dialog.airflow_spin.value() == pytest.approx(420.0)
        assert not dialog.allocations
        assert "not yet allocated" in dialog.required_label.text().lower()

        dialog.add_button.click()
        assert len(dialog.allocations) == 1
        record = dialog.allocations[0]
        assert record["allocated_airflow"] == pytest.approx(420.0)
        assert record["allocation_source"] == "user_explicit"
        assert record["provenance"]["hap_airflow_used_as_proposal"] is True
        assert record["provenance"]["user_confirmed"] is True
    finally:
        dialog.close()


def test_changing_room_clears_previous_airflow_and_disables_missing_hap_proposal(qapp):
    from duct_design.airflow_allocation_dialog import AirflowAllocationDialog

    equipment, rooms = _options()
    rooms.append({
        "project_room_id": "ROOM-2",
        "system_id": "SYS-1",
        "name": "Meeting Room",
        "required_airflow_cfm": None,
    })
    dialog = AirflowAllocationDialog(equipment, rooms)
    try:
        dialog.airflow_spin.setValue(410.0)
        next_room = dialog.room_combo.findData("ROOM-2")
        dialog.room_combo.setCurrentIndex(next_room)

        assert dialog.airflow_spin.value() == pytest.approx(0.0)
        assert not dialog.use_hap_button.isEnabled()
        dialog.use_hap_button.click()
        assert dialog.airflow_spin.value() == pytest.approx(0.0)
        assert not dialog.allocations
    finally:
        dialog.close()
