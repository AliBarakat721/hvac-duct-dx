import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from integration.project_relationships import (
    PROJECT_RELATIONSHIPS_CONTRACT,
    AirTerminalKind,
    ProjectRelationship,
    ProjectRelationshipRegistry,
    RelationshipContractError,
    RelationshipDiagnostic,
    RelationshipSeverity,
    RelationshipSource,
    RelationshipStatus,
    RelationshipStatusEvent,
    RelationshipType,
    derive_relationship_id,
)


def rel(rel_id, kind, **fields):
    return ProjectRelationship(rel_id, kind, source=RelationshipSource.AUTOMATIC, **fields)


def examples():
    return (
        rel(
            "room-unit",
            RelationshipType.ROOM_INDOOR_UNIT,
            room_id="R-1",
            indoor_unit_id="IU-1",
            system_id="SYS-1",
        ),
        rel(
            "outdoor-unit",
            RelationshipType.OUTDOOR_INDOOR_UNIT,
            component_id="OU-1",
            indoor_unit_id="IU-2",
            system_id="SYS-1",
        ),
        rel(
            "room-terminal",
            RelationshipType.ROOM_TERMINAL,
            room_id="R-1",
            system_id="SYS-1",
            terminal_id="T-1",
            air_terminal_id="DF-1",
            air_terminal_kind=AirTerminalKind.DIFFUSER,
            metadata={"nested": {"ok": True}},
        ),
        rel(
            "terminal-network",
            RelationshipType.TERMINAL_NETWORK,
            terminal_id="T-2",
            network_id="N-1",
            node_id="NODE-1",
        ),
        rel(
            "segment-network",
            RelationshipType.CAD_SEGMENT_NETWORK,
            network_id="N-1",
            cad_handle="H-S",
            segment_ids=("SEG-1", "SEG-2"),
        ),
        rel(
            "room-network",
            RelationshipType.ROOM_NETWORK,
            room_id="R-2",
            network_id="N-2",
            system_id="SYS-2",
        ),
        rel(
            "cad-assignment",
            RelationshipType.CAD_ENTITY_ASSIGNMENT,
            cad_handle="H-R",
            room_id="R-3",
        ),
    )


def test_round_trip_every_type_new_fields_and_deterministic_order():
    values = examples()
    registry = ProjectRelationshipRegistry(reversed(values), project_key="project-1")
    payload = registry.to_dict()
    assert payload["contract"] == PROJECT_RELATIONSHIPS_CONTRACT
    assert [x["relationship_id"] for x in payload["relationships"]] == sorted(
        x.relationship_id for x in values
    )
    restored = ProjectRelationshipRegistry.from_dict(payload)
    assert restored.to_dict() == payload
    room_terminal = restored.get("room-terminal")
    assert room_terminal.air_terminal_id == "DF-1"
    assert room_terminal.air_terminal_kind is AirTerminalKind.DIFFUSER
    assert room_terminal.system_id == "SYS-1"
    assert room_terminal.cad_handle is None


def test_room_terminal_without_cad_handle_validates_and_identity_pair_is_required():
    assert rel(
        "ok",
        RelationshipType.ROOM_TERMINAL,
        room_id="R",
        system_id="S",
        terminal_id="T",
        air_terminal_id="DF",
        air_terminal_kind=AirTerminalKind.DIFFUSER,
    )
    with pytest.raises(RelationshipContractError, match="air_terminal_id"):
        rel(
            "missing",
            RelationshipType.ROOM_TERMINAL,
            room_id="R",
            system_id="S",
            terminal_id="T",
            air_terminal_kind=AirTerminalKind.DIFFUSER,
        )
    with pytest.raises(RelationshipContractError, match="both be set"):
        rel(
            "mismatch",
            RelationshipType.ROOM_TERMINAL,
            room_id="R",
            system_id="S",
            terminal_id="T",
            air_terminal_id="DF",
        )
    with pytest.raises(RelationshipContractError, match="system_id"):
        rel(
            "no-system",
            RelationshipType.ROOM_TERMINAL,
            room_id="R",
            terminal_id="T",
            air_terminal_id="DF",
            air_terminal_kind=AirTerminalKind.DIFFUSER,
        )


