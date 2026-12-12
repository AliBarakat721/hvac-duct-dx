"""Phase 3: typed equipment requirement construction and validation."""
from __future__ import annotations

import pytest

from equipment_selection import (
    APPLICATION_DUCT_SPLIT,
    APPLICATION_ROOFTOP,
    BTUH_PER_KW,
    CFM_PER_M3H,
    RequirementStatus,
    RoomEngineeringInput,
    SelectionPolicy,
    aggregate_system_requirement,
    requirement_from_room,
)


def _room(**overrides):
    payload = {
        "room_id": "R-101",
        "room_name": "Conference Room",
        "system_id": "SYS-A",
        "total_btu": 24_000,
        "sensible_btu": 18_000,
        "heating_btu": 20_000,
        "cfm": 900,
    }
    payload.update(overrides)
    return payload


def test_requirement_from_legacy_room_mapping_keeps_capacity_and_airflow_separate():
    requirement = requirement_from_room(_room(), required_esp_inwg=0.16)

    assert requirement.status is RequirementStatus.VALID
    assert requirement.required_total_capacity_btuh == 24_000
    assert requirement.required_sensible_capacity_btuh == 18_000
    assert requirement.required_heating_capacity_btuh == 20_000
    assert requirement.required_airflow_cfm == 900
    assert requirement.required_esp_inwg == 0.16
    assert requirement.units["thermal_load"] == "Btu/hr"
    assert requirement.units["airflow"] == "CFM"


def test_explicit_unit_keys_are_accepted():
    requirement = requirement_from_room(
        {
            "room_id": "R-2",
            "room_name": "Lab",
            "system_id": "SYS-B",
            "total_capacity_btuh": 30_000,
            "sensible_capacity_btuh": 22_000,
            "airflow_cfm": 1_100,
        }
    )
    assert requirement.required_total_capacity_btuh == 30_000
    assert requirement.required_airflow_cfm == 1_100


def test_kw_and_m3h_are_converted_explicitly_not_mixed():
    requirement = requirement_from_room(
        {
            "room_id": "R-3",
            "room_name": "Metric Room",
            "system_id": "SYS-C",
            "total_btu": 7.0,
            "sensible_btu": 5.0,
            "cfm": 600,
            "units": {"thermal_load": "kW", "airflow": "m3/h"},
        }
    )
    assert requirement.required_total_capacity_btuh == pytest.approx(7.0 * BTUH_PER_KW)
    assert requirement.required_airflow_cfm == pytest.approx(600 * CFM_PER_M3H)
    # The stored unit statement is still Btu/hr and CFM after conversion.
    assert requirement.units["thermal_load"] == "Btu/hr"


def test_missing_total_load_is_incomplete_not_a_zero_capacity_search():
    requirement = requirement_from_room(_room(total_btu=0))
    assert requirement.status is RequirementStatus.INCOMPLETE
    assert any("missing or zero" in issue.message for issue in requirement.issues)


def test_sensible_greater_than_total_is_invalid():
    requirement = requirement_from_room(_room(total_btu=10_000, sensible_btu=12_000))
    assert requirement.status is RequirementStatus.INVALID
    assert any("exceeds total" in issue.message for issue in requirement.issues)


def test_negative_load_is_invalid():
    requirement = requirement_from_room(_room(total_btu=-5))
    assert requirement.status is RequirementStatus.INVALID


def test_missing_identifiers_are_invalid():
    requirement = requirement_from_room(_room(room_id="", system_id=""))
    assert requirement.status is RequirementStatus.INVALID
    fields = {issue.field for issue in requirement.issues}
    assert {"room_id", "system_id"} <= fields


def test_quantity_below_one_is_invalid():
    requirement = requirement_from_room(_room(), quantity=0)
    assert requirement.status is RequirementStatus.INVALID


def test_unknown_application_without_catalog_category_is_invalid():
    requirement = requirement_from_room(_room(application="boiler"))
    assert requirement.status is RequirementStatus.INVALID
    assert any(issue.field == "application" for issue in requirement.issues)


