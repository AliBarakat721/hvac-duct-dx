from dataclasses import replace

from duct_design.cad.models import CadEntity, CadEntityKind, CadImport
from duct_design.cad.workflow import geometry_signature
from duct_design.network.models import (
    DuctNetwork,
    DuctNetworkSegment,
    DuctNode,
    DuctTerminal,
    NetworkType,
    NodeType,
)
from integration.project_relationships import (
    AirTerminalKind,
    ProjectRelationship,
    ProjectRelationshipRegistry,
    RelationshipSeverity,
    RelationshipSource,
    RelationshipType,
)
from integration.project_room_service import ProjectRoomService, RoomCandidate
from integration.referential_integrity import (
    CadDrawingContext,
    validate_project_relationships,
)
from project_components import OutdoorUnitPlacement


SQUARE = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0))


def _room_service():
    service = ProjectRoomService()
    service.set_project_context("PROJECT-1")
    result = service.accept(
        "SYS-1",
        [RoomCandidate("CAD-ROOM-1", "Office", SQUARE, source_drawing="plan.dxf")],
    )
    assert result.ok
    return service, result.accepted[0]


def _network(*, terminal_node="NODE-1", segment_id="SEG-1", room_id="ROOM-1"):
    return DuctNetwork(
        network_id="NET-1",
        network_type=NetworkType.SUPPLY,
        nodes=(DuctNode("SRC", NodeType.SOURCE), DuctNode("NODE-1", NodeType.TERMINAL)),
        segments=(DuctNetworkSegment(segment_id, "SRC", "NODE-1", 12.0),),
        terminals=(DuctTerminal("TERM-1", terminal_node, 400.0, room_id),),
        source_node_id="SRC",
    )


def _relationship(kind, relationship_id, **fields):
    return ProjectRelationship(
        relationship_id,
        kind,
        source=RelationshipSource.AUTOMATIC,
        **fields,
    )


def _cad_entity(handle="H-DIFF", *, geometry=((1.0, 2.0),)):
    return CadEntity(
        handle=handle,
        kind=CadEntityKind.INSERT,
        layer="DIFFUSERS",
        geometry=geometry,
        block_name="SUPPLY-DIFFUSER",
    )


def _cad_signature(entity):
    return geometry_signature(
        {
            "handle": entity.handle,
            "kind": entity.kind.value,
            "layer": entity.layer,
            "geometry": entity.geometry,
            "closed": entity.closed,
            "text": entity.text,
            "block_name": entity.block_name,
        }
    )