@pytest.mark.parametrize(
    "kind,fields,required",
    [
        (RelationshipType.ROOM_INDOOR_UNIT, {"room_id": "R", "indoor_unit_id": "IU"}, True),
        (RelationshipType.OUTDOOR_INDOOR_UNIT, {"component_id": "C", "indoor_unit_id": "IU"}, True),
        (
            RelationshipType.ROOM_TERMINAL,
            {
                "room_id": "R",
                "terminal_id": "T",
                "air_terminal_id": "A",
                "air_terminal_kind": AirTerminalKind.RETURN_GRILLE,
            },
            True,
        ),
        (RelationshipType.ROOM_NETWORK, {"room_id": "R", "network_id": "N"}, True),
        (
            RelationshipType.TERMINAL_NETWORK,
            {"terminal_id": "T", "network_id": "N", "node_id": "ND"},
            False,
        ),
        (
            RelationshipType.CAD_SEGMENT_NETWORK,
            {"network_id": "N", "cad_handle": "H", "segment_ids": ("G",)},
            False,
        ),
        (RelationshipType.CAD_ENTITY_ASSIGNMENT, {"cad_handle": "H", "room_id": "R"}, False),
    ],
)
def test_system_id_required_and_optional_by_type(kind, fields, required):
    values = dict(fields, system_id="SYS") if required else dict(fields)
    assert rel("valid", kind, **values)
    if required:
        with pytest.raises(RelationshipContractError, match="system_id"):
            rel("missing", kind, **fields)


def test_derive_relationship_id_is_order_independent_and_endpoint_sensitive():
    first = derive_relationship_id(RelationshipType.ROOM_NETWORK, room_id="R", network_id="N")
    assert first == derive_relationship_id(
        RelationshipType.ROOM_NETWORK, network_id="N", room_id="R"
    )
    assert first != derive_relationship_id(
        RelationshipType.ROOM_TERMINAL,
        air_terminal_id="A",
        air_terminal_kind=AirTerminalKind.DIFFUSER,
        terminal_id="T",
    )
    assert first != derive_relationship_id(
        RelationshipType.ROOM_NETWORK, room_id="R2", network_id="N"
    )
    created = ProjectRelationship.create(
        RelationshipType.ROOM_NETWORK,
        room_id="R",
        network_id="N",
        system_id="S",
        source=RelationshipSource.AUTOMATIC,
    )
    same_identity = ProjectRelationship.create(
        RelationshipType.ROOM_NETWORK,
        room_id="R",
        network_id="N",
        system_id="OTHER",
        source=RelationshipSource.AUTOMATIC,
    )
    assert created.relationship_id == derive_relationship_id(
        RelationshipType.ROOM_NETWORK, room_id="R", network_id="N"
    )
    assert created.relationship_id == same_identity.relationship_id


@pytest.mark.parametrize(
    "kind,identity",
    [
        (RelationshipType.ROOM_INDOOR_UNIT, {
            "room_id": "R",
            "indoor_unit_id": "IU",
            "system_id": "S",
        }),
        (RelationshipType.OUTDOOR_INDOOR_UNIT, {"indoor_unit_id": "IU"}),
        (
            RelationshipType.ROOM_TERMINAL,
            {
                "air_terminal_id": "AT",
                "air_terminal_kind": AirTerminalKind.DIFFUSER,
                "terminal_id": "T",
            },
        ),
        (RelationshipType.TERMINAL_NETWORK, {"terminal_id": "T"}),
        (
            RelationshipType.CAD_SEGMENT_NETWORK,
            {"network_id": "N", "segment_ids": ("S1", "S2"), "cad_handle": "H"},
        ),
        (RelationshipType.ROOM_NETWORK, {"room_id": "R", "network_id": "N"}),
        (RelationshipType.CAD_ENTITY_ASSIGNMENT, {"cad_handle": "H"}),
    ],
)
def test_relationship_identity_requires_every_explicit_type_key(kind, identity):
    relationship_id = derive_relationship_id(kind, **identity)
    reordered_identity = dict(reversed(tuple(identity.items())))
    assert relationship_id == derive_relationship_id(kind, **reordered_identity)
    for field in identity:
        incomplete = dict(identity)
        incomplete.pop(field)
        with pytest.raises(RelationshipContractError, match="identity requires fields"):
            derive_relationship_id(kind, **incomplete)
    with pytest.raises(RelationshipContractError, match="does not support fields"):
        derive_relationship_id(kind, **identity, unrelated_id="X")


def test_segment_identity_is_order_independent_and_endpoints_are_included():
    first = derive_relationship_id(
        RelationshipType.CAD_SEGMENT_NETWORK,
        network_id="N",
        segment_ids=("S1", "S2"),
        cad_handle="H",
    )
    assert first == derive_relationship_id(
        RelationshipType.CAD_SEGMENT_NETWORK,
        network_id="N",
        segment_ids=("S2", "S1"),
        cad_handle="H",
    )
    assert first != derive_relationship_id(
        RelationshipType.CAD_SEGMENT_NETWORK,
        network_id="N",
        segment_ids=("S1", "S3"),
        cad_handle="H",
    )


