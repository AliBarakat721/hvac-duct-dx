from types import SimpleNamespace

import pytest

from room_designer_engineering import (
    p4_room_designer_spec,
    resolve_room_designer_throw,
    room_layout_apply_blockers,
)


def _spec(kind="round", size='12"', airflow=500.0, qty=2):
    return SimpleNamespace(
        kind=kind,
        family_id={"round": "round_ccd_supply", "square3": "square_scd3"}.get(kind),
        size_label=size,
        model=f"TEST-{kind}",
        cfm_per_unit=airflow,
        qty=qty,
        throw_t50_ft=12.0,
        throw_basis_verified=False,
        verification_status="transcribed_needs_vendor_confirmation",
    )


def test_round_diffuser_uses_generic_ashrae_zone3_throw_not_unverified_vendor_t50():
    decision = resolve_room_designer_throw(_spec(), mounting_height_m=2.8)

    assert decision.status == "preliminary_ashrae_zone3"
    assert decision.throw_m == pytest.approx(
        decision.metadata["throw_zone3_m_by_terminal_velocity_fpm"]["50.0"]
    )
    assert decision.metadata["method"] == (
        "ASHRAE_Fundamentals_2025_Ch20_Zone3_Eq4_Eq5"
    )
    assert decision.metadata["equation"] == (
        "X = Kc3 * Qo / (Vx * sqrt(Ao))"
    )
    assert decision.metadata["equation_units"]["Ao"] == "m2"
    assert decision.metadata["kc3"] == pytest.approx(1.1)
    assert decision.metadata["ao_basis"] == "neck"
    assert decision.metadata["zone4_50fpm_reduction_applied"] is False
    assert decision.metadata["verification_status"] == (
        "generic_standard_reference_not_product_verified"
    )


def test_explicit_legacy_four_way_square_uses_generic_four_way_kc3_and_neck_area():
    spec = _spec(kind="square", size='12×12"', airflow=600.0)
    spec.family_id = "4scd"
    spec.discharge_pattern = "4-way"
    decision = resolve_room_designer_throw(spec, mounting_height_m=3.0)

    assert decision.status == "preliminary_ashrae_zone3"
    assert decision.metadata["kc3"] == pytest.approx(3.8)
    assert decision.metadata["ao_basis"] == "neck"


def test_three_way_square_fails_closed_without_product_kc3():
    decision = resolve_room_designer_throw(
        _spec(kind="square3", size='12×12"'),
        mounting_height_m=2.8,
    )

    assert decision.throw_m is None
    assert decision.status == "unsupported_family_throw_basis"


def test_supplier_verified_t50_takes_precedence_over_generic_estimate():
    spec = _spec()
    spec.throw_basis_verified = True
    spec.throw_data_complete = True
    spec.verification_status = "verified"

    decision = resolve_room_designer_throw(spec, mounting_height_m=2.8)

    assert decision.status == "manufacturer_verified_t50"
    assert decision.throw_m == pytest.approx(12.0 * 0.3048)
    assert decision.metadata["method"] == "manufacturer_catalog_T50"


def test_verified_label_with_incomplete_throw_data_does_not_use_manufacturer_t50():
    spec = _spec()
    spec.throw_basis_verified = True
    spec.throw_data_complete = False
    spec.verification_status = "verified"

    decision = resolve_room_designer_throw(spec, mounting_height_m=2.8)

    assert decision.status == "preliminary_ashrae_zone3"
    assert decision.metadata["method"] == (
        "ASHRAE_Fundamentals_2025_Ch20_Zone3_Eq4_Eq5"
    )


def test_invalid_mounting_height_fails_closed():
    decision = resolve_room_designer_throw(_spec(), mounting_height_m=float("nan"))

    assert decision.throw_m is None
    assert decision.status == "invalid_mounting_height"


def test_apply_gate_requires_geometry_selection_current_layout_and_supply():
    active_key = 'TEST-round|12"|2'
    active_signature = 'TEST-round|12"|2|CFM=500.000|THROW=3.200|ASHRAE'
    supply = tuple(
        SimpleNamespace(
            stale=False,
            throw_basis="ASHRAE_Fundamentals_2025_Ch20_Zone3_Eq4_Eq5",
            diffuser_option_key=active_key,
            diffuser_operating_point_signature=active_signature,
        )
        for _ in range(4)
    )
    blockers = room_layout_apply_blockers(
        geometry_valid=True,
        layout_stale=False,
        validation_errors=(),
        active_spec=_spec(),
        active_option_key=active_key,
        active_operating_point_signature=active_signature,
        active_throw_m=2.5,
        supply_count=4,
        placements=supply,
        return_warnings=(),
    )

    assert blockers == ()