def _complete_context():
    room_service, room = _room_service()
    layout = {
        "canonical_room_id": room.project_room_id,
        "diffusers": [{"id": "AIR-1"}],
        "returns": [],
        "indoor_units": [{"indoor_unit_id": "IU-1"}],
    }
    diffuser = _cad_entity()
    segment = replace(diffuser, handle="H-SEG", kind=CadEntityKind.LINE, layer="DUCT")
    cad = CadImport(
        path="plan.dxf",
        version="AC1027",
        units="feet",
        scale_to_target=1.0,
        entities=(diffuser, segment),
        layers=("DIFFUSERS", "DUCT"),
    )
    scope = {"cad_drawing_id": "DRAWING-1", "cad_session_id": "SESSION-1"}
    relationships = ProjectRelationshipRegistry(
        (
            _relationship(
                RelationshipType.ROOM_INDOOR_UNIT,
                "R-IU",
                room_id=room.project_room_id,
                indoor_unit_id="IU-1",
                system_id="SYS-1",
            ),
            _relationship(
                RelationshipType.OUTDOOR_INDOOR_UNIT,
                "OU-IU",
                component_id="OU-1",
                indoor_unit_id="IU-1",
                system_id="SYS-1",
            ),
            _relationship(
                RelationshipType.ROOM_TERMINAL,
                "R-AT",
                room_id=room.project_room_id,
                system_id="SYS-1",
                terminal_id="TERM-1",
                air_terminal_id="AIR-1",
                air_terminal_kind=AirTerminalKind.DIFFUSER,
                cad_handle="H-DIFF",
                geometry_signature=_cad_signature(diffuser),
                metadata=scope,
            ),
            _relationship(
                RelationshipType.TERMINAL_NETWORK,
                "T-N",
                terminal_id="TERM-1",
                network_id="NET-1",
                node_id="NODE-1",
                system_id="SYS-1",
            ),
            _relationship(
                RelationshipType.CAD_SEGMENT_NETWORK,
                "S-N",
                network_id="NET-1",
                cad_handle="H-SEG",
                segment_ids=("SEG-1",),
                metadata=scope,
            ),
            _relationship(
                RelationshipType.ROOM_NETWORK,
                "R-N",
                room_id=room.project_room_id,
                network_id="NET-1",
                system_id="SYS-1",
            ),
            _relationship(
                RelationshipType.CAD_ENTITY_ASSIGNMENT,
                "CAD-ROOM",
                cad_handle="H-DIFF",
                room_id=room.project_room_id,
                metadata=scope,
            ),
        ),
        project_key="PROJECT-1",
    )
    components = {
        "outdoor_units": [
            OutdoorUnitPlacement("OU-1", 10.0, 12.0, connected_indoor_unit_ids=("IU-1",)).to_dict()
        ]
    }
    inputs = {
        "project_key": "PROJECT-1",
        "project_rooms": room_service,
        "room_layouts_by_system": {"SYS-1": [layout]},
        "project_components": components,
        "networks": (_network(room_id=room.project_room_id),),
        "cad_drawings": (CadDrawingContext("DRAWING-1", cad, "SESSION-1"),),
        "network_system_ids": {"NET-1": "SYS-1"},
    }
    return relationships, inputs, room, layout, cad


def test_valid_complete_relationship_graph_has_no_diagnostics():
    relationships, inputs, _, _, _ = _complete_context()

    report = validate_project_relationships(relationships, **inputs)

    assert report.is_valid
    assert report.diagnostics == ()


def test_missing_room_and_system_mismatch_are_actionable_errors():
    room_service, room = _room_service()
    missing = _relationship(
        RelationshipType.ROOM_NETWORK,
        "MISSING-ROOM",
        room_id="NO-SUCH-ROOM",
        network_id="NET-1",
        system_id="SYS-1",
    )
    wrong_system = _relationship(
        RelationshipType.ROOM_INDOOR_UNIT,
        "WRONG-SYSTEM",
        room_id=room.project_room_id,
        indoor_unit_id="IU-1",
        system_id="SYS-OTHER",
    )
    report = validate_project_relationships(
        (missing, wrong_system),
        project_rooms=room_service,
        room_layouts_by_system={
            "SYS-1": [
                {
                    "canonical_room_id": room.project_room_id,
                    "indoor_units": [{"indoor_unit_id": "IU-1"}],
                }
            ]
        },
    )

    assert {item.code for item in report.errors} >= {
        "missing_room_reference",
        "room_system_mismatch",
    }
    assert all(item.suggested_remediation for item in report.errors)


def test_terminal_identity_kind_room_and_system_are_checked_against_placements():
    room_service, room = _room_service()
    relationship = _relationship(
        RelationshipType.ROOM_TERMINAL,
        "RETURN-AS-DIFFUSER",
        room_id=room.project_room_id,
        system_id="SYS-1",
        terminal_id="TERM-1",
        air_terminal_id="AT-1",
        air_terminal_kind=AirTerminalKind.DIFFUSER,
    )
    report = validate_project_relationships(
        (relationship,),
        project_rooms=room_service,
        room_layouts_by_system={
            "SYS-1": [
                {
                    "canonical_room_id": room.project_room_id,
                    "diffusers": [],
                    "returns": [{"id": "AT-1"}],
                }
            ]
        },
        networks=(_network(room_id=room.project_room_id),),
    )

    assert "air_terminal_kind_mismatch" in {item.code for item in report.errors}