@pytest.mark.parametrize(
    "identity",
    [
        {"room_id": "R", "network_id": None},
        {"room_id": "R", "network_id": " "},
    ],
)
def test_relationship_identity_rejects_missing_or_blank_identifiers(identity):
    with pytest.raises(RelationshipContractError):
        derive_relationship_id(RelationshipType.ROOM_NETWORK, **identity)


@pytest.mark.parametrize(
    "first,second,keypart",
    [
        (
            lambda: rel(
                "a",
                RelationshipType.ROOM_INDOOR_UNIT,
                room_id="R1",
                indoor_unit_id="IU",
                system_id="S",
            ),
            lambda: rel(
                "b",
                RelationshipType.ROOM_INDOOR_UNIT,
                room_id="R1",
                indoor_unit_id="IU",
                system_id="S",
            ),
            "room_indoor_unit",
        ),
        (
            lambda: rel(
                "a",
                RelationshipType.OUTDOOR_INDOOR_UNIT,
                component_id="C1",
                indoor_unit_id="IU",
                system_id="S",
            ),
            lambda: rel(
                "b",
                RelationshipType.OUTDOOR_INDOOR_UNIT,
                component_id="C2",
                indoor_unit_id="IU",
                system_id="S",
            ),
            "indoor_unit_id",
        ),
        (
            lambda: rel(
                "a",
                RelationshipType.ROOM_TERMINAL,
                room_id="R",
                system_id="S",
                terminal_id="T1",
                air_terminal_id="A",
                air_terminal_kind=AirTerminalKind.DIFFUSER,
            ),
            lambda: rel(
                "b",
                RelationshipType.ROOM_TERMINAL,
                room_id="R",
                system_id="S",
                terminal_id="T2",
                air_terminal_id="A",
                air_terminal_kind=AirTerminalKind.DIFFUSER,
            ),
            "air_terminal",
        ),
        (
            lambda: rel(
                "a",
                RelationshipType.ROOM_TERMINAL,
                room_id="R1",
                system_id="S",
                terminal_id="T",
                air_terminal_id="A1",
                air_terminal_kind=AirTerminalKind.DIFFUSER,
            ),
            lambda: rel(
                "b",
                RelationshipType.ROOM_TERMINAL,
                room_id="R2",
                system_id="S",
                terminal_id="T",
                air_terminal_id="A2",
                air_terminal_kind=AirTerminalKind.DIFFUSER,
            ),
            "terminal_id",
        ),
        (
            lambda: rel(
                "a",
                RelationshipType.TERMINAL_NETWORK,
                terminal_id="T",
                network_id="N1",
                node_id="ND1",
            ),
            lambda: rel(
                "b",
                RelationshipType.TERMINAL_NETWORK,
                terminal_id="T",
                network_id="N2",
                node_id="ND2",
            ),
            "terminal_id",
        ),
        (
            lambda: rel(
                "a",
                RelationshipType.CAD_SEGMENT_NETWORK,
                network_id="N",
                cad_handle="H1",
                segment_ids=("G",),
            ),
            lambda: rel(
                "b",
                RelationshipType.CAD_SEGMENT_NETWORK,
                network_id="N",
                cad_handle="H2",
                segment_ids=("G",),
            ),
            "segment ID",
        ),
        (
            lambda: rel(
                "a",
                RelationshipType.CAD_SEGMENT_NETWORK,
                network_id="N1",
                cad_handle="H",
                segment_ids=("G1",),
            ),
            lambda: rel(
                "b",
                RelationshipType.CAD_SEGMENT_NETWORK,
                network_id="N2",
                cad_handle="H",
                segment_ids=("G2",),
            ),
            "cad_handle",
        ),
        (
            lambda: rel(
                "a", RelationshipType.ROOM_NETWORK, room_id="R", network_id="N", system_id="S"
            ),
            lambda: rel(
                "b", RelationshipType.ROOM_NETWORK, room_id="R", network_id="N", system_id="S"
            ),
            "room_network",
        ),
        (
            lambda: rel("a", RelationshipType.CAD_ENTITY_ASSIGNMENT, cad_handle="H", room_id="R1"),
            lambda: rel("b", RelationshipType.CAD_ENTITY_ASSIGNMENT, cad_handle="H", node_id="ND"),
            "cad_handle",
        ),
    ],
)
def test_semantic_conflicts_reject_with_both_ids(first, second, keypart):
    with pytest.raises(RelationshipContractError) as error:
        ProjectRelationshipRegistry((first(), second()))
    message = str(error.value)
    assert "'a'" in message and "'b'" in message and keypart in message


