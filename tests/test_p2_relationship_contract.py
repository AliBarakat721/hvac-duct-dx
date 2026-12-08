import pytest

from integration.project_relationships import (
    PROJECT_RELATIONSHIPS_CONTRACT,
    ProjectRelationship,
    ProjectRelationshipRegistry,
    RelationshipContractError,
    RelationshipDiagnostic,
    RelationshipSeverity,
    RelationshipSource,
    RelationshipStatus,
    RelationshipType,
)


def test_cad_network_relationship_round_trips_and_indexes_by_stable_ids():
    terminal = ProjectRelationship(
        "rel-terminal",
        RelationshipType.TERMINAL_NETWORK,
        source=RelationshipSource.IMPORTED,
        terminal_id="T-1",
        network_id="N-1",
        node_id="NODE-1",
        cad_handle="CAD-T-1",
        geometry_signature="sig-terminal",
        mapping_revision=2,
    )
    segment = ProjectRelationship(
        "rel-segment",
        RelationshipType.CAD_SEGMENT_NETWORK,
        source=RelationshipSource.MANUAL,
        network_id="N-1",
        cad_handle="CAD-S-1",
        segment_ids=("SEG-1",),
    )
    registry = ProjectRelationshipRegistry((segment, terminal), project_key="project-1")

    payload = registry.to_dict()
    assert payload["contract"] == PROJECT_RELATIONSHIPS_CONTRACT
    assert [item["relationship_id"] for item in payload["relationships"]] == [
        "rel-segment", "rel-terminal"
    ]

    restored = ProjectRelationshipRegistry.from_dict(payload)
    assert restored.project_key == "project-1"
    assert restored.for_terminal("T-1")[0].cad_handle == "CAD-T-1"
    assert restored.for_network("N-1") == restored.relationships
    assert restored.for_segment("SEG-1")[0].relationship_id == "rel-segment"


def test_all_supported_relationship_types_enforce_their_target_contracts():
    valid = (
        ProjectRelationship("room-unit", RelationshipType.ROOM_INDOOR_UNIT, room_id="R-1", indoor_unit_id="IU-1"),
        ProjectRelationship("outdoor-unit", RelationshipType.OUTDOOR_INDOOR_UNIT, component_id="OU-1", indoor_unit_id="IU-1"),
        ProjectRelationship("room-terminal", RelationshipType.ROOM_TERMINAL, room_id="R-1", terminal_id="T-1", cad_handle="H-T"),
        ProjectRelationship("terminal-network", RelationshipType.TERMINAL_NETWORK, terminal_id="T-1", network_id="N-1", node_id="NODE-1"),
        ProjectRelationship("segment-network", RelationshipType.CAD_SEGMENT_NETWORK, network_id="N-1", cad_handle="H-S", segment_ids=("SEG-1",)),
        ProjectRelationship("room-network", RelationshipType.ROOM_NETWORK, room_id="R-1", network_id="N-1"),
        ProjectRelationship("cad-assignment", RelationshipType.CAD_ENTITY_ASSIGNMENT, cad_handle="H-R", room_id="R-1"),
    )

    assert len(ProjectRelationshipRegistry(valid).relationships) == 7


def test_stale_relationship_requires_reason_and_resolved_cannot_be_stale():
    with pytest.raises(RelationshipContractError, match="stale reason"):
        ProjectRelationship(
            "stale-1",
            RelationshipType.ROOM_NETWORK,
            status=RelationshipStatus.STALE,
            room_id="R-1",
            network_id="N-1",
        )

    with pytest.raises(RelationshipContractError, match="Resolved relationships"):
        ProjectRelationship(
            "resolved-1",
            RelationshipType.ROOM_NETWORK,
            room_id="R-1",
            network_id="N-1",
            stale_reasons=("geometry changed",),
        )


def test_duplicate_relationship_ids_are_rejected():
    first = ProjectRelationship("same", RelationshipType.ROOM_NETWORK, room_id="R-1", network_id="N-1")
    second = ProjectRelationship("same", RelationshipType.ROOM_NETWORK, room_id="R-2", network_id="N-2")

    with pytest.raises(RelationshipContractError, match="Duplicate relationship ID"):
        ProjectRelationshipRegistry((first, second))


def test_cad_entity_assignment_requires_exactly_one_target():
    with pytest.raises(RelationshipContractError, match="exactly one target"):
        ProjectRelationship(
            "assignment-1",
            RelationshipType.CAD_ENTITY_ASSIGNMENT,
            cad_handle="H-1",
            room_id="R-1",
            terminal_id="T-1",
        )

    with pytest.raises(RelationshipContractError, match="at least one segment_id"):
        ProjectRelationship(
            "segment-1",
            RelationshipType.CAD_SEGMENT_NETWORK,
            network_id="N-1",
            cad_handle="H-1",
        )


def test_diagnostic_round_trip_and_deterministic_order():
    later = RelationshipDiagnostic("stale_geometry", RelationshipSeverity.WARNING, "Review geometry.", "r-2")
    earlier = RelationshipDiagnostic("unknown_terminal", RelationshipSeverity.ERROR, "Unknown terminal.", "r-1")
    registry = ProjectRelationshipRegistry(diagnostics=(later, earlier))

    restored = ProjectRelationshipRegistry.from_dict(registry.to_dict())
    assert [item.code for item in restored.diagnostics] == ["unknown_terminal", "stale_geometry"]
    assert restored.diagnostics[0].requires_review is True


def test_invalid_contract_and_unknown_identifiers_are_rejected():
    with pytest.raises(RelationshipContractError, match="Unsupported project relationship contract"):
        ProjectRelationshipRegistry.from_dict({"contract": "wrong/v1", "relationships": [], "diagnostics": []})

    with pytest.raises(RelationshipContractError, match="room_id"):
        ProjectRelationship(
            "bad-room",
            RelationshipType.ROOM_NETWORK,
            room_id="",
            network_id="N-1",
        )


def test_empty_registry_is_explicit_and_legacy_safe():
    registry = ProjectRelationshipRegistry.empty(project_key="legacy-project")

    assert registry.relationships == ()
    assert registry.to_dict() == {
        "contract": PROJECT_RELATIONSHIPS_CONTRACT,
        "project_key": "legacy-project",
        "relationships": [],
        "diagnostics": [],
    }