def test_protocol_object_is_accepted():
    class Result:
        room_id = "R-9"
        room_name = "Server Room"
        system_id = "SYS-Z"
        total_btuh = 40_000
        sensible_btuh = 36_000
        heating_btuh = 0
        airflow_cfm = 1_400

    requirement = requirement_from_room(Result())
    assert requirement.status is RequirementStatus.VALID
    assert requirement.required_total_capacity_btuh == 40_000


def test_room_engineering_input_from_mapping_is_the_adapter_boundary():
    source = RoomEngineeringInput.from_mapping(_room())
    assert source.room_id == "R-101"
    assert source.total_btuh == 24_000


def test_policy_version_is_stamped_on_requirement():
    policy = SelectionPolicy(version="policy-test-7")
    requirement = requirement_from_room(_room(), policy=policy)
    assert requirement.policy_version == "policy-test-7"


def test_system_aggregation_sums_each_room_once():
    first = requirement_from_room(_room(room_id="R-1", total_btu=10_000, sensible_btu=8_000, cfm=400))
    second = requirement_from_room(
        _room(room_id="R-2", total_btu=15_000, sensible_btu=11_000, cfm=600, heating_btu=9_000)
    )
    combined = aggregate_system_requirement([first, second], system_id="SYS-A")

    assert combined.required_total_capacity_btuh == 25_000
    assert combined.required_sensible_capacity_btuh == 19_000
    assert combined.required_airflow_cfm == 1_000
    assert combined.units["served_rooms"] == ["R-1", "R-2"]
    assert combined.units["aggregation"] == "sum_of_room_loads"


def test_system_aggregation_rejects_duplicate_rooms_to_prevent_double_counting():
    room = requirement_from_room(_room(room_id="R-1"))
    with pytest.raises(ValueError, match="double-count"):
        aggregate_system_requirement([room, room], system_id="SYS-A")


def test_system_aggregation_rejects_cross_system_rooms_without_registry():
    first = requirement_from_room(_room(room_id="R-1", system_id="SYS-A"))
    foreign = requirement_from_room(_room(room_id="R-2", system_id="SYS-B"))
    with pytest.raises(ValueError, match="must belong to system"):
        aggregate_system_requirement([first, foreign], system_id="SYS-A")


def test_system_aggregation_requires_a_non_empty_target_system():
    room = requirement_from_room(_room(room_id="R-1", system_id="SYS-A"))
    with pytest.raises(ValueError, match="system_id is required"):
        aggregate_system_requirement([room], system_id="")


def test_system_aggregation_takes_worst_case_esp_and_strictest_sound():
    first = requirement_from_room(_room(room_id="R-1"), required_esp_inwg=0.10, max_sound_dba=40)
    second = requirement_from_room(_room(room_id="R-2"), required_esp_inwg=0.25, max_sound_dba=35)
    combined = aggregate_system_requirement([first, second], system_id="SYS-A")
    assert combined.required_esp_inwg == 0.25
    assert combined.max_sound_dba == 35


def test_application_is_preserved_for_rooftop():
    requirement = requirement_from_room(_room(application=APPLICATION_ROOFTOP))
    assert requirement.application == APPLICATION_ROOFTOP
    assert requirement.application != APPLICATION_DUCT_SPLIT


def test_requirement_mapping_uses_shared_number_normalization_for_locale_formats():
    room = _room(
        total_btu="1,234,567",
        sensible_btu="1.234,5",
        cfm="1\u00a0234,5",
    )
    requirement = requirement_from_room(room)
    assert requirement.required_total_capacity_btuh == pytest.approx(1_234_567)
    assert requirement.required_sensible_capacity_btuh == pytest.approx(1_234.5)
    assert requirement.required_airflow_cfm == pytest.approx(1_234.5)


def test_missing_required_sensible_or_airflow_is_incomplete_not_a_zero_requirement():
    sensible_missing = requirement_from_room(_room(sensible_btu=None))
    airflow_missing = requirement_from_room(_room(cfm=None))
    assert sensible_missing.status is RequirementStatus.INCOMPLETE
    assert sensible_missing.required_sensible_capacity_btuh is None
    assert sensible_missing.provenance["input_states"]["sensible"] == "missing"
    assert airflow_missing.status is RequirementStatus.INCOMPLETE
    assert airflow_missing.required_airflow_cfm is None
    assert airflow_missing.provenance["input_states"]["airflow"] == "missing"


