from __future__ import annotations

from copy import deepcopy

from catalog.al_andalosia_2026 import selection_eligible_points, validate_dataset


def _manifest():
    return {
        "catalog_id": "al_andalosia_air_outlets_2026",
        "source_documents": [{
            "filename": "square.pdf",
            "sha256": "a" * 64,
            "page_count": 22,
        }],
    }


def _dataset():
    return {
        "schema_version": 1,
        "catalog_id": "al_andalosia_air_outlets_2026",
        "manufacturer": "Al-Andalosia",
        "automatic_selection_approved": False,
        "operating_points": [{
            "model_id": "AND-GI-SCD1",
            "family": "square_scd1_supply",
            "verification_status": "transcribed_pending_review",
            "airflow_value": 300,
            "airflow_unit": "CFM",
            "pressure_value": 0.08,
            "pressure_unit": "in.wg",
            "pressure_basis": "total_pressure",
            "source": {
                "pdf_filename": "square.pdf",
                "pdf_sha256": "a" * 64,
                "pdf_page": 9,
                "table_id": "SCD1_SUPPLY",
                "row_id": "6x6_300fpm",
            },
        }],
    }


def test_valid_source_row_passes_and_is_not_automatically_selectable():
    dataset = _dataset()
    assert validate_dataset(dataset, _manifest()) == []
    assert selection_eligible_points(dataset) == []


def test_source_hash_mismatch_is_blocking():
    dataset = _dataset()
    dataset["operating_points"][0]["source"]["pdf_sha256"] = "b" * 64
    assert any("SHA-256 mismatch" in issue
               for issue in validate_dataset(dataset, _manifest()))


def test_source_page_must_be_within_pdf_page_count():
    dataset = _dataset()
    dataset["operating_points"][0]["source"]["pdf_page"] = 23
    assert any("outside source document" in issue
               for issue in validate_dataset(dataset, _manifest()))


def test_source_row_identity_must_be_unique():
    dataset = _dataset()
    dataset["operating_points"].append(deepcopy(dataset["operating_points"][0]))
    assert any("duplicate source row" in issue
               for issue in validate_dataset(dataset, _manifest()))


def test_pressure_basis_is_mandatory_and_not_interchangeable():
    dataset = _dataset()
    dataset["operating_points"][0]["pressure_basis"] = "return_static"
    assert any("pressure_basis is missing or invalid" in issue
               for issue in validate_dataset(dataset, _manifest()))


def test_sound_power_is_not_accepted_as_nc():
    dataset = _dataset()
    point = dataset["operating_points"][0]
    point["sound_value"] = 34
    point["sound_metric"] = "NC"
    assert any("NC must remain a label/string" in issue
               for issue in validate_dataset(dataset, _manifest()))
    point["sound_value"] = "<15"
    assert not any("sound_value" in issue
                   for issue in validate_dataset(dataset, _manifest()))


def test_throw_requires_terminal_velocity():
    dataset = _dataset()
    point = dataset["operating_points"][0]
    point["throw_min"] = 2.0
    point["throw_max"] = 4.0
    point["throw_unit"] = "m"
    assert any("throw_terminal_velocity_value is required" in issue
               for issue in validate_dataset(dataset, _manifest()))


def test_An_AK_and_Aeff_are_independently_validated():
    dataset = _dataset()
    point = dataset["operating_points"][0]
    point["neck_area_an_value"] = 0.25
    point["area_factor_ak_value"] = 0.146
    point["effective_area_value"] = 0.13
    assert validate_dataset(dataset, _manifest()) == []


def test_only_explicitly_approved_records_can_be_returned():
    dataset = _dataset()
    point = dataset["operating_points"][0]
    dataset["automatic_selection_approved"] = True
    point["verification_status"] = "supplier_verified"
    point["family_engine_approved"] = True
    point["automatic_selection_approved"] = True
    assert selection_eligible_points(dataset) == [point]


def test_missing_values_are_not_coerced_to_zero():
    dataset = _dataset()
    point = dataset["operating_points"][0]
    point.pop("airflow_value")
    assert validate_dataset(dataset, _manifest()) == []
    assert "airflow_value" not in point


