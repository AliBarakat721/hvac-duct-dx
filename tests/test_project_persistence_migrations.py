import json

import pytest

import project_persistence
from project_persistence import (
    PROJECT_SCHEMA_VERSION,
    ProjectFileError,
    create_project_document,
    load_project,
    restore_project_relationships,
    restore_selections,
    save_project,
)
from integration.project_relationships import (
    ProjectRelationship,
    ProjectRelationshipRegistry,
    RelationshipType,
)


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


@pytest.mark.parametrize(
    "source_version, expected_migrations",
    [
        (5, [
            {"from": 5, "to": 6}, {"from": 6, "to": 7},
            {"from": 7, "to": 8}, {"from": 8, "to": 9},
        ]),
        (6, [
            {"from": 6, "to": 7}, {"from": 7, "to": 8},
            {"from": 8, "to": 9},
        ]),
        (7, [{"from": 7, "to": 8}, {"from": 8, "to": 9}]),
        (8, [{"from": 8, "to": 9}]),
    ],
)
def test_load_project_migrates_legacy_schema_and_preserves_engineering_data(
    tmp_path, source_version, expected_migrations
):
    document = create_project_document(
        {},
        _settings(),
        systems=[{"system_id": "SYS-1"}],
        project_name="Legacy",
        engineering_data={"cad": {"manual": ["H1"]}},
    )
    document["schema_version"] = source_version
    if source_version < 9:
        document["selection_inputs"].pop("esp_source", None)
        document["selection_inputs"].pop("esp_source_kind", None)
    if source_version <= 6:
        document.pop("selections", None)
    else:
        document.setdefault("selections", [])
    path = tmp_path / f"legacy-v{source_version}.ductdx"
    path.write_text(json.dumps(document), encoding="utf-8")

    loaded = load_project(path)

    assert loaded["schema_version"] == PROJECT_SCHEMA_VERSION
    assert loaded["selections"] == []
    assert loaded["metadata"]["schema_migrations"] == expected_migrations
    assert loaded["systems"] == [{"system_id": "SYS-1"}]
    assert loaded["engineering_data"] == {
        "cad": {"manual": ["H1"]},
        "unified_room_registry": {"contract": "project-room-registry/v1", "rooms": []},
    }
    assert restore_selections(loaded) == []
    save_project(path, loaded)
    assert load_project(path)["metadata"]["schema_migrations"] == expected_migrations


def test_system_reference_validation_rejects_unknown_registry_system():
    with pytest.raises(ProjectFileError, match="not declared in systems"):
        project_persistence._validate_system_references(
            {
                "engineering_data": {
                    "unified_room_registry": {
                        "contract": "project-room-registry/v1",
                        "rooms": [{"project_room_id": "ROOM-1", "system_id": "SYS-B"}],
                    },
                }
            },
            [{"system_id": "SYS-A"}],
            [],
        )


def test_load_project_rejects_future_schema_without_downgrading(tmp_path):
    document = create_project_document({}, _settings(), project_name="Future")
    document["schema_version"] = PROJECT_SCHEMA_VERSION + 1
    path = tmp_path / "future.ductdx"
    path.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(ProjectFileError, match="newer than supported"):
        load_project(path)


def test_failed_atomic_project_replace_preserves_previous_file(tmp_path, monkeypatch):
    path = tmp_path / "stable.ductdx"
    document = create_project_document({}, _settings(), project_name="Stable")
    save_project(path, document)
    previous_contents = path.read_bytes()

    def fail_replace(_source, _destination):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(project_persistence.os, "replace", fail_replace)
    with pytest.raises(ProjectFileError, match="simulated replace failure"):
        save_project(path, document)

    assert path.read_bytes() == previous_contents
    assert not list(tmp_path.glob(".stable.ductdx.*.tmp"))


def test_relationship_registry_round_trips_through_existing_engineering_data(tmp_path):
    relationship = ProjectRelationship.create(
        RelationshipType.ROOM_NETWORK,
        room_id="ROOM-1",
        network_id="NET-1",
        system_id="SYS-1",
        actor="Ali",
        reason="Explicit acceptance",
    )
    registry = ProjectRelationshipRegistry((relationship,), project_key="PROJECT-1")
    document = create_project_document(
        {},
        _settings(),
        systems=[{"system_id": "SYS-1"}],
        engineering_data={"project_relationships": registry.to_dict()},
    )
    path = tmp_path / "relationships.ductdx"
    save_project(path, document)

    loaded = load_project(path)
    restored = restore_project_relationships(loaded)
    assert restored.to_dict() == registry.to_dict()
    assert load_project(path)["engineering_data"]["project_relationships"] == registry.to_dict()