def test_apply_gate_blocks_stale_or_incomplete_design():
    active_key = 'TEST-round|12"|2'
    active_signature = 'TEST-round|12"|2|CFM=500.000|THROW=3.200|ASHRAE'
    supply = tuple(
        SimpleNamespace(
            stale=False,
            throw_basis="ASHRAE_Fundamentals_2025_Ch20_Zone3_Eq4_Eq5",
            diffuser_option_key=active_key,
            diffuser_operating_point_signature=active_signature,
        )
        for _ in range(4)
    )
    stale_return = SimpleNamespace(stale=True)
    blockers = room_layout_apply_blockers(
        geometry_valid=True,
        layout_stale=False,
        validation_errors=(),
        active_spec=_spec(),
        active_option_key=active_key,
        active_operating_point_signature=active_signature,
        active_throw_m=2.5,
        supply_count=4,
        placements=(*supply, stale_return),
        return_warnings=("Return placement failed.",),
    )

    assert "One or more diffuser placements are stale." in blockers
    assert "Return placement failed." in blockers


def test_apply_gate_blocks_when_no_verified_or_generic_throw_is_available():
    blockers = room_layout_apply_blockers(
        geometry_valid=True,
        layout_stale=False,
        validation_errors=(),
        active_spec=_spec(kind="square3"),
        active_option_key='TEST-square3|12×12"|2',
        active_operating_point_signature='unsupported',
        active_throw_m=None,
        supply_count=4,
        placements=(),
        return_warnings=(),
    )

    assert "No valid manufacturer or ASHRAE 50 fpm throw is available." in blockers



def test_apply_gate_blocks_legacy_placements_without_throw_provenance():
    blockers = room_layout_apply_blockers(
        geometry_valid=True,
        layout_stale=False,
        validation_errors=(),
        active_spec=_spec(),
        active_option_key='TEST-round|12"|2',
        active_operating_point_signature='TEST-round|12"|2|CFM=500.000|THROW=3.200|ASHRAE',
        active_throw_m=2.5,
        supply_count=1,
        placements=(SimpleNamespace(
            stale=False,
            throw_basis="legacy_unverified",
            diffuser_option_key='TEST-round|12"|2',
            diffuser_operating_point_signature='TEST-round|12"|2|CFM=500.000|THROW=3.200|ASHRAE',
        ),),
        return_warnings=(),
    )

    assert "One or more supply diffusers have no traceable throw basis." in blockers



def test_room_persistence_keeps_engineering_status_and_throw_basis():
    from room_designer import DiffuserPlacement, Room

    room = Room(
        engineering_status="PRELIMINARY",
        air_distribution_screening={
            "method": "ASHRAE_Fundamentals_2025_Ch20_Zone3_Eq4_Eq5",
            "kc3": 1.1,
            "ao_basis": "neck",
            "throw_m": 3.2,
        },
    )
    room.diffusers = [
        DiffuserPlacement(
            "D1", 1.0, 1.0, 3.2,
            throw_basis="ASHRAE_Fundamentals_2025_Ch20_Zone3_Eq4_Eq5",
            diffuser_option_key='TEST-round|12"|2',
            diffuser_operating_point_signature='TEST-round|12"|2|CFM=500.000|THROW=3.200|ASHRAE',
        )
    ]

    restored = Room.from_dict(room.to_dict())

    assert restored.engineering_status == "PRELIMINARY"
    assert restored.air_distribution_screening["kc3"] == pytest.approx(1.1)
    assert restored.diffusers[0].throw_basis == (
        "ASHRAE_Fundamentals_2025_Ch20_Zone3_Eq4_Eq5"
    )
    assert restored.diffusers[0].diffuser_option_key == 'TEST-round|12"|2'
    assert restored.diffusers[0].diffuser_operating_point_signature == (
        'TEST-round|12"|2|CFM=500.000|THROW=3.200|ASHRAE'
    )



def test_apply_gate_blocks_when_same_candidate_has_a_changed_airflow_operating_point():
    active_key = 'TEST-round|12"|2'
    supply = SimpleNamespace(
        stale=False,
        throw_basis="ASHRAE_Fundamentals_2025_Ch20_Zone3_Eq4_Eq5",
        diffuser_option_key=active_key,
        diffuser_operating_point_signature=(
            'TEST-round|12"|2|CFM=400.000|THROW=2.800|ASHRAE'
        ),
    )

    blockers = room_layout_apply_blockers(
        geometry_valid=True,
        layout_stale=False,
        validation_errors=(),
        active_spec=_spec(airflow=500.0),
        active_option_key=active_key,
        active_operating_point_signature=(
            'TEST-round|12"|2|CFM=500.000|THROW=3.200|ASHRAE'
        ),
        active_throw_m=3.2,
        supply_count=1,
        placements=(supply,),
        return_warnings=(),
    )

    assert "Placed supply diffusers do not match the current airflow/throw operating point." in blockers