def test_invalid_numeric_and_non_finite_inputs_are_not_treated_as_missing_zero():
    invalid_text = requirement_from_room(_room(total_btu="not-a-number"))
    invalid_bool = requirement_from_room(_room(sensible_btu=True))
    invalid_nan = requirement_from_room(_room(total_btu=float("nan")))
    assert invalid_text.status is RequirementStatus.INVALID
    assert invalid_text.provenance["input_states"]["total"] == "invalid"
    assert invalid_bool.status is RequirementStatus.INVALID
    assert invalid_bool.provenance["input_states"]["sensible"] == "invalid"
    assert invalid_nan.status is RequirementStatus.INVALID


def test_mbh_and_w_units_are_converted_explicitly():
    mbh = requirement_from_room({**_room(), "total_btu": 24.0, "units": {"thermal_load": "MBH", "airflow": "CFM"}})
    watts = requirement_from_room({**_room(), "total_btu": 7000.0, "units": {"thermal_load": "W", "airflow": "CFM"}})
    assert mbh.required_total_capacity_btuh == pytest.approx(24_000)
    assert watts.required_total_capacity_btuh == pytest.approx(7000 * BTUH_PER_KW / 1000)


def test_system_aggregation_preserves_missing_input_state():
    missing = requirement_from_room(_room(room_id="R-1", total_btu=None))
    known = requirement_from_room(_room(room_id="R-2"))
    combined = aggregate_system_requirement([missing, known], system_id="SYS-A")
    assert combined.status is RequirementStatus.INCOMPLETE
    assert combined.provenance["input_states"]["total"] == "missing"
    assert combined.provenance["input_states_by_room"]["R-1"]["total"] == "missing"


def test_mapping_requirement_records_original_units_for_each_input():
    requirement = requirement_from_room({
        **_room(),
        "units": {"thermal_load": "kW", "airflow": "m3/h"},
    })
    assert requirement.provenance["input_units"] == {
        "total": "kw", "sensible": "kw", "heating": "kw", "airflow": "m3/h",
    }


def test_optional_zero_design_temperature_is_preserved():
    source = RoomEngineeringInput.from_mapping({
        **_room(),
        "design_indoor_db_c": 0.0,
        "design_indoor_wb_c": 0,
        "design_outdoor_db_c": 0,
    })
    assert source.design_indoor_db_c == 0.0
    assert source.design_indoor_wb_c == 0.0
    assert source.design_outdoor_db_c == 0.0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("required_esp_inwg", float("nan")),
        ("required_esp_inwg", float("inf")),
        ("max_sound_dba", float("nan")),
        ("max_sound_dba", float("-inf")),
        ("voltage_v", float("nan")),
        ("voltage_v", True),
        ("required_esp_inwg", True),
    ],
)
def test_optional_engineering_constraints_reject_non_finite_or_boolean_values(field, value):
    requirement = requirement_from_room(_room(), **{field: value})
    assert requirement.status is RequirementStatus.INVALID
    assert any(issue.field == field for issue in requirement.issues)
    assert getattr(requirement, field) is None


@pytest.mark.parametrize("quantity", [True, 1.5, "2", 0, -1])
def test_quantity_requires_positive_integer(quantity):
    requirement = requirement_from_room(_room(), quantity=quantity)
    assert requirement.status is RequirementStatus.INVALID
    assert any(issue.field == "quantity" for issue in requirement.issues)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"capacity_margin_percent": float("nan")},
        {"airflow_margin_percent": float("inf")},
        {"max_oversize_ratio": 0.9},
        {"preferred_oversize_ratio": 1.6},
        {"require_airflow": 1},
        {"application_categories": {"diffuser": "not-a-sequence"}},
    ],
)
def test_selection_policy_rejects_invalid_policy_values(kwargs):
    with pytest.raises(ValueError):
        SelectionPolicy(**kwargs)