def test_indoor_and_outdoor_equipment_references_use_authoritative_ids():
    room_service, room = _room_service()
    relationships = (
        _relationship(
            RelationshipType.ROOM_INDOOR_UNIT,
            "MISSING-IU",
            room_id=room.project_room_id,
            indoor_unit_id="IU-MISSING",
            system_id="SYS-1",
        ),
        _relationship(
            RelationshipType.OUTDOOR_INDOOR_UNIT,
            "MISSING-OU",
            component_id="OU-MISSING",
            indoor_unit_id="IU-1",
            system_id="SYS-1",
        ),
    )
    report = validate_project_relationships(
        relationships,
        project_rooms=room_service,
        room_layouts_by_system={
            "SYS-1": [
                {
                    "canonical_room_id": room.project_room_id,
                    "indoor_units": [{"indoor_unit_id": "IU-1"}],
                }
            ]
        },
        project_components={"outdoor_units": []},
    )

    assert {item.code for item in report.errors} >= {
        "missing_indoor_unit",
        "missing_outdoor_unit_component",
    }


def test_room_terminal_and_equipment_ownership_mismatches_are_reported():
    room_service, room = _room_service()
    relationships = (
        _relationship(
            RelationshipType.ROOM_TERMINAL,
            "WRONG-TERMINAL-SYSTEM",
            room_id=room.project_room_id,
            system_id="SYS-OTHER",
            terminal_id="TERM-1",
            air_terminal_id="AIR-1",
            air_terminal_kind=AirTerminalKind.DIFFUSER,
        ),
        _relationship(
            RelationshipType.ROOM_INDOOR_UNIT,
            "WRONG-INDOOR-SYSTEM",
            room_id=room.project_room_id,
            indoor_unit_id="IU-1",
            system_id="SYS-OTHER",
        ),
        _relationship(
            RelationshipType.OUTDOOR_INDOOR_UNIT,
            "WRONG-OUTDOOR-LINK",
            component_id="OU-1",
            indoor_unit_id="IU-1",
            system_id="SYS-1",
        ),
    )
    report = validate_project_relationships(
        relationships,
        project_rooms=room_service,
        room_layouts_by_system={
            "SYS-1": [
                {
                    "canonical_room_id": room.project_room_id,
                    "diffusers": [{"id": "AIR-1"}],
                    "indoor_units": [{"indoor_unit_id": "IU-1"}],
                }
            ]
        },
        project_components={
            "outdoor_units": [{"component_id": "OU-1", "connected_indoor_unit_ids": ["IU-OTHER"]}]
        },
        networks=(_network(room_id=room.project_room_id),),
    )

    assert {item.code for item in report.errors} >= {
        "room_system_mismatch",
        "air_terminal_room_mismatch",
        "indoor_unit_system_mismatch",
        "outdoor_indoor_component_link_mismatch",
    }


def test_network_id_node_terminal_and_segment_references_are_scoped_and_checked():
    missing_node = _relationship(
        RelationshipType.TERMINAL_NETWORK,
        "BAD-TERMINAL-NETWORK",
        terminal_id="TERM-1",
        network_id="NET-1",
        node_id="NO-SUCH-NODE",
    )
    missing_segment = _relationship(
        RelationshipType.CAD_SEGMENT_NETWORK,
        "BAD-SEGMENT",
        network_id="NET-1",
        cad_handle="H-SEG",
        segment_ids=("NO-SUCH-SEGMENT",),
        metadata={"cad_drawing_id": "DRAWING-1"},
    )
    other_network = DuctNetwork(
        network_id="NET-2",
        network_type=NetworkType.SUPPLY,
        nodes=(DuctNode("SRC-2", NodeType.SOURCE), DuctNode("NODE-2", NodeType.TERMINAL)),
        segments=(DuctNetworkSegment("SEG-2", "SRC-2", "NODE-2", 12.0),),
        terminals=(DuctTerminal("TERM-2", "NODE-2", 400.0),),
        source_node_id="SRC-2",
    )
    cross_network_node = replace(missing_node, node_id="NODE-2")
    cross_network_terminal = replace(missing_node, terminal_id="TERM-2", node_id="NODE-2")
    cross_network_segment = replace(missing_segment, segment_ids=("SEG-2",))
    report = validate_project_relationships(
        (cross_network_node, cross_network_terminal, cross_network_segment),
        networks=(_network(), other_network),
    )

    assert {item.code for item in report.errors} >= {
        "missing_network_node",
        "missing_network_terminal",
        "missing_network_segment",
    }