def test_al_andalosia_adapter_preserves_2026_family_fields_as_extensions():
    from catalog.adapters.al_andalosia import AlAndalosiaAdapter
    from catalog.adapters.base import AdapterContext

    adapter = AlAndalosiaAdapter()
    row = {
        "model": "AND-GI-SCD3",
        "category": "diffuser",
        "family": "square_scd3",
        "variant": "one_way",
        "neck_area_an": 0.25,
        "area_factor_ak": 0.146,
        "pressure_value": 18.0,
        "pressure_unit": "Pa",
        "pressure_basis": "pressure_loss",
        "throw_min": 2.1,
        "throw_max": 4.8,
        "throw_unit": "m",
        "throw_terminal_velocity": 0.25,
        "throw_terminal_velocity_unit": "m/s",
        "sound_value": 34.0,
        "sound_metric": "sound_power_dBA",
        "sound_basis": "sound_power",
        "source_pdf_sha256": "a" * 64,
        "pdf_page": 17,
        "printed_page": 15,
        "table_id": "SCD3_ONE_WAY",
        "source_row_id": "300x300_450m3h",
    }
    mapping = adapter.default_mapping(row.keys())
    context = AdapterContext(
        catalog_id="al_andalosia_air_outlets_2026",
        catalog_name="Al-Andalosia 2026",
        catalog_version="2026-12-21",
        source_document="01  SQUARE CEILLING DIFFUSER .pdf",
    )
    record = adapter.build_record(row, mapping, context, row_number=2)

    assert record.extensions["al_andalosia:neck_area_an"] == 0.25
    assert record.extensions["al_andalosia:area_factor_ak"] == 0.146
    assert record.extensions["al_andalosia:pressure_basis"] == "pressure_loss"
    assert record.extensions["al_andalosia:sound_metric"] == "sound_power_dBA"
    assert record.extensions["al_andalosia:throw_terminal_velocity"] == 0.25
    assert record.values["source_page"] == 15
    assert adapter.validate(record) == []


def test_packaged_2026_catalog_manifest_is_complete_and_valid():
    from catalog.al_andalosia_2026 import (
        load_packaged_catalog,
        validate_packaged_catalog,
    )

    dataset, manifest = load_packaged_catalog()
    assert manifest["source_archive"]["pdf_count"] == 34
    assert len(manifest["source_documents"]) == 34
    assert all(len(item["sha256"]) == 64 for item in manifest["source_documents"])
    assert validate_packaged_catalog() == []
    assert dataset["automatic_selection_approved"] is False


def test_2026_adapter_path_is_separate_from_legacy_catalog_rows():
    from catalog.adapters.al_andalosia import AlAndalosiaAdapter
    from catalog.adapters.base import AdapterContext

    adapter = AlAndalosiaAdapter()
    context = AdapterContext(
        catalog_id="al_andalosia_air_outlets_2026",
        catalog_name="Al-Andalosia 2026",
        catalog_version="2026-12-21",
        source_document="2026 bundle",
    )

    new_records = adapter.canonical_2026_records(context)
    assert len(new_records) == 630
    assert len(adapter.catalog_rows()) == 348  # legacy source remains available
    assert new_records[0].extensions["al_andalosia:size_label"] == "6 x 6"
    assert new_records[0].extensions["al_andalosia:throw_label"] == "3-4-8"
    assert new_records[0].extensions["al_andalosia:sound_value"] == "<15"


def test_legacy_return_points_keep_signed_static_pressure_in_adapter_extensions():
    from catalog.adapters.al_andalosia import AlAndalosiaAdapter
    from catalog.adapters.base import AdapterContext

    adapter = AlAndalosiaAdapter()
    context = AdapterContext(
        catalog_id="al_andalosia_diffusers",
        catalog_name="Al-Andalosia legacy diffuser catalog",
        catalog_version="legacy",
        source_document="diffuser_catalog_records.py",
    )
    records = adapter.canonical_records(context)
    returned = next(
        record for record in records
        if record.extensions.get("al_andalosia:family") == "CCD-return"
    )

    assert returned.extensions["al_andalosia:pressure_basis"] == "static_pressure"
    assert returned.extensions["al_andalosia:pressure_value"] < 0
    assert returned.extensions["al_andalosia:static_pressure_basis_verified"] is False