def test_return_layout_is_checked_against_current_quantity_size_and_airflow(monkeypatch):
    import room_designer
    from room_designer import ReturnPlacement, RoomDesignerDialog
    monkeypatch.setattr(room_designer, "room_layout_from_cad", lambda data: data)

    room = SimpleNamespace(
        geometry_revision=3,
        canonical_room_id="",
        diffusers=[],
        layout_validation_errors=[],
        returns=[
            ReturnPlacement(
                "R1", 1.0, 1.0, 12,
                airflow_cfm=300.0,
                canonical_room_id="",
                geometry_revision=3,
            )
        ],
        to_dict=lambda: {},
    )
    dialog = SimpleNamespace(
        room=room,
        return_spec_provider=lambda _layout: SimpleNamespace(
            quantity=1, size_in=12, cfm_each=300.0
        ),
        plan=SimpleNamespace(validate_return_positions=lambda: []),
    )

    assert RoomDesignerDialog._return_layout_validation_errors(dialog) == []


def test_return_layout_mismatch_blocks_saving_without_deleting_existing_return(monkeypatch):
    import room_designer
    from room_designer import ReturnPlacement, RoomDesignerDialog
    monkeypatch.setattr(room_designer, "room_layout_from_cad", lambda data: data)

    saved_return = ReturnPlacement(
        "R1", 1.0, 1.0, 12,
        airflow_cfm=250.0,
        canonical_room_id="",
        geometry_revision=3,
    )
    room = SimpleNamespace(
        geometry_revision=3,
        canonical_room_id="",
        diffusers=[],
        layout_validation_errors=[],
        returns=[saved_return],
        to_dict=lambda: {},
    )
    dialog = SimpleNamespace(
        room=room,
        layout_stale=False,
        layout_validation_errors=[],
        return_spec_provider=lambda _layout: SimpleNamespace(
            quantity=2, size_in=14, cfm_each=300.0
        ),
        plan=SimpleNamespace(validate_return_positions=lambda: []),
    )

    errors = RoomDesignerDialog._return_layout_validation_errors(dialog)

    assert any("Return quantity mismatch" in error for error in errors)
    assert any("size does not match" in error for error in errors)
    assert any("airflow does not match" in error for error in errors)
    assert room.returns == [saved_return]
    assert not saved_return.stale



def test_apply_gate_blocks_placed_diffusers_with_different_candidate_key():
    active_key = 'MODEL-B|12"|2'
    signature = 'MODEL-B|12"|2|CFM=500.000|THROW=3.200|ASHRAE'
    old_placement = SimpleNamespace(
        stale=False,
        throw_basis="ASHRAE_Fundamentals_2025_Ch20_Zone3_Eq4_Eq5",
        diffuser_option_key='MODEL-A|12"|2',
        diffuser_operating_point_signature=signature,
    )

    blockers = room_layout_apply_blockers(
        geometry_valid=True,
        layout_stale=False,
        validation_errors=(),
        active_spec=_spec(),
        active_option_key=active_key,
        active_operating_point_signature=signature,
        active_throw_m=3.2,
        supply_count=1,
        placements=(old_placement,),
        return_warnings=(),
    )

    assert "Placed supply diffusers do not match the currently selected diffuser candidate." in blockers


def _p4_scd12_result():
    return {
        "status": "selected",
        "quantity": 2,
        "airflow_per_diffuser_cfm": 250.0,
        "catalog_id": "al_andalosia_air_outlets_2026",
        "catalog_version": "2026",
        "candidate": {
            "model_id": "AND-GI-SCD1-SCD2",
            "family": "square_scd1_scd2_supply",
            "variant": "shared_published_performance_table",
            "neck_size": "12 x 12",
            "throw_label": "8-12-20",
            "throw_profile_points_ft": {"150.0": 8.0, "100.0": 12.0, "50.0": 20.0},
            "throw_profile_status": "owner_reviewed",
            "throw_direction_factor_ranges": {
                "1-way": {"min": 1.40, "max": 1.50},
                "2-way-opposed": {"min": 1.20, "max": 1.30},
                "2-way-corner": {"min": 1.20, "max": 1.30},
                "3-way": {"min": 1.10, "max": 1.20},
                "4-way": {"min": 1.00, "max": 1.00},
            },
            "verification_status": "visually_transcribed_pending_supplier_confirmation",
            "source_pdf": "01  SQUARE CEILLING DIFFUSER .pdf",
            "source_pdf_sha256": "63b5cc96670513237b891b0f64d6a320907e48d4f71efb4ab0a10e1fc3f5bebc",
            "source_pdf_page": 9,
            "source_printed_page": 7,
            "source_table_id": "SCD1_SCD2_SUPPLY",
            "source_row_id": "12x12_600FPM",
        },
    }