def test_network_terminal_node_room_and_network_system_mismatches_are_reported():
    terminal_network = _relationship(
        RelationshipType.TERMINAL_NETWORK,
        "TERM-NET",
        terminal_id="TERM-1",
        network_id="NET-1",
        node_id="OTHER-NODE",
        system_id="SYS-OTHER",
    )
    room, room_record = _room_service()
    room_terminal = _relationship(
        RelationshipType.ROOM_TERMINAL,
        "ROOM-TERM",
        room_id=room_record.project_room_id,
        system_id="SYS-1",
        terminal_id="TERM-1",
        air_terminal_id="AIR-1",
        air_terminal_kind=AirTerminalKind.DIFFUSER,
    )
    report = validate_project_relationships(
        (terminal_network, room_terminal),
        project_rooms=room,
        networks=(_network(terminal_node="NODE-1", room_id="OTHER-ROOM"),),
        network_system_ids={"NET-1": "SYS-1"},
    )

    assert {item.code for item in report.errors} >= {
        "terminal_node_mismatch",
        "network_system_mismatch",
        "network_terminal_room_mismatch",
    }


def test_network_structural_validation_findings_are_included_without_mutation():
    invalid = _network(terminal_node="MISSING-NODE")
    before = (invalid.nodes, invalid.segments, invalid.terminals)
    relationship = _relationship(
        RelationshipType.TERMINAL_NETWORK,
        "N1-T1",
        terminal_id="TERM-1",
        network_id="NET-1",
        node_id="NODE-1",
    )

    report = validate_project_relationships((relationship,), networks=(invalid,))

    assert any(item.code.startswith("network_") for item in report.errors)
    assert (invalid.nodes, invalid.segments, invalid.terminals) == before


def test_cad_handles_are_scoped_by_drawing_and_geometry_changes_are_stale():
    relationships, inputs, _, _, cad = _complete_context()
    second = CadImport(
        path="other.dxf",
        version="AC1027",
        units="feet",
        scale_to_target=1.0,
        entities=(_cad_entity("H-DIFF", geometry=((9.0, 9.0),)),),
        layers=("DIFFUSERS",),
    )
    inputs["cad_drawings"] = (
        CadDrawingContext("DRAWING-1", cad, "SESSION-1"),
        CadDrawingContext("DRAWING-2", second, "SESSION-2"),
    )

    report = validate_project_relationships(relationships, **inputs)

    assert "stale_cad_geometry_signature" not in {item.code for item in report.diagnostics}
    assert report.is_valid

    changed = replace(cad.entities[0], geometry=((7.0, 8.0),))
    changed_cad = replace(cad, entities=(changed, cad.entities[1]))
    inputs["cad_drawings"] = (CadDrawingContext("DRAWING-1", changed_cad, "SESSION-1"),)
    changed_report = validate_project_relationships(relationships, **inputs)
    assert "stale_cad_geometry_signature" in {item.code for item in changed_report.diagnostics}


