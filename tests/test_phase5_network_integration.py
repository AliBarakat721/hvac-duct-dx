from dataclasses import replace

import pytest

from duct_design import (
    DuctDesignOptions,
    EspVerificationStatus,
    NetworkTerminalInput,
    calculate_integrated_network,
)


def _options():
    return DuctDesignOptions(
        max_velocity_fpm=100_000,
        max_friction_inwg_100ft=10,
        min_width_in=8,
        max_width_in=16,
        min_height_in=8,
        max_height_in=16,
    )


def _equipment(esp=0.5):
    return {
        "selected_equipment_id": "AHU-1",
        "rated_airflow_cfm": 995,
        "available_esp_inwg": esp,
        "available_esp_provenance": {
            "status": "VERIFIED_CATALOG_OPERATING_POINT",
            "value_inwg": esp,
        },
    }


def _terminals():
    return (
        NetworkTerminalInput(
            "D1", "G01", 30, diffuser_selection={
                "status": "selected", "airflow_per_diffuser_cfm": 400, "quantity": 1,
                "pressure_drop_inwg": 0.15,
            }, width_in=12, height_in=12,
        ),
        NetworkTerminalInput(
            "D2", "G02", 25, diffuser_selection={
                "status": "selected", "airflow_per_diffuser_cfm": 350, "quantity": 1,
                "pressure_drop_inwg": 0.10,
            }, width_in=12, height_in=12,
        ),
        NetworkTerminalInput(
            "D3", "G03", 20, diffuser_selection={
                "status": "selected", "airflow_per_diffuser_cfm": 245, "quantity": 1,
                "pressure_drop_inwg": 0.08,
            }, width_in=10, height_in=10,
        ),
    )


def test_integrated_network_derives_segment_airflow_from_selected_diffusers():
    result = calculate_integrated_network(_equipment(), _terminals(), _options())

    assert result.network_result.calculated_airflow_cfm == pytest.approx(995)
    assert result.airflow_reconciliation == "MATCH"
    assert result.unallocated_airflow_cfm == pytest.approx(0)
    assert {
        row.segment_id: row.calculated_airflow_cfm
        for row in result.network_result.segments
    } == {"D1:DUCT": 400, "D2:DUCT": 350, "D3:DUCT": 245}
    assert result.esp_verification.status is EspVerificationStatus.PASS


def test_multiple_diffusers_on_one_terminal_use_total_selected_quantity_flow():
    terminals = (NetworkTerminalInput(
        "D1", "G01", 30, diffuser_selection={
            "status": "selected", "airflow_per_diffuser_cfm": 200, "quantity": 2,
        }, width_in=12, height_in=12,
    ),)
    result = calculate_integrated_network(
        {"selected_equipment_id": "AHU-1", "rated_airflow_cfm": 500,
         "available_esp_inwg": 0.5,
         "available_esp_provenance": {
             "status": "VERIFIED_CATALOG_OPERATING_POINT", "value_inwg": 0.5,
         }}, terminals, _options(),
    )

    assert result.allocated_airflow_cfm == pytest.approx(400)
    assert result.unallocated_airflow_cfm == pytest.approx(100)
    assert result.airflow_reconciliation == "UNALLOCATED"
    assert result.network_result.segments[0].calculated_airflow_cfm == pytest.approx(400)


def test_overallocated_diffusers_are_rejected_before_network_calculation():
    terminals = (NetworkTerminalInput(
        "D1", "G01", 30, diffuser_selection={
            "status": "selected", "airflow_per_diffuser_cfm": 600, "quantity": 2,
        },
    ),)

    with pytest.raises(ValueError, match="exceeds equipment airflow"):
        calculate_integrated_network(_equipment(), terminals, _options())


def test_critical_path_pressure_must_fit_equipment_esp():
    result = calculate_integrated_network(_equipment(esp=0.0001), _terminals(), _options())

    assert result.esp_verification.status is EspVerificationStatus.FAIL
    assert result.esp_verification.critical_path_pressure_inwg > 0.0001
    assert result.esp_verification.margin_inwg < 0


def test_missing_esp_is_explicitly_unverified():
    result = calculate_integrated_network(
        {"selected_equipment_id": "AHU-1", "rated_airflow_cfm": 995},
        _terminals(), _options(),
    )

    assert result.esp_verification.status is EspVerificationStatus.UNVERIFIED
    assert result.esp_verification.available_esp_inwg is None


def test_missing_terminal_pressure_loss_is_explicitly_unverified():
    terminals = tuple(
        NetworkTerminalInput(
            item.terminal_id,
            item.room_id,
            item.length_ft,
            diffuser_selection={
                "status": "selected",
                "airflow_per_diffuser_cfm": item.diffuser_selection["airflow_per_diffuser_cfm"],
                "quantity": 1,
            },
            width_in=item.width_in,
            height_in=item.height_in,
        )
        for item in _terminals()
    )
    result = calculate_integrated_network(_equipment(), terminals, _options())

    assert result.esp_verification.status is EspVerificationStatus.UNVERIFIED
    assert any("terminal pressure budget is incomplete" in reason
               for reason in result.esp_verification.reasons)


def test_catalog_max_esp_is_not_substituted_for_operating_point_esp():
    result = calculate_integrated_network(
        {
            "selected_equipment_id": "AHU-1",
            "rated_airflow_cfm": 995,
            "catalog_max_esp_inwg": 0.5,
        },
        _terminals(), _options(),
    )

    assert result.esp_verification.status is EspVerificationStatus.UNVERIFIED
    assert result.esp_verification.available_esp_inwg is None


def test_legacy_numeric_esp_without_provenance_is_not_verified():
    result = calculate_integrated_network(
        {
            "selected_equipment_id": "AHU-1",
            "rated_airflow_cfm": 995,
            "available_esp_inwg": 0.5,
        },
        _terminals(), _options(),
    )

    assert result.esp_verification.status is EspVerificationStatus.UNVERIFIED
    assert result.esp_verification.available_esp_inwg is None


def test_legacy_aggregate_fitting_k_downgrades_esp_verification():
    terminals = (
        replace(_terminals()[0], fitting_k=0.25),
        *_terminals()[1:],
    )
    result = calculate_integrated_network(_equipment(), terminals, _options())

    assert result.esp_verification.status is EspVerificationStatus.UNVERIFIED
    assert any("legacy aggregate ΣK" in reason for reason in result.esp_verification.reasons)


def test_unselected_diffuser_cannot_supply_network_airflow():
    terminals = (NetworkTerminalInput(
        "D1", "G01", 30, diffuser_selection={
            "status": "no_candidate", "airflow_per_diffuser_cfm": 400, "quantity": 1,
        },
    ),)

    with pytest.raises(ValueError, match="positive selected diffuser airflow"):
        calculate_integrated_network(_equipment(), terminals, _options())


def test_typed_total_pressure_is_not_used_as_terminal_pressure_loss():
    from duct_design.integration import _terminal_pressure_loss

    total_pressure = NetworkTerminalInput(
        "D-TOTAL", "G01", 30,
        diffuser_selection={
            "status": "selected",
            "pressure_drop_inwg": 0.15,
            "pressure_value_inwg": 0.15,
            "pressure_value_basis": "total",
        },
    )
    pressure_loss = NetworkTerminalInput(
        "D-LOSS", "G01", 30,
        diffuser_selection={
            "status": "selected",
            "pressure_value_inwg": 0.15,
            "pressure_value_basis": "pressure_loss",
        },
    )
    assert _terminal_pressure_loss(total_pressure) is None
    assert _terminal_pressure_loss(pressure_loss) == pytest.approx(0.15)
