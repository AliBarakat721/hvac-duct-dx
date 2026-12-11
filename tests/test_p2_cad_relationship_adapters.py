from dataclasses import replace

import pytest

from duct_design.cad.models import (
    CadEntity,
    CadEntityKind,
    CadImport,
    CadNetworkMapping,
    CadTerminalMapping,
    EngineeringCategory,
    LayerMapping,
)
from integration.cad_relationship_adapters import (
    CadDrawingIdentity,
    CadRelationshipAdapterError,
    CadRelationshipImport,
    CadTerminalPlacement,
    import_cad_relationships,
)
from integration.project_relationships import (
    AirTerminalKind,
    RelationshipStatus,
    RelationshipType,
)


def request(
    *,
    placement_id="PLACEMENT-1",
    terminal_id="TERM-CANONICAL-1",
    kind=AirTerminalKind.DIFFUSER,
    fingerprint="fp-1",
):
    cad = CadImport(
        path="drawing.dxf",
        version="AC1027",
        units="inches",
        scale_to_target=1.0,
        target_units="inches",
        entities=(
            CadEntity("DUCT-1", CadEntityKind.LINE, "SUPPLY", ((0.0, 0.0), (10.0, 0.0))),
            CadEntity(
                "TERM-1", CadEntityKind.INSERT, "DIFFUSER", ((10.0, 0.0),), block_name="DIFF"
            ),
        ),
        layers=("SUPPLY", "DIFFUSER"),
    )
    mapping = CadNetworkMapping(
        network_id="NET-1",
        network_type="SUPPLY",
        source_or_sink_coordinate=(0.0, 0.0),
        segment_handles=("DUCT-1",),
        terminal_mappings=(
            CadTerminalMapping(
                handle="TERM-1",
                terminal_id=terminal_id,
                airflow_cfm=100.0,
                node_coordinate=(10.0, 0.0),
                category=EngineeringCategory.DIFFUSER,
                room_id="ROOM-1",
            ),
        ),
    )
    placement = CadTerminalPlacement(
        placement_id=placement_id,
        room_id="ROOM-1",
        terminal_id=terminal_id,
        air_terminal_kind=kind,
        entity_handle="TERM-1",
    )
    return CadRelationshipImport(
        identity=CadDrawingIdentity("DRAWING-1", "SESSION-1", "rev-1", fingerprint),
        cad_import=cad,
        mapping=mapping,
        layer_mapping=LayerMapping(
            {
                "SUPPLY": EngineeringCategory.SUPPLY_DUCT,
                "DIFFUSER": EngineeringCategory.DIFFUSER,
            }
        ),
        placements=(placement,),
        system_id="SYSTEM-1",
    )


def test_valid_import_creates_room_terminal_network_and_segment_relationships():
    result = import_cad_relationships(request(), project_key="PROJECT-1")

    assert len(result.registry.relationships) == 4
    room_terminal = next(
        item
        for item in result.registry.relationships
        if item.relationship_type is RelationshipType.ROOM_TERMINAL
    )
    assert room_terminal.room_id == "ROOM-1"
    assert room_terminal.air_terminal_id == "PLACEMENT-1"
    assert room_terminal.air_terminal_kind is AirTerminalKind.DIFFUSER
    assert room_terminal.metadata["cad_drawing_id"] == "DRAWING-1"
    room_network = next(
        item
        for item in result.registry.relationships
        if item.relationship_type is RelationshipType.ROOM_NETWORK
    )
    assert room_network.room_id == "ROOM-1"
    assert room_network.network_id == "NET-1"
    assert result.network.network_id == "NET-1"


def test_import_requires_explicit_drawing_session_and_placement_identity():
    with pytest.raises(CadRelationshipAdapterError):
        CadDrawingIdentity("", "SESSION-1", "rev-1")
    with pytest.raises(CadRelationshipAdapterError):
        CadTerminalPlacement("", "ROOM-1", "TERM-1", AirTerminalKind.DIFFUSER, "TERM-1")


def test_invalid_terminal_kind_is_rejected_atomically():
    with pytest.raises(CadRelationshipAdapterError, match="terminal kind"):
        import_cad_relationships(request(kind=AirTerminalKind.RETURN_GRILLE))


def test_repeated_import_is_idempotent_and_serialization_is_deterministic():
    first = import_cad_relationships(request(), project_key="PROJECT-1")
    second = import_cad_relationships(request(), existing=first.registry, project_key="PROJECT-1")

    assert second.registry.to_dict() == first.registry.to_dict()
    assert len(second.registry.relationships) == 4


def test_changed_revision_stales_removed_relationship_and_preserves_history():
    first = import_cad_relationships(request(), project_key="PROJECT-1")
    # A valid next revision with a new explicit placement leaves the old
    # placement in the same source scope, where it is marked stale.
    replacement = request(
        fingerprint="fp-2", placement_id="PLACEMENT-2", terminal_id="TERM-CANONICAL-2"
    )
    second = import_cad_relationships(replacement, existing=first.registry, project_key="PROJECT-1")
    old = next(
        item
        for item in first.registry.relationships
        if item.relationship_type is RelationshipType.ROOM_TERMINAL
    )
    stale = second.registry.get(old.relationship_id)
    assert stale is not None
    assert stale.status is RelationshipStatus.STALE
    assert stale.status_history[-1].new_status is RelationshipStatus.STALE


def test_changed_fingerprint_stales_existing_relationship():
    first = import_cad_relationships(request(), project_key="PROJECT-1")
    second = import_cad_relationships(
        request(fingerprint="fp-2"), existing=first.registry, project_key="PROJECT-1"
    )
    room_terminal = next(
        item
        for item in second.registry.relationships
        if item.relationship_type is RelationshipType.ROOM_TERMINAL
    )
    assert room_terminal.status is RelationshipStatus.STALE
    assert "source_drawing_revision_changed" in room_terminal.stale_reasons
    assert len(room_terminal.status_history) == 1


def test_changed_fingerprint_appends_stale_transition_to_existing_status_history():
    first = import_cad_relationships(request(), project_key="PROJECT-1")
    room_terminal = next(
        item
        for item in first.registry.relationships
        if item.relationship_type is RelationshipType.ROOM_TERMINAL
    )
    reviewed = first.registry.with_status(
        room_terminal.relationship_id,
        RelationshipStatus.UNRESOLVED,
        actor="reviewer",
        reason="Explicit mapping review requested.",
    )

    second = import_cad_relationships(
        request(fingerprint="fp-2"), existing=reviewed, project_key="PROJECT-1"
    )
    stale = second.registry.get(room_terminal.relationship_id)

    assert stale.status is RelationshipStatus.STALE
    assert len(stale.status_history) == 2
    assert stale.status_history[0].new_status is RelationshipStatus.UNRESOLVED
    assert stale.status_history[1].previous_status is RelationshipStatus.UNRESOLVED
    assert stale.status_history[1].new_status is RelationshipStatus.STALE


def test_failure_does_not_mutate_existing_registry():
    first = import_cad_relationships(request(), project_key="PROJECT-1")
    bad = replace(request(), mapping=replace(request().mapping, segment_handles=("MISSING",)))
    with pytest.raises(CadRelationshipAdapterError):
        import_cad_relationships(bad, existing=first.registry, project_key="PROJECT-1")
    assert len(first.registry.relationships) == 4
