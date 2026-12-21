from dataclasses import replace

from diffuser_catalog_records import (
    ceiling_selection_limits,
    cfm_balance_issue,
    circular_selection_guide,
    operating_points,
    validate_operating_points,
)
from diffuser_calculator import get_catalog, performance


def test_supported_diffuser_data_normalizes_with_provenance_and_geometry():
    records = operating_points()
    assert records
    assert {record.family for record in records} == {
        "CCD-supply", "CCD-return", "4SCD", "3SCD"
    }
    assert all(record.printed_page > 0 for record in records)
    assert all(record.verification_status for record in records)
    assert all(record.face_shape and record.neck_shape for record in records)
    assert all(record.neck_velocity_fpm > 0 for record in records)
    assert all(record.airflow_cfm > 0 for record in records if record.airflow_cfm is not None)
    assert all(record.airflow_cfm is None for record in records if record.family == "CCD-return")


def test_current_vendor_tables_have_ordered_operating_points_and_explicit_audit_warnings():
    issues = validate_operating_points()
    errors = [issue for issue in issues if issue.severity == "ERROR"]
    warnings = [issue for issue in issues if issue.severity == "WARNING"]
    assert errors == []
    # Several legacy SQUARE flows were calculated from face area × velocity;
    # the new records preserve the printed total values and make differences visible.
    assert any(issue.field == "calculator_airflow_cfm" for issue in warnings)
    assert any(issue.field == "directional_flow_cfm_each" for issue in warnings)


def test_supplier_total_airflows_are_not_silently_replaced_by_legacy_calculations():
    square_9_at_300 = next(
        row for row in operating_points()
        if row.model_id == "4SCD-9"
        and row.throw_direction == "each-of-4-sides"
        and row.neck_velocity_fpm == 300
    )
    assert square_9_at_300.airflow_cfm == 168
    assert square_9_at_300.calculator_airflow_cfm == 169
    assert square_9_at_300.directional_flow_cfm_each == 42
    assert square_9_at_300.printed_page == 11


def test_directional_flow_balance_checks_total_with_declared_rounding_tolerance():
    assert cfm_balance_issue(168, (42, 42, 42, 42), tolerance_cfm=5) is None
    issue = cfm_balance_issue(160, (42, 42, 42, 42), tolerance_cfm=5)
    assert issue == "directional flow sum differs from total by 8 CFM"


def test_bad_catalog_row_is_reported_instead_of_accepted():
    row = next(
        item for item in operating_points()
        if item.model_id == "CCD-6" and item.neck_velocity_fpm == 300
    )
    issues = validate_operating_points((replace(row, total_pressure_inwg=-0.1),))
    assert any(issue.field == "total_pressure_inwg" for issue in issues)


def test_ccd_metric_selection_guide_is_separate_and_source_traced():
    guide = circular_selection_guide()
    assert len(guide) == 8
    assert guide[0].model_id == "CCD-6-SI-guide"
    assert guide[0].printed_page == 8
    assert guide[0].min_flow_m3h < guide[0].max_flow_m3h
    assert guide[0].effective_area_m2 > 0
    assert "LwA 40 dB(A)" in guide[0].notes


def test_ceiling_limits_are_source_traced_and_match_the_calculator_table():
    rows = ceiling_selection_limits()
    assert [row.ceiling_height_ft for row in rows] == [8, 10, 12, 14, 16]
    assert all(row.printed_page == 5 for row in rows)
    assert rows[0].max_airflow_cfm_per_diffuser == 800
    assert rows[-1].max_supply_delta_t_f == 30


def test_missing_square_ak_does_not_break_catalog_normalization():
    row = next(
        item for item in operating_points()
        if item.model_id == "4SCD-6" and item.throw_direction == "each-of-4-sides"
    )

    # Missing source AK remains unavailable; legacy calculator metadata is not
    # promoted into manufacturer catalog evidence.
    assert row.catalog_ak_raw_ft2 is None
    assert row.calculator_ak_ft2 == 1.13


