import pytest
from air_distribution.catalog_adapter import catalog_area_evidence, resolve_ashrae_ao
from air_distribution.geometry import JetCone3D, Room3D, calculate_3d_geometric_coverage
from air_distribution.interaction import JetMomentum, combine_jet_momentum, screen_jet_overlap
from air_distribution.jet_models import estimate_jet_spread, gaussian_velocity_profile

def test_ccd_catalog_area_is_evidence_not_ashrae_ao():
    evidence = catalog_area_evidence("CCD-12")
    assert evidence.catalog_reported_area_m2 == pytest.approx(0.038)
    assert evidence.source_page == 8
    assert not evidence.compatible_with_ashrae_ao and evidence.ashrae_ao_m2 is None

def test_4scd_ak_is_not_ashrae_ao_and_unverified_value_is_not_used():
    evidence = catalog_area_evidence("4SCD-18")
    assert evidence.area_kind == "not_available"
    assert evidence.catalog_reported_area_m2 is None
    assert not evidence.compatible_with_ashrae_ao

def test_4scd_21_ak_is_catalog_evidence_not_ashrae_ao():
    evidence = catalog_area_evidence("4SCD-21")
    assert evidence.area_kind == "catalog_ak"
    assert evidence.catalog_reported_area_m2 == pytest.approx(1.54 * 0.09290304)
    assert not evidence.compatible_with_ashrae_ao
    assert evidence.ashrae_ao_m2 is None


def test_3scd_uses_its_own_catalog_ak_not_ashrae_ao():
    evidence = catalog_area_evidence("3SCD-12")
    assert evidence.area_kind == "catalog_ak"
    assert evidence.catalog_reported_area_m2 == pytest.approx(0.50 * 0.09290304)
    assert evidence.family == "3SCD"
    assert not evidence.compatible_with_ashrae_ao
    assert evidence.ashrae_ao_m2 is None


def test_3scd_18_inch_ak_remains_unavailable_due_to_table_anomaly():
    evidence = catalog_area_evidence("3SCD-18")
    assert evidence.area_kind == "not_available"
    assert evidence.catalog_reported_area_m2 is None

def test_ao_resolution_requires_traceable_explicit_equivalence():
    evidence = catalog_area_evidence("CCD-12")
    with pytest.raises(ValueError):
        resolve_ashrae_ao(evidence, effective_outlet_area_m2=0.038,
                          equivalence_verified=False, equivalence_source=None)
    resolved = resolve_ashrae_ao(evidence, effective_outlet_area_m2=0.038,
        equivalence_verified=True, equivalence_source="Approved manufacturer definition, revision X")
    assert resolved.effective_outlet_area_m2 == pytest.approx(0.038)

def test_gaussian_profile_is_half_at_half_velocity_radius():
    result = gaussian_velocity_profile(centerline_velocity_m_s=1.0,
        radial_distance_m=0.2, half_velocity_radius_m=0.2)
    assert result.local_velocity_m_s == pytest.approx(0.5)

def test_spread_approximation_requires_explicit_angle_and_grows():
    result = estimate_jet_spread(distance_m=3.0,
        initial_half_velocity_radius_m=0.05, divergence_angle_deg=22.0)
    assert result.estimated_half_velocity_radius_m > 0.05
    assert result.verification_status == "engineering_approximation_not_product_verified"

def test_momentum_combination_cancels_opposed_equal_jets():
    result = combine_jet_momentum((
        JetMomentum(0.1, 1.2, 1.0, 0.0, 0.0),
        JetMomentum(0.1, 1.2, -1.0, 0.0, 0.0)))
    assert result.mixed_velocity_x_m_s == pytest.approx(0.0, abs=1e-12)

def test_overlap_screen():
    assert screen_jet_overlap(centerline_separation_m=0.8,
        half_width_a_m=0.5, half_width_b_m=0.4).overlap

