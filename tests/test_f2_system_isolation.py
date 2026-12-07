"""F2 system-isolation regressions at service and project-open boundaries."""
from __future__ import annotations

import pytest

from project_persistence import ProjectFileError, create_project_document


def _settings():
    return {
        "diffuser_application": "office_priv",
        "diffuser_type": "Circular (CCD)",
        "diffuser_max_nc": 35.0,
        "diffuser_max_dp_inwg": 0.20,
        "energy_hours_per_year": 2000,
        "energy_tariff": "0.20",
        "energy_currency": "USD",
        "diffuser_room_width_ft": 20.0,
        "diffuser_room_length_ft": 20.0,
        "diffuser_ceiling_height_ft": 10.0,
    }


def _equipment():
    return {
        "model": "DX-18",
        "catalog": "sample_catalog",
        "class_kbtu": 18.0,
        "total_btu": 18000.0,
        "sensible_btu": 15000.0,
        "cfm": 700.0,
        "esp": 0.2,
        "outdoor": 95.0,
        "fan": "High",
        "status": "Selected",
    }


def test_project_rejects_cart_reference_to_undeclared_system():
    with pytest.raises(ProjectFileError, match="not declared in systems"):
        create_project_document(
            {"SYS-B": _equipment()}, _settings(), systems=[{"system_id": "SYS-A"}]
        )


def test_project_rejects_duplicate_system_references():
    with pytest.raises(ProjectFileError, match="Duplicate system reference"):
        create_project_document(
            {}, _settings(), systems=[{"system_id": "SYS-A"}, {"name": "SYS-A"}]
        )


def test_project_accepts_cart_reference_to_declared_system():
    document = create_project_document(
        {"SYS-A": _equipment()}, _settings(), systems=[{"system_id": "SYS-A"}]
    )
    assert document["systems"] == [{"system_id": "SYS-A"}]


def test_project_rejects_engineering_room_reference_to_undeclared_system():
    with pytest.raises(ProjectFileError, match=r"room_engineering.rooms\[0\].system_id"):
        create_project_document(
            {}, _settings(), systems=[{"system_id": "SYS-A"}],
            engineering_data={
                "room_engineering": {
                    "contract": "room-engineering/v1",
                    "rooms": [{"system_id": "SYS-B"}],
                    "validation_messages": [],
                }
            },
        )
