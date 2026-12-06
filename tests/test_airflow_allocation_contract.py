import pytest

from airflow_utils import resolve_diffuser_airflow, validate_room_airflow_allocations
from project_persistence import ProjectFileError, create_project_document, restore_project_state


def _shared(**overrides):
    item = {
        "system": "G01",
        "cfm": 396,
        "equipment_airflow_cfm": 1200,
        "equipment_served_systems": ["G01", "G02", "G03"],
        "room_airflow_allocations": {"G01": 400, "G02": 350, "G03": 245},
    }
    item.update(overrides)
    return item


def test_shared_allocations_are_validated_and_report_unallocated_airflow():
    result = validate_room_airflow_allocations(_shared())

    assert result["valid"] is True
    assert result["allocated_airflow_cfm"] == pytest.approx(995)
    assert result["unallocated_airflow_cfm"] == pytest.approx(205)

    resolved = resolve_diffuser_airflow(_shared())
    assert resolved["diffuser_design_airflow_cfm"] == pytest.approx(400)
    assert resolved["allocation_check"]["unallocated_airflow_cfm"] == pytest.approx(205)


def test_allocations_cannot_exceed_equipment_airflow():
    result = validate_room_airflow_allocations(
        _shared(room_airflow_allocations={"G01": 500, "G02": 500, "G03": 300})
    )

    assert result["valid"] is False
    assert "exceeds equipment airflow" in " ".join(result["issues"])
    assert resolve_diffuser_airflow(_shared(
        room_airflow_allocations={"G01": 500, "G02": 500, "G03": 300}
    ))["diffuser_design_airflow_cfm"] is None


def test_shared_allocations_require_exact_served_room_coverage():
    result = validate_room_airflow_allocations(
        _shared(room_airflow_allocations={"G01": 995, "G02": 205, "G04": 10})
    )

    assert result["valid"] is False
    assert any("missing airflow allocation for: G03" in issue for issue in result["issues"])
    assert any("unknown room(s): G04" in issue for issue in result["issues"])


def _settings():
    return {
        "diffuser_application": "office", "diffuser_type": "ceiling",
        "diffuser_max_nc": 35, "diffuser_max_dp_inwg": 0.3,
        "energy_hours_per_year": 2000, "energy_tariff": "0.1",
        "energy_currency": "USD", "diffuser_room_width_ft": 20,
        "diffuser_room_length_ft": 20, "diffuser_ceiling_height_ft": 10,
    }


def test_allocation_fields_survive_project_round_trip():
    cart = {"G01": {"model": "TEST", "catalog": "Test", "class_kbtu": 24,
                     "total_btu": 24000, "sensible_btu": 18000, "cfm": 400,
                     "esp": 0.5, "outdoor": 0, "fan": "High", "status": "selected",
                     "equipment_served_systems": ["G01", "G02"],
                     "equipment_airflow_cfm": 995,
                     "room_airflow_allocations": {"G01": 400, "G02": 595}}}
    document = create_project_document(cart, _settings())
    restored, _, _, _ = restore_project_state(document)

    assert restored["G01"]["equipment_served_systems"] == ["G01", "G02"]
    assert restored["G01"]["room_airflow_allocations"] == {"G01": 400, "G02": 595}


def test_invalid_saved_allocation_values_are_rejected():
    cart = {"G01": {"model": "TEST", "catalog": "Test", "class_kbtu": 24,
                     "total_btu": 24000, "sensible_btu": 18000, "cfm": 400,
                     "esp": 0.5, "outdoor": 0, "fan": "High", "status": "selected",
                     "room_airflow_allocations": {"G01": -1}}}
    with pytest.raises(ProjectFileError, match="room_airflow_allocations"):
        create_project_document(cart, _settings())