def test_3d_geometric_coverage_is_bounded_and_directional():
    room = Room3D(4.0, 3.0, 2.5)
    jet = JetCone3D(2.0, 1.5, 2.5, 0.0, 0.0, -1.0, 25.0, 2.5)
    result = calculate_3d_geometric_coverage(room, (jet,), cells_per_axis=(16, 12, 10))
    assert 0.0 < result.coverage_fraction <= 1.0
    assert result.coverage_percent == pytest.approx(result.coverage_fraction * 100.0)
    assert result.verification_status == "3d_geometric_envelope_approximation"

def test_empty_jet_set_rejected():
    with pytest.raises(ValueError):
        calculate_3d_geometric_coverage(Room3D(1, 1, 1), ())


def test_momentum_combination_uses_mass_flow_weighting_and_vector_components():
    result = combine_jet_momentum((
        JetMomentum(0.1, 1.2, 2.0, 0.0, 0.0),
        JetMomentum(0.2, 1.0, 0.0, 1.0, 0.0),
    ))
    assert result.mass_flow_kg_s == pytest.approx(0.32)
    assert result.momentum_x_n == pytest.approx(0.24)
    assert result.momentum_y_n == pytest.approx(0.20)
    assert result.mixed_velocity_x_m_s == pytest.approx(0.75)
    assert result.mixed_velocity_y_m_s == pytest.approx(0.625)


@pytest.mark.parametrize("cells", [(2.5, 3, 4), (2, True, 4), (0, 3, 4)])
def test_3d_coverage_rejects_non_integer_or_invalid_grid(cells):
    with pytest.raises(ValueError, match="positive integers"):
        calculate_3d_geometric_coverage(
            Room3D(4.0, 3.0, 2.5),
            (JetCone3D(2.0, 1.5, 2.5, 0, 0, -1, 25, 2.5),),
            cells_per_axis=cells,
        )


def test_3d_coverage_rejects_non_finite_room_origin():
    with pytest.raises(ValueError, match="room.origin_x_m"):
        calculate_3d_geometric_coverage(
            Room3D(4.0, 3.0, 2.5, origin_x_m=float("nan")),
            (JetCone3D(2.0, 1.5, 2.5, 0, 0, -1, 25, 2.5),),
        )


def test_three_way_diffuser_screening_fails_closed_without_generic_kc3():
    from air_distribution.selection import evaluate_selected_diffuser_screening

    result = evaluate_selected_diffuser_screening(
        {"model_id": "3SCD-12", "family": "3SCD", "neck_size": "12 x 12 in"},
        airflow_per_diffuser_cfm=150.0,
        room_dimensions_m=(8.0, 6.0, 3.0),
        mounting_height_m=3.0,
    )
    assert result["status"] == "unsupported_generic_coefficient"
    assert result["area_basis"] is None
    assert "throw_zone3_m_by_terminal_velocity_fpm" not in result


def test_four_way_diffuser_screening_uses_square_neck_area_and_airflow_per_unit():
    from air_distribution.selection import evaluate_selected_diffuser_screening

    result = evaluate_selected_diffuser_screening(
        {"model_id": "4SCD-12", "family": "4SCD", "neck_size": "12 x 12 in"},
        airflow_per_diffuser_cfm=150.0,
        room_dimensions_m=(8.0, 6.0, 3.0),
        mounting_height_m=3.0,
    )
    expected_area = (12.0 * 0.0254) ** 2
    assert result["status"] == "screened"
    assert result["ao_m2"] == pytest.approx(expected_area)
    assert result["kc3"] == pytest.approx(3.8)