def test_p4_scd12_uses_owner_reviewed_throw_and_explicit_pattern_not_generic_kc3():
    spec = p4_room_designer_spec(
        _p4_scd12_result(), discharge_pattern="2-way-opposed"
    )
    decision = resolve_room_designer_throw(spec, mounting_height_m=2.8)

    assert spec.family_id == "square_scd1_scd2_supply"
    assert spec.throw_basis_verified is False
    assert spec.throw_profile_status == "owner_reviewed"
    assert spec.throw_t50_ft == pytest.approx(20.0 * 1.30)
    assert decision.status == "owner_reviewed_preliminary"
    assert decision.throw_m == pytest.approx(26.0 * 0.3048)
    assert decision.metadata["applied_direction_factor"] == pytest.approx(1.30)
    assert decision.metadata["approval_status"] == "PRELIMINARY"
    assert "not manufacturer-verified" in " ".join(decision.warnings)


def test_p4_scd12_requires_explicit_discharge_pattern():
    with pytest.raises(ValueError, match="explicit 1-way"):
        p4_room_designer_spec(_p4_scd12_result())


def test_unknown_square_family_does_not_default_to_four_way_kc3():
    decision = resolve_room_designer_throw(
        _spec(kind="square", size='12×12"', airflow=600.0),
        mounting_height_m=3.0,
    )
    assert decision.throw_m is None
    assert decision.status == "unsupported_family_variant"


def test_p4_scd3_without_owner_reviewed_source_points_fails_closed():
    result = {
        "status": "selected", "quantity": 1, "airflow_per_diffuser_cfm": 250.0,
        "candidate": {
            "model_id": "AND-GI-SCD3", "family": "square_scd3",
            "variant": "one_way", "neck_size": "150 x 150 mm",
            "verification_status": "visually_transcribed_pending_supplier_confirmation",
            "throw_profile_status": "not_verified",
        },
    }
    spec = p4_room_designer_spec(result)
    decision = resolve_room_designer_throw(spec, mounting_height_m=2.8)
    assert decision.throw_m is None
    assert decision.status == "unsupported_family_throw_basis"


def test_p4_scd3_two_way_requires_explicit_opposed_or_corner_direction():
    result = {
        "status": "selected", "quantity": 1, "airflow_per_diffuser_cfm": 250.0,
        "candidate": {
            "model_id": "AND-GI-SCD3", "family": "square_scd3",
            "variant": "two_way", "neck_size": "150 x 150 mm",
            "throw_profile_status": "owner_reviewed",
            "throw_profile_points_m": {"0.25": 1.62, "0.10": 4.5},
        },
    }
    with pytest.raises(ValueError, match="explicit opposed or corner"):
        p4_room_designer_spec(result)
    spec = p4_room_designer_spec(result, discharge_pattern="2-way-corner")
    assert spec.discharge_pattern == "2-way-corner"


def test_p4_scd3_uses_printed_0_25m_s_throw_without_rounding_to_50fpm():
    result = {
        "status": "selected", "quantity": 1, "airflow_per_diffuser_cfm": 250.0,
        "candidate": {
            "model_id": "AND-GI-SCD3", "family": "square_scd3",
            "variant": "one_way", "neck_size": "150 x 150 mm",
            "verification_status": "visually_transcribed_pending_supplier_confirmation",
            "throw_profile_status": "owner_reviewed",
            "throw_profile_review_basis": "owner_reviewed_printed_0.25m_s_and_0.10m_s_throw_points",
            "throw_profile_points_m": {"0.25": 1.62, "0.10": 4.5},
            "source_pdf": "01  SQUARE CEILLING DIFFUSER .pdf",
            "source_pdf_sha256": "63b5cc96670513237b891b0f64d6a320907e48d4f71efb4ab0a10e1fc3f5bebc",
            "source_pdf_page": 17, "source_printed_page": 15,
            "source_table_id": "SCD3_ONE_WAY", "source_row_id": "150x150_80M3H",
        },
    }
    spec = p4_room_designer_spec(result)
    decision = resolve_room_designer_throw(spec, mounting_height_m=2.8)
    assert decision.status == "owner_reviewed_preliminary"
    assert decision.throw_m == pytest.approx(1.62)
    assert decision.metadata["target_velocity_m_s"] == pytest.approx(0.25)
    assert decision.metadata["target_velocity_fpm"] == pytest.approx(0.25 / 0.3048 * 60.0)
    assert decision.metadata["target_velocity_fpm"] == pytest.approx(49.2125984)
    assert decision.metadata["target_velocity_fpm"] != pytest.approx(50.0)
    assert decision.metadata["approval_status"] == "PRELIMINARY"