def test_cad_scope_is_required_and_missing_entities_are_not_resolved_globally():
    unscoped = _relationship(
        RelationshipType.CAD_ENTITY_ASSIGNMENT,
        "UNSCOPED-CAD",
        cad_handle="SAME-HANDLE",
        room_id="ROOM-1",
    )
    roomless = ProjectRelationshipRegistry.empty()
    missing = _relationship(
        RelationshipType.CAD_ENTITY_ASSIGNMENT,
        "MISSING-CAD",
        cad_handle="SAME-HANDLE",
        room_id="ROOM-1",
        metadata={"cad_drawing_id": "DRAWING-1", "cad_session_id": "SESSION-1"},
    )
    cad_a = CadImport("a.dxf", "AC1027", "feet", 1.0, (_cad_entity("SAME-HANDLE"),), ())
    cad_b = CadImport("b.dxf", "AC1027", "feet", 1.0, (_cad_entity("SAME-HANDLE"),), ())

    unscoped_report = validate_project_relationships((unscoped,))
    missing_report = validate_project_relationships(
        (missing,),
        cad_drawings=(
            CadDrawingContext("DRAWING-2", cad_a, "SESSION-1"),
            CadDrawingContext("DRAWING-3", cad_b, "SESSION-2"),
        ),
    )

    assert "cad_drawing_scope_missing" in {item.code for item in unscoped_report.errors}
    assert "cad_drawing_reference_unavailable" in {item.code for item in missing_report.errors}
    assert roomless.relationships == ()


def test_duplicate_cad_drawing_scopes_are_ambiguous_and_input_order_independent():
    relationship = _relationship(
        RelationshipType.CAD_ENTITY_ASSIGNMENT,
        "AMBIGUOUS-SCOPE",
        cad_handle="SAME-HANDLE",
        room_id="ROOM-1",
        metadata={"cad_drawing_id": "DRAWING-1", "cad_session_id": "SESSION-1"},
    )
    first = CadDrawingContext(
        "DRAWING-1",
        CadImport("a.dxf", "AC1027", "feet", 1.0, (_cad_entity("SAME-HANDLE"),), ()),
        "SESSION-1",
    )
    second = CadDrawingContext(
        "DRAWING-1",
        CadImport(
            "b.dxf",
            "AC1027",
            "feet",
            1.0,
            (_cad_entity("SAME-HANDLE", geometry=((2.0, 3.0),)),),
            (),
        ),
        "SESSION-1",
    )

    forward = validate_project_relationships((relationship,), cad_drawings=(first, second))
    reverse = validate_project_relationships((relationship,), cad_drawings=(second, first))

    assert forward.diagnostics == reverse.diagnostics
    assert "duplicate_cad_drawing_scope" in {item.code for item in forward.errors}
    assert "cad_drawing_scope_ambiguous" in {item.code for item in forward.errors}


def test_duplicate_semantic_assignments_are_reported_for_raw_relationship_iterables():
    first = _relationship(
        RelationshipType.ROOM_NETWORK,
        "RN-1",
        room_id="R-1",
        network_id="N-1",
        system_id="SYS-1",
    )
    duplicate = replace(first, relationship_id="RN-2")
    third = replace(first, relationship_id="RN-3")

    report = validate_project_relationships((first, duplicate, third))
    reversed_report = validate_project_relationships((third, duplicate, first))

    duplicate_findings = [
        item for item in report.errors if item.code == "duplicate_semantic_relationship"
    ]
    assert [item.relationship_id for item in duplicate_findings] == ["RN-2", "RN-3"]
    assert report.diagnostics == reversed_report.diagnostics