def test_square_scd1_scd2_supply_pages_7_to_12_preserve_all_transcribed_rows():
    from catalog.al_andalosia_2026 import (
        load_packaged_catalog,
        selection_eligible_points,
        validate_dataset,
    )

    dataset, manifest = load_packaged_catalog()
    points = [
        point for point in dataset["operating_points"]
        if point["family"] == "square_scd1_scd2_supply"
    ]
    assert len(points) == 252
    assert validate_dataset(dataset, manifest) == []
    assert selection_eligible_points(dataset) == []
    # The original page 7 remains intact; pages 8-12 add 207 rows.
    assert sum(point["source"]["pdf_page"] == 9 for point in points) == 45
    assert sum(point["source"]["pdf_page"] in {10, 11, 12, 13, 14} for point in points) == 207
    assert {point["source"]["pdf_page"] for point in points} == {9, 10, 11, 12, 13, 14}
    assert {point["source"]["printed_page"] for point in points} == {7, 8, 9, 10, 11, 12}
    assert {point["neck_velocity_value"] for point in points} == {
        200, 250, 300, 350, 400, 500, 600, 700, 800
    }
    assert all(point["sound_metric"] == "NC" for point in points)
    assert all(isinstance(point["sound_value"], str) for point in points)
    assert all("throw_min" not in point and "throw_max" not in point for point in points)


def test_round_ccd_page_6_transcription_and_legacy_differences_are_explicit():
    from diffuser_catalog_records import operating_points as legacy_points
    from catalog.al_andalosia_2026 import load_packaged_catalog, validate_dataset

    dataset, manifest = load_packaged_catalog()
    round_points = [
        point for point in dataset["operating_points"]
        if point["family"] == "round_ccd_supply"
    ]
    assert len(round_points) == 90
    assert validate_dataset(dataset, manifest) == []

    current = next(
        point for point in round_points
        if point["model_id"] == "CCD-6" and point["neck_velocity_value"] == 800
    )
    legacy = next(
        point for point in legacy_points()
        if point.model_id == "CCD-6" and point.neck_velocity_fpm == 800
    )
    assert current["sound_value"] == "30"
    assert legacy.nc_label == "25"  # retained as a regression discrepancy

    current_18 = next(
        point for point in round_points
        if point["model_id"] == "CCD-18" and point["neck_velocity_value"] == 300
    )
    legacy_18 = next(
        point for point in legacy_points()
        if point.model_id == "CCD-18" and point.neck_velocity_fpm == 300
    )
    assert current_18["pressure_value"] == 0.05
    assert legacy_18.total_pressure_inwg == 0.033

    anomalous = next(
        point for point in round_points
        if point["model_id"] == "CCD-18" and point["neck_velocity_value"] == 700
    )
    assert anomalous["throw_label"] == "14-12"
    assert "throw_min" not in anomalous
    assert anomalous["throw_definition_status"] == "source_anomaly_manual_review"


def test_scd3_one_way_uses_two_explicit_throw_terminal_velocities_and_sound_power():
    from catalog.al_andalosia_2026 import load_packaged_catalog, validate_dataset

    dataset, manifest = load_packaged_catalog()
    points = [
        point for point in dataset["operating_points"]
        if point["family"] == "square_scd3" and point["variant"] == "one_way"
    ]
    assert len(points) == 40
    assert validate_dataset(dataset, manifest) == []
    first = points[0]
    assert first["airflow_unit"] == "m3/h"
    assert first["pressure_unit"] == "Pa"
    assert first["pressure_basis"] == "pressure_loss"
    assert first["throw_points"] == [
        {
            "terminal_velocity_value": 0.25,
            "terminal_velocity_unit": "m/s",
            "distance_value": 1.62,
            "distance_unit": "m",
        },
        {
            "terminal_velocity_value": 0.10,
            "terminal_velocity_unit": "m/s",
            "distance_value": 4.50,
            "distance_unit": "m",
        },
    ]
    assert first["sound_metric"] == "sound_power_dBA"
    assert first["sound_basis"] == "sound_power"
    assert first["sound_value"] == "<20"
    assert "nc_level" not in first


