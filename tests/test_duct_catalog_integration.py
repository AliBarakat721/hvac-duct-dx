"""Database-to-engine contract tests for the McQuay Duct reference data."""
from __future__ import annotations

import sqlite3

import pytest

from duct_design import engine
from duct_design.catalog import (
    SOURCE_SHA256,
    DuctCatalogRepository,
    seed_duct_reference_tables,
    validate_duct_reference_tables,
)


def _catalog_database(path):
    with sqlite3.connect(path) as connection:
        seed_duct_reference_tables(connection)
        validate_duct_reference_tables(connection)
    return DuctCatalogRepository(path)


def test_seeded_database_contains_only_scoped_duct_reference_data(tmp_path):
    database = tmp_path / "hvac.sqlite"
    _catalog_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM duct_air_property").fetchone()[0] == 5
        assert connection.execute("SELECT COUNT(*) FROM duct_equation_reference").fetchone()[0] == 4
        assert connection.execute("SELECT COUNT(*) FROM duct_unit_conversion").fetchone()[0] == 8
        assert connection.execute(
            "SELECT value FROM duct_catalog_metadata WHERE key='source_sha256'"
        ).fetchone()[0] == SOURCE_SHA256
        assert connection.execute(
            "SELECT COUNT(*) FROM duct_air_property WHERE source_sheet='Duct_Air'"
        ).fetchone()[0] == 5


def test_repository_returns_exact_air_state_without_assuming_pressure_basis(tmp_path):
    repository = _catalog_database(tmp_path / "hvac.sqlite")

    density, viscosity = repository.get_air_properties(20.0)
    assert density == pytest.approx(0.075 * 16.01859)
    assert viscosity == pytest.approx(0.0432 * 1.48818 / 3600.0)

    humid_density, humid_viscosity = repository.get_air_properties(
        13.0, relative_humidity_pct=97.0
    )
    assert humid_density == pytest.approx(0.0759 * 16.01859)
    assert humid_viscosity == pytest.approx(0.0428 * 1.48818 / 3600.0)

    assert repository.get_air_properties(
        20.0, absolute_pressure_kpa=90.0
    ) is None


def test_engine_uses_internal_database_air_properties_and_conversion(tmp_path, monkeypatch):
    repository = _catalog_database(tmp_path / "hvac.sqlite")
    monkeypatch.setattr(engine, "_DUCT_CATALOG", repository)

    density, viscosity = engine.air_properties(20.0, 101.325)
    assert density == pytest.approx(0.075 * 16.01859)
    assert viscosity == pytest.approx(0.0432 * 1.48818 / 3600.0)

    humid_density, _ = engine.air_properties(13.0, 101.325, 97.0)
    assert humid_density == pytest.approx(0.0759 * 16.01859)

    assert repository.get_conversion_factor("L/s per cfm") == pytest.approx(0.47195)


def test_repository_does_not_guess_humidity_or_interpolate_unknown_states(tmp_path):
    repository = _catalog_database(tmp_path / "hvac.sqlite")

    assert repository.get_air_properties(13.0) is None
    assert repository.get_air_properties(20.0, relative_humidity_pct=50.0) is None
    assert repository.get_air_properties(21.0) is None


def test_application_database_is_seeded_for_runtime_duct_design():
    repository = DuctCatalogRepository()

    conditions = repository.list_air_conditions()
    assert len(conditions) == 5
    assert repository.get_air_properties(20.0) is not None
    assert repository.get_conversion_factor("L/s per cfm") == pytest.approx(0.47195)


def test_rectangular_engine_uses_catalog_cfm_conversion(monkeypatch):
    class StubCatalog:
        def get_air_properties(self, *_args, **_kwargs):
            return 1.2, 1.8e-5

        def get_conversion_factor(self, name):
            assert name == "L/s per cfm"
            return 0.5

    monkeypatch.setattr(engine, "_DUCT_CATALOG", StubCatalog())
    segment = engine.DuctSegmentInput("MAIN", airflow_cfm=100.0, length_ft=10.0)
    result = engine.evaluate_rectangular_duct(
        segment, 10.0, 10.0, engine.DuctDesignOptions()
    )

    area_m2 = (10.0 * 0.0254) ** 2
    expected_velocity_fpm = (100.0 * 0.5 / 1000.0 / area_m2) * 196.850394
    assert result.velocity_fpm == pytest.approx(expected_velocity_fpm)