def test_legacy_project_restores_empty_relationship_registry():
    document = create_project_document({}, _settings())
    assert restore_project_relationships(document).relationships == ()


def test_corrupt_relationship_payload_fails_at_document_boundary():
    with pytest.raises(ProjectFileError, match="project_relationships is invalid"):
        create_project_document(
            {}, _settings(), engineering_data={"project_relationships": {"contract": "bad"}}
        )


def _cart_equipment(esp, esp_provenance=None, available_esp_provenance=None):
    equipment = {
        "model": "M-1",
        "catalog": "QDMT",
        "class_kbtu": 24.0,
        "total_btu": 24_000.0,
        "sensible_btu": 18_000.0,
        "cfm": 800.0,
        "esp": esp,
        "outdoor": 43,
        "fan": "High",
        "status": "confirmed",
    }
    if esp_provenance is not None:
        equipment["esp_provenance"] = esp_provenance
    if available_esp_provenance is not None:
        equipment["available_esp_provenance"] = available_esp_provenance
    return equipment


def test_unavailable_cart_esp_roundtrips_as_null(tmp_path):
    document = create_project_document(
        {"SYS-1": _cart_equipment(None, "UNAVAILABLE")},
        _settings(),
        systems=[{"system_id": "SYS-1", "name": "SYS-1"}],
    )
    path = tmp_path / "unavailable-esp.ductdx"

    save_project(path, document)
    restored = load_project(path)

    equipment = restored["cart"][0]["equipment"]
    assert equipment["esp"] is None
    assert equipment["esp_provenance"] == "UNAVAILABLE"


def test_v8_zero_esp_migrates_to_unavailable_without_losing_legacy_value(tmp_path):
    document = create_project_document(
        {"SYS-1": _cart_equipment(None, "UNAVAILABLE")},
        _settings(),
        systems=[{"system_id": "SYS-1", "name": "SYS-1"}],
    )
    document["schema_version"] = 8
    document.setdefault("selections", [])
    equipment = document["cart"][0]["equipment"]
    equipment["esp"] = 0.0
    equipment.pop("esp_provenance")
    document["selection_inputs"].pop("esp_source")
    document["selection_inputs"].pop("esp_source_kind")
    path = tmp_path / "legacy-zero-esp.ductdx"
    path.write_text(json.dumps(document), encoding="utf-8")

    restored = load_project(path)

    equipment = restored["cart"][0]["equipment"]
    assert equipment["esp"] is None
    assert equipment["esp_provenance"] == "UNAVAILABLE"
    assert equipment["legacy_esp_inwg"] == 0.0
    assert restored["schema_version"] == PROJECT_SCHEMA_VERSION


def test_schema9_rejects_esp_without_matching_verified_evidence():
    document = create_project_document(
        {"SYS-1": _cart_equipment(None, "UNAVAILABLE")},
        _settings(),
        systems=[{"system_id": "SYS-1", "name": "SYS-1"}],
    )
    equipment = document["cart"][0]["equipment"]
    equipment["esp_provenance"] = "VERIFIED_CATALOG_OPERATING_POINT"

    with pytest.raises(ProjectFileError, match="unavailable but provenance"):
        project_persistence.validate_project_document(document)


def test_v8_positive_unverified_esp_is_preserved_but_not_upgraded(tmp_path):
    document = create_project_document(
        {"SYS-1": _cart_equipment(0.18, "LEGACY_UNVERIFIED")},
        _settings(),
        systems=[{"system_id": "SYS-1", "name": "SYS-1"}],
    )
    document["schema_version"] = 8
    document.setdefault("selections", [])
    equipment = document["cart"][0]["equipment"]
    equipment.pop("esp_provenance")
    document["selection_inputs"].pop("esp_source")
    document["selection_inputs"].pop("esp_source_kind")
    path = tmp_path / "legacy-positive-esp.ductdx"
    path.write_text(json.dumps(document), encoding="utf-8")

    restored = load_project(path)

    equipment = restored["cart"][0]["equipment"]
    assert equipment["esp"] == pytest.approx(0.18)
    assert equipment["esp_provenance"] == "LEGACY_UNVERIFIED"
    assert restored["selection_inputs"]["esp_source_kind"] == "MISSING"