def test_18_in_square_ak_printed_mismatch_is_exposed_as_a_warning():
    row = next(
        item for item in operating_points()
        if item.model_id == "4SCD-18" and item.throw_direction == "each-of-4-sides"
    )
    assert row.catalog_ak_raw_ft2 is None
    assert row.calculator_ak_ft2 == 1.13
    assert any(
        issue.field == "AK" and issue.severity == "WARNING"
        and "not establish a verified decimal AK" in issue.message
        for issue in validate_operating_points((row,))
    )


def test_performance_exposes_clamping_warning_beyond_catalog_range():
    diffuser = next(item for item in get_catalog("ccd") if item.neck_dia_inch == 10)
    result = performance(diffuser, diffuser.cfm[-1] * 1.1)
    assert not result.in_range
    assert result.warning is not None
    assert "outside catalog table" in result.warning
    assert "not extrapolated" in result.warning



def test_legacy_curves_use_vendor_printed_cfm_axis_like_phase4():
    from diffuser_calculator import performance

    records = operating_points()
    models = {
        model.model: model
        for family in ("ccd", "square", "square3")
        for model in get_catalog(family)
    }
    relevant = [
        row for row in records
        if row.family in {"CCD-supply", "4SCD", "3SCD"}
    ]
    assert relevant
    for row in relevant:
        model = models[row.model_id]
        result = performance(model, row.airflow_cfm)
        assert result.pt == row.total_pressure_inwg
        assert result.v_fpm == row.neck_velocity_fpm


def test_legacy_nc_interpolation_uses_worse_catalog_bracket_endpoint():
    from diffuser_calculator import performance

    model = next(item for item in get_catalog("ccd") if item.model == "CCD-6")
    midpoint = (model.cfm[0] + model.cfm[1]) / 2
    result = performance(model, midpoint)
    assert result.nc == max(20.0, model.nc[0], model.nc[1])


def test_source_pdf_hash_and_incomplete_three_way_directional_data_are_explicit():
    records = operating_points()
    assert {row.source_sha256 for row in records} == {
        "c480f40b21f2ee589adf47dd92a50c1212ec4214b8de3e284df6e978d9f41d09"
    }
    assert all(row.source_document == "diffuser.pdf" for row in records)
    assert all(not row.throw_basis_verified for row in records)
    assert all(
        row.nc_basis_verified == (row.family in {"CCD-supply", "CCD-return"})
        for row in records
    )
    assert all(
        (row.nc_numeric == 20.0 and row.nc_numeric_is_upper_bound)
        if row.nc_label == "<20"
        else not row.nc_numeric_is_upper_bound
        for row in records if row.family in {"CCD-supply", "CCD-return"}
    )
    three_way = [row for row in records if row.family == "3SCD"]
    assert three_way
    assert all(not row.throw_data_complete for row in three_way)
    assert all(
        row.directional_flow_cfm_each is not None
        if row.throw_direction == "a"
        else row.directional_flow_cfm_each is None
        for row in three_way
    )
    three_way_9_300_a = next(
        row for row in three_way
        if row.model_id == "3SCD-9" and row.neck_velocity_fpm == 300
        and row.throw_direction == "a"
    )
    assert three_way_9_300_a.directional_flow_cfm_each == 63



def test_extracted_manufacturer_source_contains_transcribed_3scd_and_nc_rows():
    from pathlib import Path

    source_path = (
        Path(__file__).resolve().parents[1]
        / "extracted" / "catalog_diffuser.txt"
    )
    source = " ".join(source_path.read_text(encoding="utf-8").split())
    source = source.replace("–", "-")
    assert "CFM each side - a 42 63 84 105 126 147 168 189" in source
    assert "NC : Noise Criteria are based on sound power level" in source
    assert "AK" in source


