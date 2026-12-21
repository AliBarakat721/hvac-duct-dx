"""Regression tests for the imported roughness and fitting reference catalog."""
from __future__ import annotations

import sqlite3

import pytest

from duct_design.catalog import DuctCatalogRepository, seed_duct_reference_tables
from duct_design.engine import (
    DuctDesignCalculationError,
    DuctDesignOptions,
    DuctSegmentInput,
    evaluate_rectangular_duct,
)
from duct_design.extended_catalog import (
    SOURCE_SHA256,
    seed_extended_duct_reference_tables,
    validate_extended_duct_reference_tables,
)
from duct_design.fitting.models import CoefficientSource, CoefficientValidity


def _repository(path):
    with sqlite3.connect(path) as connection:
        seed_duct_reference_tables(connection)
        seed_extended_duct_reference_tables(connection)
        validate_extended_duct_reference_tables(connection)
    return DuctCatalogRepository(path)


def test_extended_catalog_seed_counts_and_source_provenance(tmp_path):
    database = tmp_path / "extended.sqlite"
    _repository(database)
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM duct_roughness").fetchone()[0] == 14
        assert connection.execute("SELECT COUNT(*) FROM duct_fitting_coefficient").fetchone()[0] == 33
        assert connection.execute(
            "SELECT COUNT(*) FROM duct_fitting_coefficient WHERE k_expression IS NOT NULL"
        ).fetchone()[0] == 2
        assert connection.execute(
            "SELECT value FROM duct_catalog_metadata WHERE key='extended_source_sha256'"
        ).fetchone()[0] == SOURCE_SHA256


def test_roughness_lookup_requires_exact_material_and_condition(tmp_path):
    repository = _repository(tmp_path / "extended.sqlite")
    smooth = repository.get_duct_roughness("Galvanized steel", "Smooth, new")
    average = repository.get_duct_roughness("Galvanized steel", "Average construction")
    aged = repository.get_duct_roughness("Galvanized steel", "Poor / aged")

    assert smooth["roughness_mm"] == pytest.approx(0.15)
    assert average["roughness_mm"] == pytest.approx(0.09)
    assert aged["roughness_mm"] == pytest.approx(0.30)
    assert repository.get_duct_roughness("Galvanized steel", "unknown") is None
    assert len(repository.list_duct_roughness()) == 14


def test_selected_material_roughness_is_used_by_rectangular_engine(tmp_path, monkeypatch):
    repository = _repository(tmp_path / "extended.sqlite")
    monkeypatch.setattr("duct_design.engine._DUCT_CATALOG", repository)
    segment = DuctSegmentInput("MAIN", 1000, 50)
    default_result = evaluate_rectangular_duct(segment, 16, 12, DuctDesignOptions())
    selected_result = evaluate_rectangular_duct(
        segment,
        16,
        12,
        DuctDesignOptions(
            roughness_material="Galvanized steel",
            roughness_condition="Poor / aged",
        ),
    )
    assert default_result.darcy_friction_factor != pytest.approx(
        selected_result.darcy_friction_factor
    )


def test_roughness_selection_rejects_partial_or_unknown_selection(tmp_path, monkeypatch):
    repository = _repository(tmp_path / "extended.sqlite")
    monkeypatch.setattr("duct_design.engine._DUCT_CATALOG", repository)
    segment = DuctSegmentInput("MAIN", 1000, 50)
    with pytest.raises(DuctDesignCalculationError, match="both a duct roughness"):
        evaluate_rectangular_duct(
            segment, 16, 12, DuctDesignOptions(roughness_material="Galvanized steel")
        )
    with pytest.raises(DuctDesignCalculationError, match="not present"):
        evaluate_rectangular_duct(
            segment,
            16,
            12,
            DuctDesignOptions(
                roughness_material="Galvanized steel",
                roughness_condition="not a real condition",
            ),
        )


def test_fitting_catalog_preserves_raw_values_and_only_exposes_safe_provisional_rows(tmp_path):
    repository = _repository(tmp_path / "extended.sqlite")
    elbow = repository.get_fitting_coefficient("CD3-1")
    assert elbow is not None
    assert elbow.k == pytest.approx(0.22)
    assert elbow.validity is CoefficientValidity.PROVISIONAL
    assert elbow.source is CoefficientSource.CATALOG_REFERENCE
    round_45 = repository.get_fitting_coefficient("CD4-1")
    assert round_45 is not None
    assert round_45.fitting_type.value == "ELBOW_45_ROUND"

    # Formula-based K and ambiguous branch/combined reference velocities are
    # preserved in the catalog, but are not exposed as scalar engine records.
    assert repository.get_fitting_coefficient("ER1-1") is None
    assert repository.get_fitting_coefficient("ER3-1") is None
    assert repository.get_fitting_coefficient("CR5-1") is None
    assert repository.get_fitting_coefficient("CR6-1") is None

    all_rows = repository.list_fitting_coefficients()
    formula = next(row for row in all_rows if row["fitting_id"] == "ER1-1")
    branch = next(row for row in all_rows if row["fitting_id"] == "CR5-1")
    assert formula["k_raw"] == "(1-A1/A2)^2"
    assert formula["k_expression"] == "(1-A1/A2)^2"
    assert branch["reference_velocity_raw"] == "Branch (Vb) or Combined (Vc) per ASHRAE"
    assert len(all_rows) == 33


def test_default_roughness_keeps_existing_09_mm_behavior(tmp_path, monkeypatch):
    repository = _repository(tmp_path / "extended.sqlite")
    monkeypatch.setattr("duct_design.engine._DUCT_CATALOG", repository)
    segment = DuctSegmentInput("MAIN", 1000, 50)
    implicit_default = evaluate_rectangular_duct(segment, 16, 12, DuctDesignOptions())
    explicit_same_default = evaluate_rectangular_duct(
        segment, 16, 12, DuctDesignOptions(roughness_mm=0.09)
    )
    assert implicit_default == explicit_same_default
