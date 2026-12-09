"""Adapters from persisted project state to verified CAD export evidence."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
import math
from pathlib import Path

from duct_design.cad.io import import_dxf
from integration.project_cad_export import (
    VerifiedCadDrawingContext,
    VerifiedSpatialPlacement,
)
from integration.project_relationships import (
    AirTerminalKind,
    ProjectRelationshipRegistry,
    RelationshipStatus,
    RelationshipType,
)
from integration.project_room_service import ProjectRoomService


@dataclass(frozen=True)
class ProjectCadExportSources:
    cad_drawings: tuple[VerifiedCadDrawingContext, ...]
    verified_placements: tuple[VerifiedSpatialPlacement, ...]
    unavailable: tuple[str, ...] = ()


def _relationships_for_terminal(
    registry: ProjectRelationshipRegistry,
    *,
    terminal_id: str,
    room_id: str,
    system_id: str,
    kind: AirTerminalKind,
) -> tuple[object, ...]:
    return tuple(
        relationship
        for relationship in registry.relationships
        if relationship.relationship_type is RelationshipType.ROOM_TERMINAL
        and relationship.status is RelationshipStatus.RESOLVED
        and relationship.air_terminal_id == terminal_id
        and relationship.room_id == room_id
        and relationship.system_id == system_id
        and relationship.air_terminal_kind is kind
    )


def _layout_placements(
    *,
    cart: Mapping[str, Mapping[str, object]],
    project_room_service: ProjectRoomService,
    project_relationships: ProjectRelationshipRegistry,
    unavailable: list[str],
) -> tuple[VerifiedSpatialPlacement, ...]:
    rooms_by_id = {
        room.project_room_id: room
        for room in project_room_service.list_all_rooms()
    }
    placements: list[VerifiedSpatialPlacement] = []
    seen: set[tuple[str, str, str, str | None]] = set()

    def add_placement(
        *,
        entity_type: str,
        entity_id: object,
        system_id: str,
        room_id: str,
        row: Mapping[str, object],
    ) -> None:
        if row.get("placement_verified") is not True:
            unavailable.append(
                f"{entity_type} {entity_id!r} has no explicit persisted placement confirmation."
            )
            return
        if (
            row.get("canonical_room_id", room_id) != room_id
            or row.get("geometry_revision") != rooms_by_id[room_id].geometry_revision
        ):
            unavailable.append(
                f"{entity_type} {entity_id!r} does not match the current canonical room revision."
            )
            return
        x_m, y_m = row.get("x_m"), row.get("y_m")
        if (
            not isinstance(x_m, (int, float))
            or isinstance(x_m, bool)
            or not isinstance(y_m, (int, float))
            or isinstance(y_m, bool)
            or not math.isfinite(float(x_m))
            or not math.isfinite(float(y_m))
        ):
            unavailable.append(
                f"{entity_type} {entity_id!r} has no finite persisted metre coordinates."
            )
            return
        rotation = None
        if row.get("rotation_verified") is True:
            raw_rotation = row.get("rotation_deg")
            if (
                isinstance(raw_rotation, (int, float))
                and not isinstance(raw_rotation, bool)
                and math.isfinite(float(raw_rotation))
            ):
                rotation = float(raw_rotation)
            else:
                unavailable.append(
                    f"{entity_type} {entity_id!r} marks rotation verified but has no finite rotation."
                )
        key = (entity_type, str(entity_id), system_id, room_id)
        if key in seen:
            unavailable.append(
                f"{entity_type} {entity_id!r} has duplicate persisted placement evidence."
            )
            return
        seen.add(key)
        placements.append(VerifiedSpatialPlacement(
            entity_type=entity_type,
            entity_id=str(entity_id),
            system_id=system_id,
            room_id=room_id,
            x_m=float(x_m),
            y_m=float(y_m),
            rotation_deg=rotation,
            anchor=row.get("anchor") if isinstance(row.get("anchor"), str) else None,
            source="persisted_room_layout",
        ))

    for system_key, cart_item in cart.items():
        if not isinstance(system_key, str) or not isinstance(cart_item, Mapping):
            continue
        system_id = cart_item.get("system_id", system_key)
        layout = cart_item.get("cad_room_data")
        if not isinstance(system_id, str) or not isinstance(layout, Mapping):
            continue
        room_id = layout.get("canonical_room_id")
        room = rooms_by_id.get(room_id) if isinstance(room_id, str) else None
        if (
            room is None
            or room.system_id != system_id
            or cart_item.get("canonical_room_id") != room_id
            or layout.get("geometry_revision") != room.geometry_revision
        ):
            unavailable.append(
                f"Room layout for system {system_id!r} has no matching current canonical room."
            )
            continue
        errors = layout.get("layout_validation_errors", ())
        if (
            layout.get("layout_stale") is not False
            or not isinstance(errors, (list, tuple))
            or errors
        ):
            unavailable.append(
                f"Room layout for canonical room {room_id!r} is stale or has validation errors."
            )
            continue
        if room.downstream_placement_supported is not True:
            unavailable.append(
                f"Canonical room {room_id!r} is not approved for downstream placement."
            )
            continue

        indoor_unit_id = cart_item.get("indoor_unit_id")
        indoor_rows = layout.get("indoor_units", ())
        if isinstance(indoor_rows, (list, tuple)):
            for row in indoor_rows:
                if not isinstance(row, Mapping):
                    continue
                if row.get("indoor_unit_id") != indoor_unit_id:
                    continue
                if isinstance(indoor_unit_id, str) and indoor_unit_id.strip():
                    add_placement(
                        entity_type="indoor_unit",
                        entity_id=indoor_unit_id,
                        system_id=system_id,
                        room_id=room_id,
                        row=row,
                    )

        for field, kind in (
            ("diffusers", AirTerminalKind.DIFFUSER),
            ("returns", AirTerminalKind.RETURN_GRILLE),
        ):
            rows = layout.get(field, ())
            if not isinstance(rows, (list, tuple)):
                continue
            for row in rows:
                if not isinstance(row, Mapping):
                    continue
                terminal_id = row.get("id")
                if not isinstance(terminal_id, str) or not terminal_id.strip():
                    continue
                relationships = _relationships_for_terminal(
                    project_relationships,
                    terminal_id=terminal_id,
                    room_id=room_id,
                    system_id=system_id,
                    kind=kind,
                )
                if len(relationships) != 1:
                    unavailable.append(
                        f"Air terminal {terminal_id!r} lacks one exact resolved canonical relationship."
                    )
                    continue
                add_placement(
                    entity_type="air_terminal",
                    entity_id=terminal_id,
                    system_id=system_id,
                    room_id=room_id,
                    row=row,
                )
    return tuple(sorted(
        placements,
        key=lambda item: (
            item.entity_type,
            item.entity_id,
            item.system_id,
            item.room_id or "",
        ),
    ))


def _drawing_contexts(
    *,
    cad_source_path: str | Path | None,
    cad_target_units: str | None,
    project_relationships: ProjectRelationshipRegistry,
    unavailable: list[str],
) -> tuple[VerifiedCadDrawingContext, ...]:
    groups: dict[str, list[object]] = {}
    for relationship in project_relationships.relationships:
        if (
            relationship.status is not RelationshipStatus.RESOLVED
            or relationship.cad_handle is None
        ):
            continue
        metadata = relationship.metadata
        drawing_id = metadata.get("cad_drawing_id")
        if not isinstance(drawing_id, str) or not drawing_id.strip():
            unavailable.append(
                f"CAD relationship {relationship.relationship_id!r} has no explicit drawing identity."
            )
            continue
        groups.setdefault(drawing_id, []).append(relationship)

    if not groups:
        return ()
    if cad_source_path is None:
        unavailable.append(
            "Resolved CAD relationships have no persisted drawing source path."
        )
        return ()
    if not isinstance(cad_target_units, str) or not cad_target_units.strip():
        unavailable.append(
            "Resolved CAD relationships have no confirmed target units."
        )
        return ()

    source_path = Path(cad_source_path).expanduser()
    try:
        source_bytes = source_path.read_bytes()
        digest = sha256(source_bytes).hexdigest()
        cad_import = import_dxf(source_path, target_units=cad_target_units)
        if sha256(source_path.read_bytes()).hexdigest() != digest:
            unavailable.append(
                "The CAD source changed while its verified export context was being prepared."
            )
            return ()
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        unavailable.append(f"CAD drawing source could not be verified: {exc}")
        return ()

    contexts: list[VerifiedCadDrawingContext] = []
    for drawing_id, relationships in sorted(groups.items()):
        signatures = set()
        for relationship in relationships:
            metadata = relationship.metadata
            session_id = metadata.get("cad_session_id")
            revision = metadata.get("cad_revision")
            fingerprint = metadata.get("cad_import_fingerprint")
            signatures.add((
                session_id,
                revision,
                fingerprint,
                relationship.import_fingerprint,
            ))
        if len(signatures) != 1:
            unavailable.append(
                f"CAD drawing {drawing_id!r} has conflicting persisted revision or session evidence."
            )
            continue
        session_id, revision, fingerprint, relationship_fingerprint = next(iter(signatures))
        if (
            not isinstance(session_id, str)
            or not session_id.strip()
            or not isinstance(revision, str)
            or not revision.strip()
            or not isinstance(fingerprint, str)
            or fingerprint != relationship_fingerprint
            or fingerprint != digest
        ):
            unavailable.append(
                f"CAD drawing {drawing_id!r} lacks a matching current revision and fingerprint."
            )
            continue
        contexts.append(VerifiedCadDrawingContext(
            drawing_id=drawing_id,
            session_id=session_id,
            drawing_revision=revision,
            import_fingerprint=fingerprint,
            cad_import=cad_import,
        ))
    return tuple(contexts)


def build_project_cad_export_sources(
    *,
    cad_source_path: str | Path | None,
    cad_target_units: str | None,
    project_room_service: ProjectRoomService,
    project_relationships: ProjectRelationshipRegistry,
    cart: Mapping[str, Mapping[str, object]],
) -> ProjectCadExportSources:
    """Build only source evidence that matches the persisted project identities."""
    if not isinstance(project_room_service, ProjectRoomService):
        raise TypeError("project_room_service must be a ProjectRoomService.")
    if not isinstance(project_relationships, ProjectRelationshipRegistry):
        raise TypeError("project_relationships must be a ProjectRelationshipRegistry.")
    if not isinstance(cart, Mapping):
        raise TypeError("cart must be a mapping.")
    unavailable: list[str] = []
    return ProjectCadExportSources(
        cad_drawings=_drawing_contexts(
            cad_source_path=cad_source_path,
            cad_target_units=cad_target_units,
            project_relationships=project_relationships,
            unavailable=unavailable,
        ),
        verified_placements=_layout_placements(
            cart=cart,
            project_room_service=project_room_service,
            project_relationships=project_relationships,
            unavailable=unavailable,
        ),
        unavailable=tuple(sorted(set(unavailable))),
    )


__all__ = [
    "ProjectCadExportSources",
    "build_project_cad_export_sources",
]