def test_one_indoor_unit_may_serve_multiple_rooms_in_the_same_system():
    room_service = ProjectRoomService()
    room_service.set_project_context("PROJECT-1")
    accepted = room_service.accept(
        "SYS-1",
        [
            RoomCandidate("CAD-ROOM-1", "Office 1", SQUARE, source_drawing="plan.dxf"),
            RoomCandidate(
                "CAD-ROOM-2",
                "Office 2",
                ((5.0, 0.0), (9.0, 0.0), (9.0, 4.0), (5.0, 4.0)),
                source_drawing="plan.dxf",
            ),
        ],
    )
    assert accepted.ok
    room_a, room_b = accepted.accepted

    relationships = (
        _relationship(
            RelationshipType.ROOM_INDOOR_UNIT,
            "ROOM-A-IU-1",
            room_id=room_a.project_room_id,
            indoor_unit_id="IU-SHARED",
            system_id="SYS-1",
        ),
        _relationship(
            RelationshipType.ROOM_INDOOR_UNIT,
            "ROOM-B-IU-1",
            room_id=room_b.project_room_id,
            indoor_unit_id="IU-SHARED",
            system_id="SYS-1",
        ),
    )
    layouts = {
        "SYS-1": [
            {
                "canonical_room_id": room_a.project_room_id,
                "indoor_units": [{"indoor_unit_id": "IU-SHARED"}],
            },
            {
                "canonical_room_id": room_b.project_room_id,
                "indoor_units": [{"indoor_unit_id": "IU-SHARED"}],
            },
        ]
    }

    report = validate_project_relationships(
        relationships,
        project_rooms=room_service,
        room_layouts_by_system=layouts,
    )

    assert report.is_valid, [item.message for item in report.errors]


def test_duplicate_room_indoor_unit_relationship_is_rejected():
    first = _relationship(
        RelationshipType.ROOM_INDOOR_UNIT,
        "ROOM-IU-1",
        room_id="ROOM-1",
        indoor_unit_id="IU-1",
        system_id="SYS-1",
    )
    duplicate = replace(first, relationship_id="ROOM-IU-2")

    report = validate_project_relationships((first, duplicate))

    assert "duplicate_semantic_relationship" in {item.code for item in report.errors}


def test_duplicate_indoor_unit_placement_within_one_room_is_rejected():
    room_service, room = _room_service()
    report = validate_project_relationships(
        (),
        project_rooms=room_service,
        room_layouts_by_system={
            "SYS-1": [
                {
                    "canonical_room_id": room.project_room_id,
                    "indoor_units": [
                        {"indoor_unit_id": "IU-DUP"},
                        {"indoor_unit_id": "IU-DUP"},
                    ],
                }
            ]
        },
    )

    assert "duplicate_indoor_unit_id" in {item.code for item in report.errors}


def test_duplicate_air_terminal_ids_and_drawing_handles_are_diagnosed_by_scope():
    _, inputs, room, layout, cad = _complete_context()
    duplicate_layout = {
        "canonical_room_id": room.project_room_id,
        "diffusers": [{"id": "AIR-1"}],
        "returns": [],
        "indoor_units": [],
    }
    duplicate_cad = replace(cad, entities=(cad.entities[0], cad.entities[0]))
    inputs["room_layouts_by_system"] = {"SYS-1": [layout, duplicate_layout]}
    inputs["cad_drawings"] = (CadDrawingContext("DRAWING-1", duplicate_cad, "SESSION-1"),)

    report = validate_project_relationships(_complete_context()[0], **inputs)

    assert {item.code for item in report.errors} >= {
        "duplicate_air_terminal_id",
        "duplicate_room_layout_link",
        "duplicate_cad_entity_handle",
    }


def test_report_order_is_deterministic_and_scoped_validation_filters_relationships():
    first = _relationship(
        RelationshipType.ROOM_NETWORK,
        "RN-1",
        room_id="MISSING-1",
        network_id="MISSING-N1",
        system_id="SYS-1",
    )
    second = _relationship(
        RelationshipType.ROOM_NETWORK,
        "RN-2",
        room_id="MISSING-2",
        network_id="MISSING-N2",
        system_id="SYS-1",
    )

    duplicate = replace(first, relationship_id="RN-3")
    forward = validate_project_relationships((first, second, duplicate))
    reverse = validate_project_relationships((duplicate, second, first))
    scoped = validate_project_relationships((first, second), relationship_ids=("RN-2",))

    assert forward.diagnostics == reverse.diagnostics
    assert {item.relationship_id for item in scoped.diagnostics if item.relationship_id} == {"RN-2"}
    assert all(item.severity in RelationshipSeverity for item in forward.diagnostics)


