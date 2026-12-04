import pytest

from airflow_utils import (
    design_airflow_cfm,
    normalize_airflow_fields,
    reconcile_airflow,
    resolve_diffuser_airflow,
)


def test_selected_equipment_airflow_reaches_diffuser_design_flow():
    item = {
        "system": "G01",
        "cfm": 396,
        "required_cfm": 396,
        "design_cfm": 396,
        "available_unit_cfm": 995,
        "airflow_provenance": "unverified_catalog_point",
    }

    resolved = resolve_diffuser_airflow(item)

    assert resolved["room_required_airflow_cfm"] == pytest.approx(396)
    assert resolved["room_design_airflow_cfm"] == pytest.approx(396)
    assert resolved["equipment_airflow_cfm"] == pytest.approx(995)
    assert resolved["diffuser_design_airflow_cfm"] == pytest.approx(995)
    assert design_airflow_cfm(item) == pytest.approx(995)


def test_normalization_keeps_room_and_equipment_fields_separate():
    item = {
        "cfm": 396,
        "required_cfm": 396,
        "design_cfm": 396,
        "available_unit_cfm": 995,
    }

    normalize_airflow_fields(item)

    assert item["room_required_airflow_cfm"] == 396
    assert item["room_design_airflow_cfm"] == 396
    assert item["equipment_airflow_cfm"] == 995
    assert item["diffuser_design_airflow_cfm"] == 995


def test_missing_equipment_airflow_does_not_fallback_to_room_requirement():
    item = {"cfm": 396, "required_cfm": 396, "design_cfm": 396}

    resolved = resolve_diffuser_airflow(item)
    reconciliation = reconcile_airflow(item)

    assert resolved["diffuser_design_airflow_cfm"] is None
    assert "cannot be inferred" in resolved["error"]
    assert design_airflow_cfm(item) == 0
    assert reconciliation["design_cfm"] is None


def test_shared_equipment_requires_explicit_room_allocation():
    shared = {
        "system": "G01",
        "cfm": 396,
        "equipment_airflow_cfm": 1200,
        "equipment_served_systems": ["G01", "G02"],
    }

    unresolved = resolve_diffuser_airflow(shared)
    assert unresolved["diffuser_design_airflow_cfm"] is None
    assert unresolved["airflow_provenance"] == "invalid_shared_equipment_allocation"

    shared["room_airflow_allocations"] = {"G01": 995, "G02": 205}
    resolved = resolve_diffuser_airflow(shared)
    assert resolved["diffuser_design_airflow_cfm"] == pytest.approx(995)
    assert resolved["airflow_provenance"] == "selected_equipment_room_allocation"
