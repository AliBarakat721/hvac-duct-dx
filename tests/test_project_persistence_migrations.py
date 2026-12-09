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
        (5, [{"from": 5, "to": 6}, {"from": 6, "to": 7}, {"from": 7, "to": 8}]),
        (6, [{"from": 6, "to": 7}, {"from": 7, "to": 8}]),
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
    document.pop("selections", None)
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