def test_same_segment_id_cannot_belong_to_different_networks():
    first = rel(
        "segment-a",
        RelationshipType.CAD_SEGMENT_NETWORK,
        network_id="N1",
        cad_handle="H1",
        segment_ids=("SHARED-SEGMENT",),
    )
    second = rel(
        "segment-b",
        RelationshipType.CAD_SEGMENT_NETWORK,
        network_id="N2",
        cad_handle="H2",
        segment_ids=("SHARED-SEGMENT",),
    )
    with pytest.raises(RelationshipContractError) as error:
        ProjectRelationshipRegistry((first, second))
    message = str(error.value)
    assert "segment-a" in message and "segment-b" in message
    assert "SHARED-SEGMENT" in message


def test_duplicate_relationship_id_rejected():
    with pytest.raises(RelationshipContractError, match="Duplicate relationship ID"):
        ProjectRelationshipRegistry(
            (
                rel(
                    "same",
                    RelationshipType.ROOM_NETWORK,
                    room_id="R1",
                    network_id="N1",
                    system_id="S",
                ),
                rel(
                    "same",
                    RelationshipType.ROOM_NETWORK,
                    room_id="R2",
                    network_id="N2",
                    system_id="S",
                ),
            )
        )


def test_manual_provenance_required_only_for_manual_source():
    with pytest.raises(RelationshipContractError, match="actor and reason"):
        ProjectRelationship(
            "manual", RelationshipType.ROOM_NETWORK, room_id="R", network_id="N", system_id="S"
        )
    with pytest.raises(RelationshipContractError, match="actor and reason"):
        ProjectRelationship(
            "manual-actor",
            RelationshipType.ROOM_NETWORK,
            room_id="R",
            network_id="N",
            system_id="S",
            actor="Ali",
        )
    for source in (RelationshipSource.AUTOMATIC, RelationshipSource.IMPORTED):
        assert ProjectRelationship(
            "ok-" + source.value,
            RelationshipType.ROOM_NETWORK,
            source=source,
            room_id="R",
            network_id="N",
            system_id="S",
        )


def test_registry_mutations_are_immutable_and_validate():
    first = rel("r1", RelationshipType.ROOM_NETWORK, room_id="R", network_id="N", system_id="S")
    second = rel(
        "r2", RelationshipType.ROOM_INDOOR_UNIT, room_id="R2", indoor_unit_id="IU", system_id="S"
    )
    base = ProjectRelationshipRegistry((first,))
    added = base.with_relationship(second)
    assert len(base.relationships) == 1 and len(added.relationships) == 2
    replacement = rel(
        "r1", RelationshipType.ROOM_NETWORK, room_id="R", network_id="N2", system_id="S"
    )
    replaced = base.with_replaced(replacement)
    assert base.get("r1").network_id == "N" and replaced.get("r1").network_id == "N2"
    assert len(added.without("r2").relationships) == 1
    stale = base.with_status("r1", RelationshipStatus.STALE, stale_reasons=("changed",))
    with pytest.raises(RelationshipContractError, match="actor and reason"):
        stale.with_status("r1", RelationshipStatus.RESOLVED)
    resolved = stale.with_status("r1", RelationshipStatus.RESOLVED, actor="Ali", reason="reviewed")
    assert resolved.get("r1").status is RelationshipStatus.RESOLVED
    assert base.get("r1").status is RelationshipStatus.RESOLVED
    with pytest.raises(RelationshipContractError, match="Unknown"):
        base.without("missing")
    with pytest.raises(RelationshipContractError, match="Unknown"):
        base.with_status("missing", RelationshipStatus.INVALID)