def test_catalog_validator_rejects_non_finite_and_malformed_numeric_values():
    row = next(item for item in operating_points()
               if item.model_id == "CCD-6" and item.neck_velocity_fpm == 300)
    for field, value in (
        ("airflow_cfm", float("nan")),
        ("neck_velocity_fpm", float("inf")),
        ("total_pressure_inwg", float("-inf")),
        ("nc_numeric", "not-a-number"),
    ):
        issues = validate_operating_points((replace(row, **{field: value}),))
        assert any(issue.field == field for issue in issues), field



def test_4scd_15_in_500_fpm_preserves_printed_159_cfm_side_anomaly():
    row = next(
        item for item in operating_points()
        if item.model_id == "4SCD-15"
        and item.neck_velocity_fpm == 500
        and item.throw_direction == "each-of-4-sides"
    )

    assert row.airflow_cfm == 780
    assert row.directional_flow_cfm_each == 159
    assert row.directional_flow_cfm_each_expected == 195
    assert row.directional_flow_balance_ok is False
    assert "159 x 4" in row.notes
    assert any(
        issue.field == "directional_flow_cfm_each"
        and issue.severity == "WARNING"
        for issue in validate_operating_points((row,))
    )


def test_phase4_rejects_4scd_point_with_unreconciled_printed_side_flow():
    from diffuser_selection.models import DiffuserSelectionRequest
    from diffuser_selection.service import _operating_point_quality_issues

    row = next(
        item for item in operating_points()
        if item.model_id == "4SCD-15"
        and item.neck_velocity_fpm == 500
        and item.throw_direction == "each-of-4-sides"
    )
    request = DiffuserSelectionRequest(
        room_id="G01",
        equipment_id="IDU-G01",
        room_airflow_cfm=780,
        equipment_airflow_cfm=780,
    )

    issues = _operating_point_quality_issues(row.__dict__, request)

    assert any("per-side airflow does not reconcile" in issue for issue in issues)



def test_legacy_performance_surfaces_same_al_andalosia_source_anomalies():
    from diffuser_calculator import ANDALOSIA_SUPPLY_4SCD, performance

    model_15 = next(item for item in ANDALOSIA_SUPPLY_4SCD if item.model == "4SCD-15")
    point_15 = performance(model_15, 780)
    assert any(
        "159" in warning and "780" in warning
        for warning in point_15.data_quality_warnings
    )

    model_18 = next(item for item in ANDALOSIA_SUPPLY_4SCD if item.model == "4SCD-18")
    point_18 = performance(model_18, 450)
    assert any(
        "printed AK 0.13 ft²" in warning and "1.13 ft²" in warning
        for warning in point_18.data_quality_warnings
    )



def test_legacy_engine_preserves_nc_less_than_20_upper_bound():
    from diffuser_calculator import ANDALOSIA_SUPPLY_CCD, performance

    model = next(
        item for item in ANDALOSIA_SUPPLY_CCD
        if any(item.operating_point_nc_upper_bounds)
    )
    index = next(
        i for i, upper_bound in enumerate(model.operating_point_nc_upper_bounds)
        if upper_bound
    )
    result = performance(model, model.cfm[index])

    assert result.nc_is_upper_bound is True
    assert result.nc_label == "<20"



def test_legacy_full_compliance_gate_rejects_nc_upper_bound_as_exact_evidence():
    from diffuser_calculator import DiffuserSelection, is_fully_compliant

    selection = DiffuserSelection(
        model="CCD-6", size_label='6"', qty=1, cfm_per_unit=400,
        neck_velocity_fpm=500, neck_area_ft2=0.196,
        throw_t50_ft=10, throw_t100_ft=20, pressure_drop_inwg=0.10,
        nc_estimated=20, spacing_max_ft=10, wall_offset_ft=2,
        adpi_ok=True, adpi_verified=True, pressure_ok=True,
        throw_data_complete=True, throw_basis_verified=True,
        nc_basis_verified=True, nc_is_upper_bound=True,
        verification_status="verified",
    )

    assert is_fully_compliant(selection, configured_nc=35) is False