def test_validation_is_repeatable_and_does_not_mutate_authoritative_inputs():
    relationships, inputs, _, _, _ = _complete_context()
    before = (
        relationships.relationships,
        tuple(inputs["project_rooms"].list_all_rooms()),
        repr(inputs["room_layouts_by_system"]),
        repr(inputs["project_components"]),
        inputs["networks"],
        inputs["cad_drawings"],
    )

    first = validate_project_relationships(relationships, **inputs)
    second = validate_project_relationships(relationships, **inputs)

    after = (
        relationships.relationships,
        tuple(inputs["project_rooms"].list_all_rooms()),
        repr(inputs["room_layouts_by_system"]),
        repr(inputs["project_components"]),
        inputs["networks"],
        inputs["cad_drawings"],
    )
    assert first == second
    assert before == after

def test_raw_relationship_validation_rejects_indoor_unit_cross_system_reuse_without_layouts():
    first = _relationship(
        RelationshipType.ROOM_INDOOR_UNIT,
        "IU-REL-SYS-1",
        room_id="ROOM-1",
        indoor_unit_id="IU-CROSS",
        system_id="SYS-1",
    )
    second = _relationship(
        RelationshipType.ROOM_INDOOR_UNIT,
        "IU-REL-SYS-2",
        room_id="ROOM-2",
        indoor_unit_id="IU-CROSS",
        system_id="SYS-2",
    )

    report = validate_project_relationships((first, second))

    assert "indoor_unit_system_conflict" in {item.code for item in report.errors}

def test_shared_indoor_unit_room_relationships_validate_for_registry_and_iterable():
    service = ProjectRoomService()
    service.set_project_context("PROJECT-1")
    rooms = service.accept(
        "SYS-1",
        [
            RoomCandidate("CAD-ROOM-1", "Office", SQUARE, source_drawing="plan.dxf"),
            RoomCandidate(
                "CAD-ROOM-2",
                "Meeting Room",
                ((5.0, 0.0), (9.0, 0.0), (9.0, 4.0), (5.0, 4.0)),
                source_drawing="plan.dxf",
            ),
        ],
    ).accepted
    room_a, room_b = rooms
    relationships = ProjectRelationshipRegistry(
        (
            _relationship(
                RelationshipType.ROOM_INDOOR_UNIT,
                "IU-ROOM-A",
                room_id=room_a.project_room_id,
                indoor_unit_id="IU-1",
                system_id="SYS-1",
            ),
            _relationship(
                RelationshipType.ROOM_INDOOR_UNIT,
                "IU-ROOM-B",
                room_id=room_b.project_room_id,
                indoor_unit_id="IU-1",
                system_id="SYS-1",
            ),
        )
    )

    report = validate_project_relationships(
        relationships,
        project_rooms=service,
        room_layouts_by_system={
            "SYS-1": [
                {
                    "canonical_room_id": room_a.project_room_id,
                    "indoor_units": [{"indoor_unit_id": "IU-1"}],
                },
                {"canonical_room_id": room_b.project_room_id, "indoor_units": [{"indoor_unit_id": "IU-1"}]},
            ]
        },
    )

    assert report.is_valid, [item.message for item in report.errors]

    # The iterable validation path must use the same semantic key as the registry.
    raw_report = validate_project_relationships(
        relationships.relationships,
        project_rooms=service,
        room_layouts_by_system={
            "SYS-1": [
                {
                    "canonical_room_id": room_a.project_room_id,
                    "indoor_units": [{"indoor_unit_id": "IU-1"}],
                },
                {"canonical_room_id": room_b.project_room_id, "indoor_units": [{"indoor_unit_id": "IU-1"}]},
            ]
        },
    )
    assert raw_report.is_valid, [item.message for item in raw_report.errors]