def test_status_history_records_utc_events_and_survives_registry_round_trip():
    initial = ProjectRelationship(
        "history",
        RelationshipType.ROOM_NETWORK,
        source=RelationshipSource.MANUAL,
        room_id="R",
        network_id="N",
        system_id="S",
        actor="Creator",
        reason="Initial assignment",
    )
    registry = ProjectRelationshipRegistry((initial,))
    local_time = datetime(2026, 12, 8, 17, 30, tzinfo=timezone(timedelta(hours=2)))
    stale = registry.with_status(
        "history",
        RelationshipStatus.STALE,
        stale_reasons=("CAD geometry changed",),
        actor="cad-import",
        reason="Reimport changed the source signature.",
        timestamp=local_time,
    )
    first_event = stale.get("history").status_history[0]
    assert first_event.previous_status is RelationshipStatus.RESOLVED
    assert first_event.new_status is RelationshipStatus.STALE
    assert first_event.timestamp == datetime(2026, 12, 8, 15, 30, tzinfo=timezone.utc)
    assert first_event.actor == "cad-import"
    assert first_event.reason == "Reimport changed the source signature."
    assert first_event.stale_reasons == ("CAD geometry changed",)

    resolved = stale.with_status(
        "history",
        RelationshipStatus.RESOLVED,
        actor="Ali",
        reason="Reviewed and accepted the updated geometry.",
        timestamp=datetime(2026, 12, 8, 16, 0, tzinfo=timezone.utc),
    )
    second_event = resolved.get("history").status_history[1]
    assert second_event.stale_reasons == ("CAD geometry changed",)
    changed_again = resolved.with_status(
        "history",
        RelationshipStatus.STALE,
        stale_reasons=("CAD geometry changed again",),
        timestamp=datetime(2026, 12, 8, 16, 30, tzinfo=timezone.utc),
    )
    assert len(changed_again.get("history").status_history) == 3
    assert changed_again.get("history").status_history[-1].previous_status is (
        RelationshipStatus.RESOLVED
    )
    restored = ProjectRelationshipRegistry.from_dict(changed_again.to_dict())
    assert restored.to_dict() == changed_again.to_dict()
    assert len(restored.get("history").status_history) == 3
    assert restored.get("history").actor == "Creator"
    assert restored.get("history").reason == "Initial assignment"


def test_status_history_events_are_immutable_and_same_status_calls_are_idempotent():
    initial = rel(
        "repeat",
        RelationshipType.ROOM_NETWORK,
        room_id="R",
        network_id="N",
        system_id="S",
    )
    registry = ProjectRelationshipRegistry((initial,))
    timestamp = datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc)
    stale = registry.with_status(
        "repeat",
        RelationshipStatus.STALE,
        stale_reasons=["deleted in source"],
        timestamp=timestamp,
    )
    event = stale.get("repeat").status_history[0]
    with pytest.raises((AttributeError, TypeError)):
        event.reason = "mutated"
    with pytest.raises(AttributeError):
        event.stale_reasons.append("mutated")

    repeated = stale.with_status("repeat", RelationshipStatus.STALE, timestamp=timestamp)
    assert repeated is stale
    assert len(repeated.get("repeat").status_history) == 1


@pytest.mark.parametrize("missing", ["actor", "reason"])
def test_resolving_transition_requires_both_actor_and_reason(missing):
    initial = rel(
        "resolve-required",
        RelationshipType.ROOM_NETWORK,
        room_id="R",
        network_id="N",
        system_id="S",
    )
    stale = ProjectRelationshipRegistry((initial,)).with_status(
        "resolve-required", RelationshipStatus.STALE, stale_reasons=("review",)
    )
    values = {"actor": "Ali", "reason": "Reviewed"}
    values.pop(missing)
    with pytest.raises(RelationshipContractError, match="actor and reason"):
        stale.with_status("resolve-required", RelationshipStatus.RESOLVED, **values)


def test_status_history_rejects_naive_timestamps_and_same_status_events():
    with pytest.raises(RelationshipContractError, match="timezone-aware"):
        RelationshipStatusEvent(
            relationship_id="invalid-time",
            previous_status=RelationshipStatus.RESOLVED,
            new_status=RelationshipStatus.STALE,
            timestamp=datetime(2026, 12, 8, 15, 0),
            stale_reasons=("changed",),
        )
    with pytest.raises(RelationshipContractError, match="actual transition"):
        RelationshipStatusEvent(
            relationship_id="no-transition",
            previous_status=RelationshipStatus.STALE,
            new_status=RelationshipStatus.STALE,
            timestamp=datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc),
            stale_reasons=("changed",),
        )


def test_legacy_relationship_payload_without_history_loads_with_empty_history():
    payload = examples()[0].to_dict()
    payload.pop("status_history")
    legacy = ProjectRelationship.from_dict(payload)
    assert legacy.status_history == ()
    assert legacy.to_dict()["status_history"] == []


