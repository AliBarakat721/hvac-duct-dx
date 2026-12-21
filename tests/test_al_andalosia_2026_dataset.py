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
    assert selection_eligible_points(dataset) == [point]


def test_missing_values_are_not_coerced_to_zero():
    dataset = _dataset()
    point = dataset["operating_points"][0]
    point.pop("airflow_value")
    assert validate_dataset(dataset, _manifest()) == []
    assert "airflow_value" not in point