@pytest.mark.parametrize(
    ("airflow_cfm", "expected_status", "expected_limit"),
    [
        (1500.0, "within_transcribed_limit", 2000.0),
        (2500.0, "above_transcribed_limit", 2000.0),
    ],
)
def test_mounting_height_uses_catalog_page5_airflow_limit_as_advisory(
    airflow_cfm, expected_status, expected_limit,
):
    from air_distribution.selection import evaluate_selected_diffuser_screening

    result = evaluate_selected_diffuser_screening(
        {"model_id": "CCD-12", "family": "CCD-supply", "neck_size": "12 in diameter"},
        airflow_per_diffuser_cfm=airflow_cfm,
        quantity=1,
        room_dimensions_m=(8.0, 6.0, 3.048),
        mounting_height_m=3.048,
    )
    assert result["catalog_height_airflow_status"] == expected_status
    assert result["catalog_ceiling_height_limit"][
        "max_airflow_cfm_per_diffuser"] == pytest.approx(expected_limit)
    assert result["catalog_ceiling_height_limit"]["verification_status"] == (
        "transcribed_needs_vendor_confirmation"
    )


def test_mounting_height_outside_catalog_table_is_not_extrapolated():
    from air_distribution.selection import evaluate_selected_diffuser_screening

    result = evaluate_selected_diffuser_screening(
        {"model_id": "CCD-12", "family": "CCD-supply", "neck_size": "12 in diameter"},
        airflow_per_diffuser_cfm=500.0,
        mounting_height_m=7.0 * 0.3048,
    )
    assert result["catalog_height_airflow_status"] == "outside_catalog_height_range"


def test_ao_resolution_rejects_truthy_non_boolean_attestation():
    evidence = catalog_area_evidence("CCD-12")
    with pytest.raises(ValueError, match="boolean verification attestation"):
        resolve_ashrae_ao(
            evidence,
            effective_outlet_area_m2=0.038,
            equivalence_verified="yes",
            equivalence_source="claimed source",
        )


def test_invalid_airflow_does_not_report_within_catalog_height_limit():
    from air_distribution.selection import evaluate_selected_diffuser_screening

    result = evaluate_selected_diffuser_screening(
        {"model_id": "CCD-12", "family": "CCD-supply", "neck_size": "12 in diameter"},
        airflow_per_diffuser_cfm=float("nan"),
        mounting_height_m=10.0 * 0.3048,
    )
    assert result["status"] == "invalid_airflow"
    assert "catalog_height_airflow_status" not in result


def test_mounting_height_catalog_limit_interpolates_between_published_rows():
    from air_distribution.selection import evaluate_selected_diffuser_screening

    result = evaluate_selected_diffuser_screening(
        {"model_id": "CCD-12", "family": "CCD-supply", "neck_size": "12 in diameter"},
        airflow_per_diffuser_cfm=1300.0,
        mounting_height_m=9.0 * 0.3048,
    )
    limit = result["catalog_ceiling_height_limit"]
    assert limit["status"] == "interpolated"
    assert limit["max_airflow_cfm_per_diffuser"] == pytest.approx(1400.0)
    assert result["catalog_height_airflow_status"] == "within_transcribed_limit"


def test_updated_round_ccd_family_is_supported_by_radial_throw_screening():
    from air_distribution.selection import evaluate_selected_diffuser_screening

    result = evaluate_selected_diffuser_screening(
        {
            "model_id": "CCD-6",
            "family": "round_ccd_supply",
            "neck_size": "6 in",
            "verification_status": "transcribed_pending_review",
        },
        airflow_per_diffuser_cfm=60.0,
        room_dimensions_m=(5.0, 4.0),
    )

    assert result["status"] == "screened"
    assert result["area_basis"] == "neck"
    assert result["ao_basis"] == "neck"
    assert result["kc3"] == 1.1
    assert result["verification_status"] == "generic_standard_reference_not_product_verified"


def test_current_square_scd_catalog_families_do_not_receive_guessed_kc3():
    from air_distribution.selection import evaluate_selected_diffuser_screening

    for family, variant in (
        ("square_scd1_scd2_supply", "shared_published_performance_table"),
        ("square_scd3", "three_way"),
    ):
        result = evaluate_selected_diffuser_screening(
            {"model_id": "AND-SCD", "family": family,
             "variant": variant, "neck_size": "150 x 150 mm"},
            airflow_per_diffuser_cfm=100.0,
        )
        assert result["status"] == "unsupported_generic_coefficient"
        assert "no coefficient is inferred" in " ".join(result["warnings"])