def test_invalid_status_history_payloads_are_rejected_without_silent_loss():
    payload = examples()[0].to_dict()
    payload["status_history"] = None
    with pytest.raises(RelationshipContractError, match="status_history must be an array"):
        ProjectRelationship.from_dict(payload)

    payload = examples()[0].to_dict()
    payload["status_history"] = [
        {
            "relationship_id": payload["relationship_id"],
            "previous_status": "resolved",
            "new_status": "stale",
            "timestamp": "2026-12-08T15:00:00",
            "stale_reasons": ["changed"],
        }
    ]
    with pytest.raises(RelationshipContractError, match="timezone-aware"):
        ProjectRelationship.from_dict(payload)

    registry = ProjectRelationshipRegistry((examples()[0],))
    stale = registry.with_status("room-unit", RelationshipStatus.STALE, stale_reasons=("changed",))
    resolved = stale.with_status(
        "room-unit", RelationshipStatus.RESOLVED, actor="Ali", reason="Reviewed"
    )
    payload = resolved.get("room-unit").to_dict()
    payload["status_history"][1]["previous_status"] = "unresolved"
    with pytest.raises(RelationshipContractError, match="contiguous"):
        ProjectRelationship.from_dict(payload)


def test_metadata_validation_copy_and_nonmapping_contract_error():
    nested = {"a": {"b": [1]}}
    relationship = rel(
        "meta",
        RelationshipType.ROOM_NETWORK,
        room_id="R",
        network_id="N",
        system_id="S",
        metadata=nested,
    )
    nested["a"]["b"].append(2)
    assert relationship.to_dict()["metadata"] == {"a": {"b": [1]}}
    for metadata in ([], {1: "x"}, {"nan": float("nan")}, {"set": {1}}):
        with pytest.raises(RelationshipContractError):
            rel(
                "bad",
                RelationshipType.ROOM_NETWORK,
                room_id="R",
                network_id="N",
                system_id="S",
                metadata=metadata,
            )
    data = relationship.to_dict()
    data["metadata"] = []
    with pytest.raises(RelationshipContractError):
        ProjectRelationship.from_dict(data)


def test_metadata_is_immutable_json_serializable_and_round_trips():
    relationship = rel(
        "immutable-meta",
        RelationshipType.ROOM_NETWORK,
        room_id="R",
        network_id="N",
        system_id="S",
        metadata={"nested": {"items": [1, {"ok": True}]}},
    )
    with pytest.raises(TypeError):
        relationship.metadata["new"] = "value"
    payload = relationship.to_dict()
    assert type(payload["metadata"]) is dict
    json.dumps(payload["metadata"])
    payload["metadata"]["nested"]["items"].append(2)
    assert relationship.to_dict()["metadata"]["nested"]["items"] == [1, {"ok": True}]
    changed = replace(relationship, status=RelationshipStatus.STALE, stale_reasons=("review",))
    assert changed.metadata == relationship.metadata
    restored = ProjectRelationship.from_dict(relationship.to_dict())
    assert restored == relationship
    assert restored.metadata == relationship.metadata


def test_metadata_is_recursively_immutable_and_to_dict_is_detached():
    source = {"nested": {"items": [{"values": [1, {"ok": True}]}]}}
    relationship = rel(
        "deep-meta",
        RelationshipType.ROOM_NETWORK,
        room_id="R",
        network_id="N",
        system_id="S",
        metadata=source,
    )
    source["nested"]["items"][0]["values"].append("external mutation")
    assert relationship.metadata["nested"]["items"][0]["values"] == (1, {"ok": True})

    with pytest.raises(TypeError):
        relationship.metadata["nested"]["new"] = "value"
    with pytest.raises(TypeError):
        relationship.metadata["nested"]["items"][0]["new"] = "value"
    with pytest.raises(AttributeError):
        relationship.metadata["nested"]["items"].append("value")
    with pytest.raises(AttributeError):
        relationship.metadata["nested"]["items"][0]["values"].append("value")

    detached = relationship.to_dict()
    detached["metadata"]["nested"]["items"][0]["values"].append("detached mutation")
    assert relationship.metadata["nested"]["items"][0]["values"] == (1, {"ok": True})
    json.dumps(detached["metadata"], allow_nan=False)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_metadata_rejects_all_non_finite_numbers(value):
    with pytest.raises(RelationshipContractError):
        rel(
            "non-finite",
            RelationshipType.ROOM_NETWORK,
            room_id="R",
            network_id="N",
            system_id="S",
            metadata={"nested": [value]},
        )


def test_metadata_rejects_cyclic_values_as_contract_errors():
    cyclic = []
    cyclic.append(cyclic)
    with pytest.raises(RelationshipContractError, match="cyclic"):
        rel(
            "cyclic",
            RelationshipType.ROOM_NETWORK,
            room_id="R",
            network_id="N",
            system_id="S",
            metadata={"array": cyclic},
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"relationship_type": "not-real"},
        {"segment_ids": "SEG"},
        {"segment_ids": ["SEG", "SEG"]},
        {"mapping_revision": True},
        {"mapping_revision": -1},
        {"metadata": []},
        {"metadata": {"nan": float("nan")}},
        {"metadata": {"set": {1}}},
    ],
)
def test_malformed_from_dict_payloads_raise_contract_error(changes):
    source = examples()[4].to_dict()
    source.update(changes)
    with pytest.raises(RelationshipContractError):
        ProjectRelationship.from_dict(source)