@pytest.mark.parametrize(
    "mutate, expected_message",
    [
        (lambda room: room.update(height=float("nan")), "height must be a finite positive"),
        (lambda room: room.update(height=float("inf")), "height must be a finite positive"),
        (lambda room: room["walls"][0].update(length=float("-inf")), "length must be finite and positive"),
        (lambda room: room["walls"][0].update(angle=float("nan")), "angle must be finite"),
        (lambda room: room.update(vertices=[[0.0, 0.0], [1.0, float("inf")], [1.0, 1.0]]), r"vertices\[1\]"),
        (lambda room: room.update(diffusers=[{"x_m": float("nan"), "y_m": 1.0}]), "diffusers[0] coordinates"),
        (lambda room: room.update(diffusers=[{"x_m": 1.0, "y_m": float("-inf")}]), "diffusers[0] coordinates"),
        (lambda room: room.update(indoor_units=[{"indoor_unit_id": "IU-1", "x_m": 1.0, "y_m": float("inf")}]), "indoor_units[0] coordinates"),
        (lambda room: room.update(origin=[0.0, float("nan")]), "origin"),
    ],
)
def test_room_geometry_rejects_non_finite_or_non_positive_values(
    mutate, expected_message
):
    room = {
        "walls": [{"length": 4.0, "angle": 0.0}],
        "height": 2.8,
        "origin": [0.0, 0.0],
    }
    mutate(room)

    with pytest.raises(ProjectFileError) as exc_info:
        project_persistence._validate_room(room, "cart[0].room")
    assert expected_message in str(exc_info.value)


def test_room_geometry_accepts_finite_coordinates_and_dimensions():
    room = {
        "walls": [
            {"length": 4.0, "angle": 0.0},
            {"length": 3.0, "angle": 90.0},
        ],
        "height": 2.8,
        "origin": [0.0, 0.0],
        "diffusers": [{"x_m": 1.2, "y_m": 2.1}],
        "indoor_units": [
            {"indoor_unit_id": "IU-1", "x_m": 0.5, "y_m": 0.5}
        ],
    }

    project_persistence._validate_room(room, "cart[0].room")


def test_save_rejects_non_finite_room_geometry_before_touching_existing_file(tmp_path):
    path = tmp_path / "finite-geometry.ductdx"
    document = create_project_document({}, _settings(), project_name="Valid")
    save_project(path, document)
    previous = path.read_bytes()

    invalid = create_project_document({}, _settings(), project_name="Invalid")
    invalid["cart"] = [{
        "system_name": "SYS-1",
        "equipment": _cart_equipment(None, "UNAVAILABLE"),
        "room": {
            "walls": [{"length": 4.0, "angle": float("nan")}],
            "height": 2.8,
            "origin": [0.0, 0.0],
        },
        "diffuser_selection_snapshot": None,
        "layout": {"state": "not_present", "validation_errors": []},
    }]

    with pytest.raises(ProjectFileError, match="angle must be finite"):
        save_project(path, invalid)

    assert path.read_bytes() == previous
    assert load_project(path)["metadata"]["project_name"] == "Valid"
    assert not list(tmp_path.glob(".*.tmp"))


def test_room_engineering_rejects_non_finite_engineering_values():
    document = create_project_document({}, _settings())
    document["engineering_data"] = {
        "room_engineering": {
            "contract": "room-engineering/v1",
            "rooms": [{
                "room_id": "ROOM-1",
                "room_name": "Office 101",
                "area_m2": {
                    "value": float("nan"),
                    "unit": "m2",
                    "source": "user",
                },
            }],
            "validation_messages": [],
        }
    }

    with pytest.raises(ProjectFileError, match="area_m2.value must be finite"):
        project_persistence.validate_project_document(document)


def test_unified_room_registry_rejects_non_finite_canonical_polygon():
    document = create_project_document({}, _settings())
    document["engineering_data"] = {
        "unified_room_registry": {
            "contract": "project-room-registry/v1",
            "rooms": [{
                "project_room_id": "ROOM-1",
                "system_id": "SYS-1",
                "name": "Office 101",
                "exterior_polygon_m": [
                    [0.0, 0.0],
                    [4.0, 0.0],
                    [float("inf"), 3.0],
                ],
            }],
        }
    }

    with pytest.raises(
        ProjectFileError,
        match="exterior_polygon_m\\[2\\]",
    ):
        project_persistence.validate_project_document(document)