def test_scd3_two_way_and_three_way_tables_are_separate_variants():
    from catalog.al_andalosia_2026 import load_packaged_catalog, validate_dataset

    dataset, manifest = load_packaged_catalog()
    two_way = [
        point for point in dataset["operating_points"]
        if point["family"] == "square_scd3" and point["variant"] == "two_way"
    ]
    three_way = [
        point for point in dataset["operating_points"]
        if point["family"] == "square_scd3" and point["variant"] == "three_way"
    ]
    assert len(two_way) == 40
    assert len(three_way) == 40
    assert validate_dataset(dataset, manifest) == []
    assert {point["source"]["pdf_page"] for point in two_way} == {18}
    assert {point["source"]["pdf_page"] for point in three_way} == {19}
    assert all(point["sound_metric"] == "sound_power_dBA" for point in two_way + three_way)
    assert all(point["sound_basis"] == "sound_power" for point in two_way + three_way)

    anomaly = next(
        point for point in three_way
        if point["size_label"] == "200 x 200 mm" and point["airflow_value"] == 260
    )
    assert anomaly["sound_value"] == 37
    assert "non-monotonic" in anomaly["notes"]


def test_archive_verifier_checks_archive_pdf_hash_size_and_page_count(tmp_path):
    import hashlib
    import zipfile

    import fitz

    from scripts.verify_al_andalosia_2026_archive import verify_archive

    document = fitz.open()
    document.new_page()
    pdf_bytes = document.tobytes()
    document.close()

    archive_path = tmp_path / "source.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("vendor/square.pdf", pdf_bytes)

    manifest = {
        "source_archive": {"sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest()},
        "source_documents": [{
            "filename": "square.pdf",
            "sha256": hashlib.sha256(pdf_bytes).hexdigest(),
            "size_bytes": len(pdf_bytes),
            "page_count": 1,
        }],
    }
    assert verify_archive(archive_path, manifest) == []

    manifest["source_documents"][0]["sha256"] = "0" * 64
    assert any("SHA-256 mismatch" in error for error in verify_archive(archive_path, manifest))


def test_signed_return_static_pressure_requires_explicit_negative_gauge_convention():
    dataset = _dataset()
    point = dataset["operating_points"][0]
    point["pressure_value"] = -0.06
    point["pressure_basis"] = "static_pressure"
    point["pressure_sign_convention"] = "negative_gauge_magnitude"
    assert validate_dataset(dataset, _manifest()) == []

    point["pressure_sign_convention"] = None
    assert any(
        "negative_gauge_magnitude" in issue
        for issue in validate_dataset(dataset, _manifest())
    )


def test_2026_catalog_is_registered_pending_but_disabled_for_selection():
    import sqlite3

    from catalog.existing import bootstrap_registry
    from catalog.registry import (
        STATUS_PENDING,
        VALIDATION_VALID,
        CatalogRegistry,
    )

    connection = sqlite3.connect(":memory:")
    registry = bootstrap_registry(
        connection,
        CatalogRegistry(),
        include_diffusers=False,
    )
    entry = registry.get("al_andalosia_air_outlets_2026")

    assert entry.enabled is False
    assert entry.import_status == STATUS_PENDING
    assert entry.validation_status == VALIDATION_VALID  # structural validation only
    assert entry.record_count == 630  # packaged source records, not SQLite rows
    assert entry.metadata["stored_in_database"] is False
    assert entry.metadata["source_operating_point_count"] == 630
    assert entry.metadata["automatic_selection_approved"] is False
    assert entry.metadata["source_data_user_reviewed"] is False
    assert entry.metadata["source_data_user_reviewed_record_count"] == 540
    assert entry.metadata["source_data_user_reviewed_families"] == [
        "square_scd1_scd2_supply", "square_scd3", "square_scd1_scd2_return",
    ]
    assert entry.metadata["source_data_review_pending_families"] == ["round_ccd_supply"]
    assert entry.metadata["engineering_selection_approved"] is False
    assert entry.metadata["source_operating_point_count"] == entry.record_count
    assert entry not in registry.list(enabled=True)


def test_square_scd1_scd2_return_tables_preserve_signed_static_pressure():
    from catalog.al_andalosia_2026 import load_packaged_catalog, validate_dataset

    dataset, manifest = load_packaged_catalog()
    points = [
        point for point in dataset["operating_points"]
        if point["family"] == "square_scd1_scd2_return"
    ]
    assert len(points) == 168
    assert validate_dataset(dataset, manifest) == []
    assert {point["source"]["pdf_page"] for point in points} == {15, 16}
    assert {point["source"]["printed_page"] for point in points} == {13, 14}
    assert all(point["pressure_basis"] == "static_pressure" for point in points)
    assert all(point["pressure_value"] < 0 for point in points)
    assert all(
        point["pressure_sign_convention"] == "negative_gauge_magnitude"
        for point in points
    )
    assert all(point["sound_metric"] == "NC" for point in points)
    assert all(point["sound_basis"] == "10dB_room_attenuation" for point in points)
    assert all("throw_min" not in point and "throw_points" not in point for point in points)

    source_anomaly = next(
        point for point in points
        if point["size_label"] == "9 x 9" and point["neck_velocity_value"] == 300
    )
    assert source_anomaly["pressure_value"] == -0.060
    assert "source anomaly" in source_anomaly["notes"].lower()


def test_round_legacy_comparison_reports_known_nc_pressure_and_throw_deltas():
    from catalog.al_andalosia_2026 import (
        compare_round_ccd_with_legacy,
        load_packaged_catalog,
    )

    dataset, _ = load_packaged_catalog()
    differences = compare_round_ccd_with_legacy(dataset)

    assert any(
        item["model_id"] == "CCD-6"
        and item["neck_velocity"] == 800
        and item["field"] == "nc_label"
        and item["source_value"] == "30"
        and item["legacy_value"] == "25"
        for item in differences
    )
    assert any(
        item["model_id"] == "CCD-18"
        and item["neck_velocity"] == 300
        and item["field"] == "total_pressure_drop_inwg"
        and item["source_value"] == 0.05
        and item["legacy_value"] == 0.033
        for item in differences
    )
    assert any(
        item["model_id"] == "CCD-18"
        and item["neck_velocity"] == 700
        and item["field"] == "throw_label_unparsed"
        and item["source_value"] == "14-12"
        for item in differences
    )



def test_round_ccd_inverted_throw_label_is_reported_raw_without_normalization():
    from copy import deepcopy

    from catalog.al_andalosia_2026 import (
        compare_round_ccd_with_legacy,
        load_packaged_catalog,
    )

    dataset, _ = load_packaged_catalog()
    source_point = next(
        point for point in dataset["operating_points"]
        if point["family"] == "round_ccd_supply"
        and point["model_id"] == "CCD-18"
        and point["neck_velocity_value"] == 700
    )
    original_label = source_point["throw_label"]
    original_source = deepcopy(source_point["source"])

    differences = compare_round_ccd_with_legacy(dataset)
    throw_deltas = [
        item for item in differences
        if item["model_id"] == "CCD-18"
        and item["neck_velocity"] == 700
        and item["field"] == "throw_label_unparsed"
    ]

    assert len(throw_deltas) == 1
    assert throw_deltas[0]["source_value"] == "14-12"
    assert throw_deltas[0]["source"]["pdf_page"] == 8
    assert source_point["throw_label"] == original_label == "14-12"
    assert source_point["source"] == original_source
    assert "throw_min" not in source_point
    assert "throw_max" not in source_point


def test_throw_points_reject_non_finite_and_boolean_physics_values():
    from catalog.al_andalosia_2026 import validate_dataset

    invalid_values = (float("nan"), float("inf"), float("-inf"), True)
    for invalid in invalid_values:
        dataset = _dataset()
        point = dataset["operating_points"][0]
        point["throw_points"] = [{
            "distance_value": invalid,
            "distance_unit": "m",
            "terminal_velocity_value": 0.25,
            "terminal_velocity_unit": "m/s",
        }]
        issues = validate_dataset(dataset, _manifest())
        assert any("distance_value must be a finite positive number" in issue for issue in issues)

        point["throw_points"][0]["distance_value"] = 2.0
        point["throw_points"][0]["terminal_velocity_value"] = invalid
        issues = validate_dataset(dataset, _manifest())
        assert any(
            "terminal_velocity_value must be a finite positive number" in issue
            for issue in issues
        )



def test_boolean_values_are_rejected_from_all_numeric_source_fields():
    from catalog.al_andalosia_2026 import validate_dataset

    numeric_fields = (
        "airflow_value", "neck_velocity_value", "pressure_value",
        "velocity_pressure_value", "throw_min", "throw_max",
        "an_value", "ak_value", "neck_area_an_value",
        "area_factor_ak_value", "effective_area_value",
        "throw_terminal_velocity_value",
    )
    for field in numeric_fields:
        dataset = _dataset()
        point = dataset["operating_points"][0]
        point[field] = True
        issues = validate_dataset(dataset, _manifest())
        assert any(f"{field} must" in issue for issue in issues), (field, issues)


def test_boolean_values_are_rejected_for_schema_and_source_page_counts():
    from catalog.al_andalosia_2026 import validate_dataset

    dataset = _dataset()
    dataset["schema_version"] = True
    assert any("schema_version must be 1" in issue
               for issue in validate_dataset(dataset, _manifest()))

    dataset = _dataset()
    manifest = _manifest()
    manifest["source_documents"][0]["page_count"] = True
    assert any("page_count must be a positive integer" in issue
               for issue in validate_dataset(dataset, manifest))

    dataset = _dataset()
    dataset["operating_points"][0]["source"]["pdf_page"] = True
    assert any("pdf_page is outside source document" in issue
               for issue in validate_dataset(dataset, _manifest()))


def test_boolean_sound_values_are_not_accepted_as_numeric_sound_power():
    from catalog.al_andalosia_2026 import validate_dataset

    dataset = _dataset()
    point = dataset["operating_points"][0]
    point["sound_value"] = True
    point["sound_metric"] = "sound_power_dBA"
    point["sound_basis"] = "sound_power"
    assert any("sound_value must be numeric" in issue
               for issue in validate_dataset(dataset, _manifest()))




def test_round_ccd_source_table_has_90_points_and_four_corrected_cells():
    from catalog.al_andalosia_2026 import load_packaged_catalog, validate_dataset, selection_eligible_points
    dataset, manifest = load_packaged_catalog()
    points = [p for p in dataset["operating_points"] if p["family"] == "round_ccd_supply"]
    assert len(points) == 90
    assert validate_dataset(dataset, manifest) == []
    assert selection_eligible_points(dataset) == []
    assert {p["size_label"] for p in points} == {f"{n} in" for n in (6,8,10,12,14,16,18,20,24)}
    assert {p["neck_velocity_value"] for p in points} == {300,400,500,600,700,800,1000,1200,1400,1600}
    assert all(p["verification_status"] == "transcribed_pending_review" for p in points)
    assert all(p["automatic_selection_approved"] is False for p in points)
    assert all(p["source"]["pdf_filename"] == "02  ROUND CEILLING DIFFUSER.pdf" for p in points)
    assert all(p["source"]["pdf_sha256"] == "fba78a08567c50472b0061d389567e2bc50b069d681f46f65663f31bb2e5aaf4" for p in points)
    assert next(p for p in points if p["size_label"] == "8 in" and p["neck_velocity_value"] == 1400)["sound_value"] == "47"
    assert next(p for p in points if p["size_label"] == "14 in" and p["neck_velocity_value"] == 1200)["throw_label"] == "19-27"
    assert next(p for p in points if p["size_label"] == "18 in" and p["neck_velocity_value"] == 1200)["sound_value"] == "51"
    assert next(p for p in points if p["size_label"] == "24 in" and p["neck_velocity_value"] == 1000)["airflow_value"] == 3130
    anomaly = next(p for p in points if p["size_label"] == "18 in" and p["neck_velocity_value"] == 700)
    assert anomaly["throw_label"] == "14-12"
    assert anomaly["raw_values"]["Throw (ft)"] == "14-12"
    pressure = next(p for p in points if p["size_label"] == "14 in" and p["neck_velocity_value"] == 300)
    assert pressure["raw_values"]["Total pressure drop (in.wg)"] == ".034"
    assert pressure["pressure_value"] == 0.034
    flow = next(p for p in points if p["size_label"] == "12 in" and p["neck_velocity_value"] == 300)
    assert flow["airflow_value"] == 225
    assert flow["an_value"] * flow["neck_velocity_value"] == 235.5
    assert manifest["alternate_source_fingerprints"][0]["sha256"] == "3cb402a1b9c7cf8405ef7d78809117865c3bb83b0f5de79ebefc425da7311749"

def test_square_source_anomalies_are_preserved_and_not_silently_corrected():
    from catalog.al_andalosia_2026 import load_packaged_catalog
    dataset, _ = load_packaged_catalog()
    points = dataset["operating_points"]

    def find(family, size, velocity):
        return next(p for p in points if p["family"] == family
                    and p["size_label"] == size
                    and p["neck_velocity_value"] == velocity)

    for size, expected in (("21 x 21", 0.036), ("24 x 24", 0.038)):
        before = find("square_scd1_scd2_supply", size, 500)
        after = find("square_scd1_scd2_supply", size, 600)
        assert before["pressure_value"] == 0.095
        assert after["pressure_value"] == expected
        assert after["raw_values"]["Pt"] == str(expected)

    ret300 = find("square_scd1_scd2_return", "9 x 9", 300)
    ret400 = find("square_scd1_scd2_return", "9 x 9", 400)
    assert ret300["raw_values"]["Ps (in.wg)"] == "0.060"
    assert ret300["pressure_value"] == -0.060
    assert ret400["raw_values"]["Ps (in.wg)"] == "0.103"
    assert ret400["pressure_value"] == -0.103

    three_way = [
        p for p in points if p["family"] == "square_scd3"
        and p["variant"] == "three_way" and p["size_label"] == "200 x 200 mm"
    ]
    by_flow = sorted(three_way, key=lambda p: p["airflow_value"])
    left = next(p for p in by_flow if p["airflow_value"] == 260)
    right = next(p for p in by_flow if p["airflow_value"] == 310)
    assert left["sound_value"] == 37
    assert right["sound_value"] == 28
    assert left["sound_metric"] == right["sound_metric"] == "sound_power_dBA"


def test_user_reviewed_square_round_anomaly_assessments_are_separate_from_source_values():
    from catalog.al_andalosia_2026 import load_packaged_catalog

    dataset, _ = load_packaged_catalog()
    points = dataset["operating_points"]

    for size, expected in (("21 x 21", 0.137), ("24 x 24", 0.138)):
        point = next(p for p in points if p["family"] == "square_scd1_scd2_supply"
                     and p["size_label"] == size and p["neck_velocity_value"] == 600)
        assert point["raw_values"]["Pt"] in {"0.036", "0.038"}
        assert point["pressure_value"] in {0.036, 0.038}
        assert point["engineering_assessment"]["expected_value_inwg"] == expected
        assert point["automatic_selection_approved"] is False

    for velocity, raw, signed in ((300, "0.060", -0.060), (400, "0.103", -0.103)):
        point = next(p for p in points if p["family"] == "square_scd1_scd2_return"
                     and p["size_label"] == "9 x 9" and p["neck_velocity_value"] == velocity)
        assert point["raw_values"]["Ps (in.wg)"] == raw
        assert point["pressure_value"] == signed
        assert point["verification_status"] == "transcribed_pending_review"
        assert point["automatic_selection_approved"] is False

    round_flow = next(p for p in points if p["family"] == "round_ccd_supply"
                      and p["size_label"] == "12 in" and p["neck_velocity_value"] == 300)
    assert round_flow["raw_values"]["Airflow (CFM)"] == "225"
    assert round_flow["engineering_assessment"]["expected_value_cfm"] == 235.6
    assert round_flow["automatic_selection_approved"] is False


def test_selection_eligibility_requires_point_approval_and_no_diagnostics():
    dataset = _dataset()
    point = dataset["operating_points"][0]
    dataset["automatic_selection_approved"] = True
    point["verification_status"] = "supplier_verified"
    point["family_engine_approved"] = True
    point["automatic_selection_approved"] = False
    assert selection_eligible_points(dataset) == []

    point["automatic_selection_approved"] = True
    point["engineering_diagnostics"] = [{
        "parameter_name": "Pt", "printed_raw_value": "0.036",
        "expected_engineering_value": 0.137,
        "derivation_method": "Quadratic diagnostic",
        "confidence_level": "HIGH (95%)",
        "is_published_by_manufacturer": False,
        "anomaly_classification": "PUBLISHER_PRINTING_TYPO",
        "notes": "Diagnostic only",
    }]
    assert selection_eligible_points(dataset) == []


def test_engineering_diagnostic_schema_rejects_manufacturer_published_estimates():
    dataset = _dataset()
    point = dataset["operating_points"][0]
    point["engineering_diagnostics"] = [{
        "parameter_name": "Pt", "printed_raw_value": "0.036",
        "expected_engineering_value": 0.137,
        "derivation_method": "Quadratic diagnostic",
        "confidence_level": "HIGH (95%)",
        "is_published_by_manufacturer": True,
        "anomaly_classification": "PUBLISHER_PRINTING_TYPO",
        "notes": "Diagnostic only",
    }]
    assert any("is_published_by_manufacturer must be false" in issue
               for issue in validate_dataset(dataset, _manifest()))


def test_round_throw_hypothesis_remains_text_not_numeric_engineering_value():
    from catalog.al_andalosia_2026 import load_packaged_catalog

    dataset, manifest = load_packaged_catalog()
    point = next(
        p for p in dataset["operating_points"]
        if p["family"] == "round_ccd_supply"
        and p["size_label"] == "18 in"
        and p["neck_velocity_value"] == 700
    )
    diagnostic = point["engineering_diagnostics"][0]
    assert point["raw_values"]["Throw (ft)"] == "14-12"
    assert diagnostic["printed_raw_value"] == "14-12"
    assert diagnostic["expected_engineering_value"] is None
    assert diagnostic["expected_engineering_str"] == "14-21"
    assert validate_dataset(dataset, manifest) == []


def test_diagnostic_validator_rejects_text_hypothesis_in_numeric_field():
    dataset = _dataset()
    point = dataset["operating_points"][0]
    point["engineering_diagnostics"] = [{
        "parameter_name": "Throw",
        "printed_raw_value": "14-12",
        "expected_engineering_value": "14-21",
        "derivation_method": "Trend hypothesis only",
        "confidence_level": "MEDIUM (85%)",
        "is_published_by_manufacturer": False,
        "anomaly_classification": "POSSIBLE_SOURCE_LABEL_TYPO",
        "notes": "Textual hypothesis must not be stored in numeric field.",
    }]
    assert any(
        "expected_engineering_value must be finite numeric or null" in issue
        for issue in validate_dataset(dataset, _manifest())
    )



def test_throw_diagnostic_requires_text_only_hypothesis():
    dataset = _dataset()
    point = dataset["operating_points"][0]
    point["engineering_diagnostics"] = [{
        "parameter_name": "Throw",
        "printed_raw_value": "14-12",
        "expected_engineering_value": None,
        "expected_engineering_str": "14-21",
        "derivation_method": "Trend hypothesis only",
        "confidence_level": "MEDIUM (85%)",
        "is_published_by_manufacturer": False,
        "anomaly_classification": "POSSIBLE_SOURCE_LABEL_TYPO",
        "notes": "Text range hypothesis only.",
    }]
    assert validate_dataset(dataset, _manifest()) == []

    point["engineering_diagnostics"][0]["expected_engineering_value"] = 14.21
    assert any(
        "Throw/range hypotheses must keep expected_engineering_value null" in issue
        for issue in validate_dataset(dataset, _manifest())
    )


def test_scalar_diagnostic_rejects_text_hypothesis_field():
    dataset = _dataset()
    point = dataset["operating_points"][0]
    point["engineering_diagnostics"] = [{
        "parameter_name": "Pt",
        "printed_raw_value": "0.036",
        "expected_engineering_value": 0.137,
        "expected_engineering_str": "0.137",
        "derivation_method": "Quadratic diagnostic",
        "confidence_level": "HIGH (95%)",
        "is_published_by_manufacturer": False,
        "anomaly_classification": "PUBLISHER_PRINTING_TYPO",
        "notes": "Scalar estimate must remain numeric.",
    }]
    assert any(
        "expected_engineering_value and expected_engineering_str are mutually exclusive" in issue
        for issue in validate_dataset(dataset, _manifest())
    )
    assert any(
        "scalar engineering diagnostics must use expected_engineering_value" in issue
        for issue in validate_dataset(dataset, _manifest())
    )