@pytest.mark.parametrize("field", ["segment_ids", "stale_reasons"])
@pytest.mark.parametrize("value", ["SEG", b"SEG", {"A"}, 123, None])
def test_direct_construction_rejects_non_array_segment_and_stale_fields(field, value):
    with pytest.raises(
        RelationshipContractError,
        match="segment_ids and stale_reasons must be arrays",
    ):
        rel(
            "bad-array",
            RelationshipType.ROOM_NETWORK,
            room_id="R",
            network_id="N",
            system_id="S",
            **{field: value},
        )


@pytest.mark.parametrize("field", ["segment_ids", "stale_reasons"])
@pytest.mark.parametrize("value", ["SEG", b"SEG", {"A"}, 123, None])
def test_from_dict_rejects_non_array_segment_and_stale_fields(field, value):
    payload = examples()[0].to_dict()
    payload[field] = value
    with pytest.raises(
        RelationshipContractError,
        match="segment_ids and stale_reasons must be arrays",
    ):
        ProjectRelationship.from_dict(payload)


@pytest.mark.parametrize("value", [["A"], ("A",)])
def test_direct_construction_accepts_list_and_tuple_arrays(value):
    item = rel(
        "array-ok",
        RelationshipType.CAD_SEGMENT_NETWORK,
        network_id="N",
        cad_handle="H",
        segment_ids=value,
    )
    assert item.segment_ids == ("A",)
    with_reasons = rel(
        "reasons-ok",
        RelationshipType.ROOM_NETWORK,
        status=RelationshipStatus.STALE,
        room_id="R",
        network_id="N2",
        system_id="S",
        stale_reasons=value,
    )
    assert with_reasons.stale_reasons == ("A",)


def test_missing_fields_and_unknown_enums_raise_contract_error():
    with pytest.raises(RelationshipContractError):
        ProjectRelationship.from_dict({"relationship_type": "room_network"})
    data = examples()[0].to_dict()
    data["status"] = "nope"
    with pytest.raises(RelationshipContractError):
        ProjectRelationship.from_dict(data)


@pytest.mark.parametrize("field", ["status", "source"])
def test_from_dict_requires_explicit_status_and_source(field):
    payload = examples()[0].to_dict()
    del payload[field]
    with pytest.raises(RelationshipContractError):
        ProjectRelationship.from_dict(payload)


@pytest.mark.parametrize("value", [5, ["x"], "", "   "])
def test_project_key_invalid_values_rejected_in_constructor_and_deserializer(value):
    with pytest.raises(RelationshipContractError):
        ProjectRelationshipRegistry(project_key=value)
    payload = ProjectRelationshipRegistry.empty().to_dict()
    payload["project_key"] = value
    with pytest.raises(RelationshipContractError):
        ProjectRelationshipRegistry.from_dict(payload)


@pytest.mark.parametrize("value", [None, "project-1", " project-1 "])
def test_project_key_valid_values_are_preserved_exactly(value):
    registry = ProjectRelationshipRegistry.empty(project_key=value)
    assert registry.project_key == value
    restored = ProjectRelationshipRegistry.from_dict(registry.to_dict())
    assert restored.project_key == value


def test_lookups_cover_all_relationship_indexes():
    registry = ProjectRelationshipRegistry(examples())
    assert registry.for_room("R-1")[0].relationship_id == "room-terminal"
    assert registry.for_system("SYS-1")[0].relationship_id == "outdoor-unit"
    assert registry.for_indoor_unit("IU-1")[0].relationship_id == "room-unit"
    assert registry.for_component("OU-1")[0].relationship_id == "outdoor-unit"
    assert registry.for_air_terminal("DF-1")[0].relationship_id == "room-terminal"
    assert registry.for_cad_handle("H-S")[0].relationship_id == "segment-network"
    assert registry.for_network("N-1")[0].relationship_id == "segment-network"
    assert registry.for_terminal("T-2")[0].relationship_id == "terminal-network"
    assert registry.for_node("NODE-1")[0].relationship_id == "terminal-network"
    assert registry.for_segment("SEG-1")[0].relationship_id == "segment-network"


def test_diagnostics_sorted_by_explicit_severity_then_fields():
    diagnostics = (
        RelationshipDiagnostic("a", RelationshipSeverity.INFO, "Info"),
        RelationshipDiagnostic("z", RelationshipSeverity.WARNING, "Warning"),
        RelationshipDiagnostic("b", RelationshipSeverity.ERROR, "Error"),
    )
    registry = ProjectRelationshipRegistry(diagnostics=diagnostics)
    assert [x.severity for x in registry.diagnostics] == [
        RelationshipSeverity.ERROR,
        RelationshipSeverity.WARNING,
        RelationshipSeverity.INFO,
    ]


def test_empty_registry_and_duplicate_segment_ids():
    registry = ProjectRelationshipRegistry.empty(project_key="legacy-project")
    assert registry.to_dict() == {
        "contract": PROJECT_RELATIONSHIPS_CONTRACT,
        "project_key": "legacy-project",
        "relationships": [],
        "diagnostics": [],
    }
    with pytest.raises(RelationshipContractError, match="unique"):
        rel(
            "bad",
            RelationshipType.CAD_SEGMENT_NETWORK,
            network_id="N",
            cad_handle="H",
            segment_ids=("S", "S"),
        )


def test_without_drops_only_diagnostics_for_removed_relationship():
    first = rel("r1", RelationshipType.ROOM_NETWORK, room_id="R1", network_id="N1", system_id="S")
    second = rel("r2", RelationshipType.ROOM_NETWORK, room_id="R2", network_id="N2", system_id="S")
    diagnostics = (
        RelationshipDiagnostic("gone", RelationshipSeverity.ERROR, "Removed", "r1"),
        RelationshipDiagnostic("kept", RelationshipSeverity.WARNING, "Other", "r2"),
        RelationshipDiagnostic("global", RelationshipSeverity.INFO, "Global"),
    )
    registry = ProjectRelationshipRegistry((first, second), diagnostics=diagnostics)
    removed = registry.without("r1")
    assert [item.code for item in removed.diagnostics] == ["kept", "global"]
    replacement = rel(
        "r1", RelationshipType.ROOM_NETWORK, room_id="R1", network_id="N3", system_id="S"
    )
    assert registry.with_replaced(replacement).diagnostics == registry.diagnostics
    assert (
        registry.with_status("r1", RelationshipStatus.STALE, stale_reasons=("review",)).diagnostics
        == registry.diagnostics
    )


def test_cad_entity_assignment_requires_exactly_one_target():
    with pytest.raises(RelationshipContractError, match="exactly one target"):
        rel(
            "bad",
            RelationshipType.CAD_ENTITY_ASSIGNMENT,
            cad_handle="H",
            room_id="R",
            terminal_id="T",
        )

def test_shared_indoor_unit_cannot_be_owned_by_multiple_systems():
    first = rel(
        "room-unit-sys-1",
        RelationshipType.ROOM_INDOOR_UNIT,
        room_id="R-1",
        indoor_unit_id="IU-SHARED",
        system_id="SYS-1",
    )
    second_room_same_system = rel(
        "room-unit-sys-1-room-2",
        RelationshipType.ROOM_INDOOR_UNIT,
        room_id="R-2",
        indoor_unit_id="IU-SHARED",
        system_id="SYS-1",
    )
    # Sharing across rooms in one system remains valid.
    ProjectRelationshipRegistry((first, second_room_same_system))

    cross_system = rel(
        "room-unit-sys-2",
        RelationshipType.ROOM_INDOOR_UNIT,
        room_id="R-3",
        indoor_unit_id="IU-SHARED",
        system_id="SYS-2",
    )
    with pytest.raises(RelationshipContractError, match="cannot be assigned to systems"):
        ProjectRelationshipRegistry((first, second_room_same_system, cross_system))

def test_one_indoor_unit_can_serve_multiple_rooms_with_distinct_relationships():
    first_id = derive_relationship_id(
        RelationshipType.ROOM_INDOOR_UNIT,
        room_id="R1",
        indoor_unit_id="IU",
        system_id="S",
    )
    second_id = derive_relationship_id(
        RelationshipType.ROOM_INDOOR_UNIT,
        room_id="R2",
        indoor_unit_id="IU",
        system_id="S",
    )
    assert first_id != second_id

    first = rel(
        "room-unit-1",
        RelationshipType.ROOM_INDOOR_UNIT,
        room_id="R1",
        indoor_unit_id="IU",
        system_id="S",
    )
    second = rel(
        "room-unit-2",
        RelationshipType.ROOM_INDOOR_UNIT,
        room_id="R2",
        indoor_unit_id="IU",
        system_id="S",
    )
    registry = ProjectRelationshipRegistry((first, second))
    assert len(registry.for_indoor_unit("IU")) == 2
