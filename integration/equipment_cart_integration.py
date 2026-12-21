"""P4.1 Equipment selection, cart confirmation, and project relationship integration.

This module connects the existing equipment selection service, cart records,
canonical rooms, Indoor Unit identities, Outdoor Unit project components, and
P2 ProjectRelationshipRegistry inside a single transactional boundary.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
import math
from typing import Any, Mapping, Sequence

from airflow_utils import convert_airflow, normalize_airflow_unit
from entity_identity import ensure_indoor_unit_ids, new_entity_id
from equipment_selection.persistence import ConfirmedSelection
from integration.dependency_invalidation import (
    graph_for_persistence,
    invalidate_downstream,
    mark_current,
)
from integration.project_relationships import (
    ProjectRelationship,
    ProjectRelationshipRegistry,
    RelationshipSource,
    RelationshipStatus,
    RelationshipType,
)
from integration.project_room_service import ProjectRoomService
from project_components import OutdoorUnitPlacement, normalize_project_components


class EquipmentCartError(ValueError):
    """Raised when equipment staging, confirmation, or relationship registration fails."""


_CART_EQUIPMENT_FIELDS = frozenset({
    "system", "model", "catalog", "table_prefix", "class_kbtu",
    "rated_capacity", "indoor_model", "outdoor_model", "indoor_dims",
    "outdoor_dims", "power_supply", "heating_btu", "sound_dba", "eer",
    "total_btu", "sensible_btu", "cfm", "required_cfm", "required_airflow_cfm",
    "design_cfm", "room_required_airflow_cfm", "room_design_airflow_cfm",
    "available_unit_cfm", "equipment_airflow_cfm", "catalog_airflow_cfm",
    "selected_operating_airflow_cfm", "diffuser_design_airflow_cfm",
    "airflow_unit", "equipment_served_systems", "available_unit_cfm_status",
    "airflow_source", "airflow_provenance", "airflow_esp_inwg",
    "available_esp_provenance", "catalog_max_esp_inwg", "esp_provenance",
    "requested_esp_inwg", "fan_speed_resolved", "selected_units", "esp",
    "outdoor", "fan", "status", "combined_sens", "combined_cfm", "units",
    "floor_area_ft2", "selection_confirmed", "equipment_confirmation_status",
    "confirmed_selection_id", "equipment_id", "indoor_unit_id",
    "outdoor_component_id", "canonical_room_id", "catalog_id", "catalog_version",
    "catalog_sha256", "manufacturer", "category",
})


@dataclass
class ProjectEquipmentContext:
    """Mutable view over existing authoritative project containers (no duplicate store)."""

    cart: dict[str, dict[str, Any]]
    confirmed_selections: dict[tuple[str, str], ConfirmedSelection]
    project_components: dict[str, list[dict[str, Any]]]
    project_relationships: ProjectRelationshipRegistry
    project_room_service: ProjectRoomService
    unified_dependencies: dict[str, dict[str, Any]]
    project_key: str | None = None
    cad_drawings: tuple[Any, ...] = ()


def _finite_positive(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    return numeric if math.isfinite(numeric) and numeric > 0 else None


def _snapshot(ctx: ProjectEquipmentContext) -> dict[str, Any]:
    return {
        "cart": deepcopy(ctx.cart),
        "confirmed_selections": dict(ctx.confirmed_selections),
        "project_components": deepcopy(ctx.project_components),
        "project_relationships": ctx.project_relationships,
        "room_snapshot": ctx.project_room_service.create_snapshot(),
        "unified_dependencies": deepcopy(ctx.unified_dependencies),
    }


def _restore(ctx: ProjectEquipmentContext, snap: Mapping[str, Any]) -> None:
    ctx.cart.clear()
    ctx.cart.update(deepcopy(snap["cart"]))
    ctx.confirmed_selections.clear()
    ctx.confirmed_selections.update(snap["confirmed_selections"])
    ctx.project_components.clear()
    ctx.project_components.update(deepcopy(snap["project_components"]))
    ctx.project_relationships = snap["project_relationships"]
    ctx.project_room_service.restore_snapshot(snap["room_snapshot"])
    ctx.unified_dependencies.clear()
    ctx.unified_dependencies.update(deepcopy(snap["unified_dependencies"]))


def _merge_cart_record(
    cart: dict[str, dict[str, Any]],
    system_name: str,
    replacement: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    previous = cart.get(system_name)
    previous = dict(previous) if isinstance(previous, Mapping) else {}
    preserved = {
        key: value
        for key, value in previous.items()
        if key not in _CART_EQUIPMENT_FIELDS
    }
    preserved.update(deepcopy(dict(replacement)))
    cart[system_name] = preserved
    changed = {
        key: preserved[key]
        for key in replacement
        if previous.get(key) != preserved.get(key)
    }
    return previous, preserved, changed


def _known_indoor_unit_owners(ctx: ProjectEquipmentContext) -> dict[str, tuple[str, str | None]]:
    """Map indoor_unit_id -> (system_id, room_id) from authoritative containers."""
    owners: dict[str, tuple[str, str | None]] = {}
    for sys_id, item in ctx.cart.items():
        if not isinstance(item, Mapping):
            continue
        room_id = item.get("canonical_room_id") or item.get("room_id")
        iu_id = item.get("indoor_unit_id")
        if isinstance(iu_id, str) and iu_id.strip():
            owners[iu_id.strip()] = (str(sys_id), str(room_id) if room_id else None)
        cad_room = item.get("cad_room_data")
        if isinstance(cad_room, Mapping):
            cad_room_id = cad_room.get("canonical_room_id") or room_id
            for iu in cad_room.get("indoor_units") or ():
                if isinstance(iu, Mapping):
                    uid = iu.get("indoor_unit_id") or iu.get("id")
                    if isinstance(uid, str) and uid.strip():
                        owners[uid.strip()] = (
                            str(sys_id),
                            str(cad_room_id) if cad_room_id else None,
                        )
    for rel in ctx.project_relationships.relationships:
        if rel.relationship_type is RelationshipType.ROOM_INDOOR_UNIT and rel.indoor_unit_id:
            owners.setdefault(rel.indoor_unit_id, (str(rel.system_id or ""), rel.room_id))
    return owners


def _advance_project_equipment_dependency(
    ctx: ProjectEquipmentContext,
    *,
    reason: str,
    source_value: Any,
    invalidate: bool,
) -> None:
    graph = graph_for_persistence(ctx.unified_dependencies)
    revision = int(graph["equipment"].get("revision", 0)) + 1
    graph = mark_current(
        graph,
        "equipment",
        revision=revision,
        input_value=source_value,
        result_value=source_value,
    )
    if invalidate:
        graph = invalidate_downstream(
            graph, "equipment", source_revision=revision, reason=reason
        )
    ctx.unified_dependencies.clear()
    ctx.unified_dependencies.update(graph)


def _record_room_equipment_dependency(
    ctx: ProjectEquipmentContext,
    room_id: str,
    *,
    input_value: Any,
    result_value: Any,
    reason: str,
    invalidate_downstream_nodes: bool,
) -> None:
    if not room_id or ctx.project_room_service.find_room(room_id) is None:
        return
    state = ctx.project_room_service.dependency_state(room_id)
    revision = int(state["equipment"].get("revision", 0)) + 1
    upstream: dict[str, int] = {}
    for kind in ("geometry", "hap", "approval"):
        if state[kind]["status"] == "CURRENT":
            upstream[kind] = int(state[kind]["revision"])
    ctx.project_room_service.record_dependency(
        room_id,
        "equipment",
        revision=revision,
        input_value=input_value,
        result_value=result_value,
        upstream=upstream,
    )
    if invalidate_downstream_nodes:
        ctx.project_room_service.invalidate_dependencies(
            room_id,
            source="equipment",
            source_revision=revision,
            reason=reason,
        )


def stage_cart_equipment(
    ctx: ProjectEquipmentContext,
    system_name: str,
    record: Mapping[str, Any],
    *,
    replace_existing: bool = False,
) -> dict[str, Any]:
    """Add or update an explicitly UNCONFIRMED temporary item in the cart."""
    name = str(system_name or "").strip()
    if not name:
        raise EquipmentCartError("System / Zone name is required to stage equipment.")
    if not isinstance(record, Mapping):
        raise EquipmentCartError("Cart equipment record must be a mapping.")
    if not replace_existing and name in ctx.cart:
        raise EquipmentCartError(
            f"Cart already contains an equipment entry for system {name!r}; "
            "explicitly replace or remove it before adding another."
        )
    raw_unit = record.get("airflow_unit", "CFM")
    try:
        canonical_unit = normalize_airflow_unit(raw_unit)
    except ValueError as exc:
        raise EquipmentCartError(str(exc)) from exc

    catalog_airflow = _finite_positive(
        record.get("catalog_airflow_cfm", record.get("equipment_airflow_cfm", record.get("available_unit_cfm")))
    )
    if catalog_airflow is not None and canonical_unit != "CFM":
        catalog_airflow = convert_airflow(catalog_airflow, canonical_unit, "CFM")

    staged = dict(deepcopy(dict(record)))
    staged.update({
        "system": name,
        "selection_confirmed": False,
        "equipment_confirmation_status": "unconfirmed",
        "confirmed_selection_id": None,
        "catalog_airflow_cfm": catalog_airflow,
        "selected_operating_airflow_cfm": _finite_positive(
            staged.get("selected_operating_airflow_cfm")
        ) or catalog_airflow,
        "equipment_airflow_cfm": catalog_airflow,
        "available_unit_cfm": catalog_airflow,
        "airflow_unit": "CFM",
    })
    _, preserved, _ = _merge_cart_record(ctx.cart, name, staged)
    return preserved


def validate_equipment_confirmation(
    ctx: ProjectEquipmentContext,
    selection: ConfirmedSelection,
    *,
    indoor_unit_id: str | None = None,
    outdoor_unit: OutdoorUnitPlacement | Mapping[str, Any] | None = None,
    outdoor_component_id: str | None = None,
    served_room_ids: Sequence[str] = (),
    replace_existing: bool = False,
) -> dict[str, Any]:
    """Validate all P4.1 identity, airflow, room, and ownership invariants."""
    if not isinstance(selection, ConfirmedSelection):
        raise EquipmentCartError("Confirmed equipment must be a ConfirmedSelection.")
    if not str(selection.equipment_id or "").strip():
        raise EquipmentCartError(
            f"Selection {selection.selection_id!r} has no stable equipment_id."
        )
    system_id = str(selection.system_id or "").strip()
    room_id = str(selection.room_id or "").strip()
    if not system_id or not room_id:
        raise EquipmentCartError("Confirmed selection requires non-empty system_id and room_id.")

    catalog_cfm = _finite_positive(selection.catalog_airflow_cfm)
    if catalog_cfm is None:
        raise EquipmentCartError(
            f"Equipment {selection.model!r} ({selection.equipment_id}) has no valid positive "
            "catalog airflow (CFM). Cooling capacity cannot be substituted for airflow."
        )
    if selection.required_airflow_cfm is not None and _finite_positive(selection.required_airflow_cfm) is None:
        raise EquipmentCartError("Confirmed selection required_airflow_cfm must be positive when provided.")

    if not replace_existing and selection.key in ctx.confirmed_selections:
        existing = ctx.confirmed_selections[selection.key]
        if existing.selection_id != selection.selection_id:
            raise EquipmentCartError(
                f"Confirmed selection already exists for system {system_id!r}, room {room_id!r}; "
                "use replace to supersede it."
            )
    if not replace_existing:
        for existing in ctx.confirmed_selections.values():
            if existing.selection_id == selection.selection_id and existing.key != selection.key:
                raise EquipmentCartError(
                    f"Duplicate selection_id {selection.selection_id!r} for another system/room."
                )

    rooms_to_check = tuple(dict.fromkeys(
        str(r).strip() for r in (served_room_ids or (room_id,)) if str(r).strip()
    ))
    canonical_rooms = []
    if ctx.project_room_service.has_rooms:
        for rid in rooms_to_check:
            canonical = ctx.project_room_service.require_ready_for_calculation(
                rid,
                expected_system_id=system_id,
                expected_project_key=ctx.project_key,
            )
            canonical_rooms.append(canonical)
    else:
        for rid in rooms_to_check:
            if ctx.project_room_service.find_room(rid) is not None:
                canonical = ctx.project_room_service.require_ready_for_calculation(
                    rid,
                    expected_system_id=system_id,
                    expected_project_key=ctx.project_key,
                )
                canonical_rooms.append(canonical)

    resolved_iu_id = str(indoor_unit_id).strip() if indoor_unit_id else ""
    if not resolved_iu_id:
        existing_cart = ctx.cart.get(system_id, {})
        existing_rel = [
            rel for rel in ctx.project_relationships.for_room(room_id)
            if rel.relationship_type is RelationshipType.ROOM_INDOOR_UNIT
            and rel.system_id == system_id
        ]
        if existing_rel:
            resolved_iu_id = str(existing_rel[0].indoor_unit_id or "")
        elif isinstance(existing_cart.get("indoor_unit_id"), str) and existing_cart["indoor_unit_id"].strip():
            resolved_iu_id = existing_cart["indoor_unit_id"].strip()
        else:
            cad_room = existing_cart.get("cad_room_data") if isinstance(existing_cart, Mapping) else None
            if isinstance(cad_room, Mapping) and cad_room.get("indoor_units"):
                first = cad_room["indoor_units"][0]
                if isinstance(first, Mapping):
                    resolved_iu_id = str(first.get("indoor_unit_id") or first.get("id") or "").strip()
    if not resolved_iu_id:
        resolved_iu_id = new_entity_id()

    owners = _known_indoor_unit_owners(ctx)
    if resolved_iu_id in owners:
        owner_sys, owner_room = owners[resolved_iu_id]
        if owner_sys != system_id or (owner_room is not None and owner_room != room_id):
            raise EquipmentCartError(
                f"Indoor Unit ID {resolved_iu_id!r} already belongs to system {owner_sys!r} / room {owner_room!r}."
            )
        if not replace_existing and selection.key in ctx.confirmed_selections:
            raise EquipmentCartError(
                f"Indoor Unit ID {resolved_iu_id!r} is already confirmed; use replace to update."
            )

    resolved_outdoor_id: str | None = None
    if outdoor_unit is not None:
        if isinstance(outdoor_unit, OutdoorUnitPlacement):
            placement = outdoor_unit
        elif isinstance(outdoor_unit, Mapping):
            try:
                placement = OutdoorUnitPlacement.from_dict(outdoor_unit)
            except (KeyError, TypeError, ValueError) as exc:
                raise EquipmentCartError(f"Invalid Outdoor Unit placement: {exc}") from exc
        else:
            raise EquipmentCartError("outdoor_unit must be an OutdoorUnitPlacement or mapping.")
        resolved_outdoor_id = placement.component_id
        if outdoor_component_id and str(outdoor_component_id).strip() != resolved_outdoor_id:
            raise EquipmentCartError(
                f"outdoor_component_id {outdoor_component_id!r} conflicts with outdoor_unit.component_id {resolved_outdoor_id!r}."
            )
        if len(placement.connected_indoor_unit_ids) != len(set(placement.connected_indoor_unit_ids)):
            raise EquipmentCartError(
                f"Outdoor Unit {resolved_outdoor_id!r} has duplicate connected_indoor_unit_ids."
            )
        for conn_id in placement.connected_indoor_unit_ids:
            if not str(conn_id).strip():
                raise EquipmentCartError(
                    f"Outdoor Unit {resolved_outdoor_id!r} contains an empty connected indoor unit ID."
                )
            if conn_id != resolved_iu_id and conn_id not in owners:
                raise EquipmentCartError(
                    f"Outdoor Unit {resolved_outdoor_id!r} references unknown Indoor Unit ID {conn_id!r}."
                )
            if conn_id in owners and owners[conn_id][0] != system_id:
                raise EquipmentCartError(
                    f"Outdoor Unit {resolved_outdoor_id!r} cannot connect Indoor Unit {conn_id!r} from another system {owners[conn_id][0]!r}."
                )
    elif outdoor_component_id is not None:
        resolved_outdoor_id = str(outdoor_component_id).strip()
        if not resolved_outdoor_id:
            raise EquipmentCartError("outdoor_component_id cannot be blank when supplied.")
        existing_outdoor = {
            item.get("component_id"): item
            for item in (ctx.project_components.get("outdoor_units") or [])
            if isinstance(item, Mapping)
        }
        if resolved_outdoor_id not in existing_outdoor:
            raise EquipmentCartError(
                f"Outdoor Unit component_id {resolved_outdoor_id!r} is not registered in project_components.outdoor_units."
            )

    return {
        "indoor_unit_id": resolved_iu_id,
        "outdoor_component_id": resolved_outdoor_id,
        "rooms_to_check": rooms_to_check,
        "canonical_rooms": tuple(canonical_rooms),
        "catalog_airflow_cfm": catalog_cfm,
    }


def _sync_outdoor_unit_and_relationships(
    ctx: ProjectEquipmentContext,
    *,
    system_id: str,
    indoor_unit_id: str,
    previous_indoor_unit_id: str | None,
    outdoor_unit: OutdoorUnitPlacement | Mapping[str, Any] | None,
    outdoor_component_id: str | None,
    actor: str,
    reason: str,
) -> str | None:
    units_raw = list(ctx.project_components.get("outdoor_units") or [])
    by_id: dict[str, dict[str, Any]] = {}
    for item in units_raw:
        if isinstance(item, Mapping) and item.get("component_id"):
            by_id[str(item["component_id"])] = dict(item)

    # Remove stale link from previous indoor unit if it was replaced
    if previous_indoor_unit_id and previous_indoor_unit_id != indoor_unit_id:
        for comp in by_id.values():
            connected = [
                cid for cid in comp.get("connected_indoor_unit_ids", ())
                if cid != previous_indoor_unit_id
            ]
            comp["connected_indoor_unit_ids"] = connected
        for rel in list(ctx.project_relationships.for_indoor_unit(previous_indoor_unit_id)):
            if rel.relationship_type in {
                RelationshipType.ROOM_INDOOR_UNIT,
                RelationshipType.OUTDOOR_INDOOR_UNIT,
            }:
                ctx.project_relationships = ctx.project_relationships.without(rel.relationship_id)

    target_outdoor_id = outdoor_component_id
    if outdoor_unit is not None:
        placement = (
            outdoor_unit
            if isinstance(outdoor_unit, OutdoorUnitPlacement)
            else OutdoorUnitPlacement.from_dict(outdoor_unit)
        )
        connected = tuple(dict.fromkeys((*placement.connected_indoor_unit_ids, indoor_unit_id)))
        placement = replace(placement, connected_indoor_unit_ids=connected)
        by_id[placement.component_id] = placement.to_dict()
        target_outdoor_id = placement.component_id
    elif target_outdoor_id is not None:
        comp = by_id.get(target_outdoor_id)
        if comp is None:
            raise EquipmentCartError(
                f"Outdoor Unit component_id {target_outdoor_id!r} does not exist."
            )
        connected = list(dict.fromkeys([
            *(str(cid) for cid in comp.get("connected_indoor_unit_ids", ()) if str(cid).strip()),
            indoor_unit_id,
        ]))
        comp["connected_indoor_unit_ids"] = connected
        by_id[target_outdoor_id] = OutdoorUnitPlacement.from_dict(comp).to_dict()
    else:
        # Check if an existing outdoor unit already references this indoor_unit_id or previous_indoor_unit_id
        for comp_id, comp in by_id.items():
            conns = list(comp.get("connected_indoor_unit_ids", ()))
            if indoor_unit_id in conns or (previous_indoor_unit_id and previous_indoor_unit_id in conns):
                conns = [cid for cid in conns if cid != previous_indoor_unit_id]
                if indoor_unit_id not in conns:
                    conns.append(indoor_unit_id)
                comp["connected_indoor_unit_ids"] = conns
                target_outdoor_id = comp_id
                break

    # Validate normalized project_components against all known indoor unit IDs
    known_ids = set(_known_indoor_unit_owners(ctx).keys()) | {indoor_unit_id}
    normalized = normalize_project_components(
        {"outdoor_units": list(by_id.values())},
        known_ids,
        validate_indoor_references=True,
    )
    ctx.project_components.clear()
    ctx.project_components.update(normalized)

    if target_outdoor_id:
        rel = ProjectRelationship.create(
            RelationshipType.OUTDOOR_INDOOR_UNIT,
            status=RelationshipStatus.RESOLVED,
            source=RelationshipSource.MANUAL,
            component_id=target_outdoor_id,
            indoor_unit_id=indoor_unit_id,
            system_id=system_id,
            actor=actor,
            reason=reason,
            metadata=({"project_key": ctx.project_key} if ctx.project_key else {}),
        )
        existing = ctx.project_relationships.get(rel.relationship_id)
        if existing is None:
            ctx.project_relationships = ctx.project_relationships.with_relationship(rel)
        elif existing.to_dict() != rel.to_dict():
            ctx.project_relationships = ctx.project_relationships.with_replaced(rel)

    return target_outdoor_id


def confirm_equipment_selection(
    ctx: ProjectEquipmentContext,
    selection: ConfirmedSelection,
    *,
    indoor_unit_id: str | None = None,
    outdoor_unit: OutdoorUnitPlacement | Mapping[str, Any] | None = None,
    outdoor_component_id: str | None = None,
    served_room_ids: Sequence[str] = (),
    replace_existing: bool = False,
    actor: str = "user",
    reason: str = "Equipment selection confirmed",
) -> dict[str, Any]:
    """Transactionally confirm equipment, update cart, register components & relationships."""
    snap = _snapshot(ctx)
    try:
        validated = validate_equipment_confirmation(
            ctx,
            selection,
            indoor_unit_id=indoor_unit_id,
            outdoor_unit=outdoor_unit,
            outdoor_component_id=outdoor_component_id,
            served_room_ids=served_room_ids,
            replace_existing=replace_existing,
        )
        resolved_iu_id = validated["indoor_unit_id"]
        catalog_cfm = validated["catalog_airflow_cfm"]
        rooms_to_check = validated["rooms_to_check"]
        system_id = str(selection.system_id).strip()
        room_id = str(selection.room_id).strip()

        previous_cart = ctx.cart.get(system_id, {})
        previous_iu_id = (
            str(previous_cart.get("indoor_unit_id")).strip()
            if isinstance(previous_cart, Mapping) and previous_cart.get("indoor_unit_id")
            else None
        )
        had_existing = (
            selection.key in ctx.confirmed_selections
            or bool(isinstance(previous_cart, Mapping) and previous_cart.get("selection_confirmed"))
        )

        ctx.confirmed_selections[selection.key] = selection

        # Update cad_room_data indoor unit identity if layout exists
        cad_room = deepcopy(previous_cart.get("cad_room_data")) if isinstance(previous_cart, Mapping) else None
        if isinstance(cad_room, dict):
            units = list(cad_room.get("indoor_units") or [])
            if units and isinstance(units[0], dict):
                units[0]["indoor_unit_id"] = resolved_iu_id
                units[0].pop("id", None)
            elif not units:
                origin = cad_room.get("origin") or [0.0, 0.0]
                units = [{
                    "indoor_unit_id": resolved_iu_id,
                    "x_m": float(origin[0]) if len(origin) >= 2 else 0.0,
                    "y_m": float(origin[1]) if len(origin) >= 2 else 0.0,
                    "rotation_deg": 0.0,
                    "placement_verified": False,
                }]
            cad_room["indoor_units"] = units
            cad_room = ensure_indoor_unit_ids(cad_room)

        served_list = list(rooms_to_check) if len(rooms_to_check) > 1 else (
            list(previous_cart.get("equipment_served_systems") or [system_id])
            if isinstance(previous_cart, Mapping) and len(previous_cart.get("equipment_served_systems") or ()) > 1
            else [system_id]
        )

        design_cond = dict(selection.design_conditions or {})
        cat_rec = dict(selection.catalog_record or {})
        selection_contract = selection.downstream_contract()
        available_esp = selection_contract.get("available_esp_inwg")
        esp_val = float(available_esp) if available_esp is not None else None
        outdoor_db = int(float(design_cond.get("outdoor_db_c") or 43))
        fan_speed = str(cat_rec.get("fan_speed") or design_cond.get("fan_speed") or "High")

        cart_payload: dict[str, Any] = {
            "system": system_id,
            "system_id": system_id,
            "model": selection.model,
            "catalog": selection.catalog_name or selection.catalog_id,
            "catalog_id": selection.catalog_id,
            "catalog_version": selection.catalog_version,
            "catalog_sha256": selection.catalog_sha256,
            "manufacturer": selection.manufacturer,
            "category": selection.category,
            "table_prefix": str(cat_rec.get("table_prefix") or (previous_cart.get("table_prefix") if isinstance(previous_cart, Mapping) else "") or ""),
            "class_kbtu": float(cat_rec.get("nominal_class_kbtu") or 0.0),
            "rated_capacity": float(selection.catalog_total_capacity_btuh or 0.0),
            "indoor_model": str(cat_rec.get("indoor_model") or selection.model),
            "outdoor_model": str(cat_rec.get("outdoor_model") or ""),
            "indoor_dims": str(cat_rec.get("indoor_dimensions_mm") or ""),
            "outdoor_dims": str(cat_rec.get("outdoor_dimensions_mm") or ""),
            "power_supply": str(cat_rec.get("power_supply") or ""),
            "heating_btu": float(selection.required_heating_capacity_btuh or 0.0),
            "sound_dba": float(cat_rec.get("indoor_sound_dba") or 0.0),
            "eer": float(cat_rec.get("eer_btu_wh") or 0.0),
            "total_btu": float(selection.required_total_capacity_btuh),
            "sensible_btu": float(selection.required_sensible_capacity_btuh or 0.0),
            "cfm": float(selection.required_airflow_cfm or 0.0),
            "required_cfm": float(selection.required_airflow_cfm or 0.0),
            "required_airflow_cfm": selection.required_airflow_cfm,
            "design_cfm": float(selection.required_airflow_cfm or 0.0),
            "room_required_airflow_cfm": selection.required_airflow_cfm,
            "room_design_airflow_cfm": selection.required_airflow_cfm,
            "catalog_airflow_cfm": catalog_cfm,
            "selected_operating_airflow_cfm": catalog_cfm,
            "available_unit_cfm": catalog_cfm,
            "equipment_airflow_cfm": catalog_cfm,
            "airflow_unit": "CFM",
            "available_unit_cfm_status": (
                "verified_catalog_operating_point"
                if (
                    selection.available_esp_provenance.get("airflow_provenance") == "verified"
                    and selection.available_esp_provenance.get("manufacturer_operating_point_approved") is True
                    and bool(selection.catalog_sha256)
                )
                else "unverified_catalog_point"
                if catalog_cfm is not None
                else "unavailable"
            ),
            "airflow_source": f"confirmed selection {selection.catalog_id} v{selection.catalog_version}",
            "airflow_provenance": str(
                selection.available_esp_provenance.get("airflow_provenance")
                or "missing_catalog_point_approval"
            ),
            "airflow_esp_inwg": available_esp,
            "available_esp_provenance": dict(
                selection.available_esp_provenance or {}
            ),
            "catalog_max_esp_inwg": selection.catalog_max_esp_inwg,
            "requested_esp_inwg": design_cond.get("required_esp_inwg"),
            "required_esp_inwg": design_cond.get("required_esp_inwg"),
            "required_esp_provenance": dict(
                selection.required_esp_provenance or {}
            ),
            "fan_speed_resolved": fan_speed,
            "esp": esp_val,
            "esp_provenance": (
                "VERIFIED_CATALOG_OPERATING_POINT"
                if available_esp is not None
                else "UNAVAILABLE"
            ),
            "outdoor": outdoor_db,
            "fan": fan_speed,
            "status": selection.status,
            "selection_confirmed": True,
            "equipment_confirmation_status": "confirmed",
            "confirmed_selection_id": selection.selection_id,
            "equipment_id": selection.equipment_id,
            "indoor_unit_id": resolved_iu_id,
            "canonical_room_id": (
                room_id if ctx.project_room_service.find_room(room_id) is not None else None
            ),
            "equipment_served_systems": served_list,
        }
        if isinstance(cad_room, dict):
            cart_payload["cad_room_data"] = cad_room
        if len(served_list) <= 1:
            cart_payload["diffuser_design_airflow_cfm"] = catalog_cfm

        _, preserved, changed = _merge_cart_record(ctx.cart, system_id, cart_payload)

        # Register ROOM_INDOOR_UNIT relationship(s) for canonical rooms
        for rid in rooms_to_check:
            if ctx.project_room_service.find_room(rid) is None and not ctx.project_room_service.has_rooms:
                continue
            if ctx.project_room_service.find_room(rid) is not None:
                rel = ProjectRelationship.create(
                    RelationshipType.ROOM_INDOOR_UNIT,
                    status=RelationshipStatus.RESOLVED,
                    source=RelationshipSource.MANUAL,
                    room_id=rid,
                    indoor_unit_id=resolved_iu_id,
                    system_id=system_id,
                    actor=actor,
                    reason=reason,
                    metadata=({"project_key": ctx.project_key} if ctx.project_key else {}),
                )
                existing_rel = ctx.project_relationships.get(rel.relationship_id)
                if existing_rel is None:
                    # Preserve persisted relationship IDs created by the earlier
                    # v1 identity rule (indoor_unit_id only). The semantic
                    # endpoints now include room + unit + system, so locate an
                    # existing endpoint match before deciding this is new.
                    existing_rel = next(
                        (
                            candidate
                            for candidate in ctx.project_relationships.for_room(rid)
                            if candidate.relationship_type is RelationshipType.ROOM_INDOOR_UNIT
                            and candidate.indoor_unit_id == resolved_iu_id
                            and candidate.system_id == system_id
                        ),
                        None,
                    )
                if existing_rel is None:
                    ctx.project_relationships = ctx.project_relationships.with_relationship(rel)
                else:
                    replacement = (
                        rel
                        if existing_rel.relationship_id == rel.relationship_id
                        else replace(rel, relationship_id=existing_rel.relationship_id)
                    )
                    if existing_rel.to_dict() != replacement.to_dict():
                        ctx.project_relationships = ctx.project_relationships.with_replaced(
                            replacement
                        )

        resolved_outdoor_id = _sync_outdoor_unit_and_relationships(
            ctx,
            system_id=system_id,
            indoor_unit_id=resolved_iu_id,
            previous_indoor_unit_id=previous_iu_id,
            outdoor_unit=outdoor_unit,
            outdoor_component_id=validated["outdoor_component_id"],
            actor=actor,
            reason=reason,
        )
        preserved["outdoor_component_id"] = resolved_outdoor_id
        ctx.cart[system_id] = preserved

        source_payload = {
            "selection_id": selection.selection_id,
            "equipment_id": selection.equipment_id,
            "indoor_unit_id": resolved_iu_id,
            "outdoor_component_id": resolved_outdoor_id,
            "catalog_airflow_cfm": catalog_cfm,
            "system_id": system_id,
            "rooms": list(rooms_to_check),
        }
        invalidate = had_existing or bool(changed)
        dep_reason = (
            f"Confirmed equipment replaced for system {system_id}."
            if had_existing
            else f"Equipment confirmed for system {system_id}."
        )
        _advance_project_equipment_dependency(
            ctx, reason=dep_reason, source_value=source_payload, invalidate=invalidate,
        )
        for rid in rooms_to_check:
            _record_room_equipment_dependency(
                ctx,
                rid,
                input_value=source_payload,
                result_value=selection_contract,
                reason=dep_reason,
                invalidate_downstream_nodes=had_existing,
            )

        return {
            "selection": selection,
            "cart_record": preserved,
            "indoor_unit_id": resolved_iu_id,
            "outdoor_component_id": resolved_outdoor_id,
            "replaced": had_existing,
        }
    except Exception as exc:
        _restore(ctx, snap)
        if isinstance(exc, EquipmentCartError):
            raise
        raise EquipmentCartError(f"Equipment confirmation failed and was rolled back: {exc}") from exc


def replace_equipment_selection(
    ctx: ProjectEquipmentContext,
    selection: ConfirmedSelection,
    *,
    indoor_unit_id: str | None = None,
    outdoor_unit: OutdoorUnitPlacement | Mapping[str, Any] | None = None,
    outdoor_component_id: str | None = None,
    served_room_ids: Sequence[str] = (),
    actor: str = "user",
    reason: str = "Equipment selection replaced",
) -> dict[str, Any]:
    """Atomically replace an existing confirmed selection, updating relationships."""
    return confirm_equipment_selection(
        ctx,
        selection,
        indoor_unit_id=indoor_unit_id,
        outdoor_unit=outdoor_unit,
        outdoor_component_id=outdoor_component_id,
        served_room_ids=served_room_ids,
        replace_existing=True,
        actor=actor,
        reason=reason,
    )


def replace_outdoor_unit(
    ctx: ProjectEquipmentContext,
    old_component_id: str,
    new_placement: OutdoorUnitPlacement | Mapping[str, Any],
    *,
    system_id: str,
    actor: str = "user",
    reason: str = "Outdoor Unit replaced",
) -> OutdoorUnitPlacement:
    """Atomically replace a project-level Outdoor Unit and update relationships."""
    snap = _snapshot(ctx)
    try:
        old_id = str(old_component_id or "").strip()
        if not old_id:
            raise EquipmentCartError("old_component_id is required.")
        placement = (
            new_placement
            if isinstance(new_placement, OutdoorUnitPlacement)
            else OutdoorUnitPlacement.from_dict(new_placement)
        )
        units = list(ctx.project_components.get("outdoor_units") or [])
        old_entry = next((u for u in units if u.get("component_id") == old_id), None)
        if old_entry is None:
            raise EquipmentCartError(f"Outdoor Unit {old_id!r} does not exist.")
        if placement.component_id != old_id and any(
            u.get("component_id") == placement.component_id for u in units
        ):
            raise EquipmentCartError(
                f"Outdoor Unit {placement.component_id!r} already exists in project_components."
            )
        owners = _known_indoor_unit_owners(ctx)
        if len(placement.connected_indoor_unit_ids) != len(set(placement.connected_indoor_unit_ids)):
            raise EquipmentCartError("Outdoor Unit connected_indoor_unit_ids contains duplicates.")
        affected_rooms: set[str] = set()
        for iu_id in placement.connected_indoor_unit_ids:
            if iu_id not in owners:
                raise EquipmentCartError(
                    f"Outdoor Unit {placement.component_id!r} references unknown Indoor Unit {iu_id!r}."
                )
            owner_sys, owner_room = owners[iu_id]
            if owner_sys != system_id:
                raise EquipmentCartError(
                    f"Outdoor Unit {placement.component_id!r} cannot link Indoor Unit {iu_id!r} belonging to system {owner_sys!r}."
                )
            if owner_room:
                affected_rooms.add(owner_room)

        updated_units = [
            placement.to_dict() if u.get("component_id") == old_id else dict(u)
            for u in units
        ]
        ctx.project_components.clear()
        ctx.project_components.update(
            normalize_project_components(
                {"outdoor_units": updated_units},
                set(owners.keys()),
                validate_indoor_references=True,
            )
        )

        for rel in list(ctx.project_relationships.for_component(old_id)):
            if rel.relationship_type is RelationshipType.OUTDOOR_INDOOR_UNIT:
                ctx.project_relationships = ctx.project_relationships.without(rel.relationship_id)
                if rel.room_id:
                    affected_rooms.add(rel.room_id)
        for iu_id in placement.connected_indoor_unit_ids:
            new_rel = ProjectRelationship.create(
                RelationshipType.OUTDOOR_INDOOR_UNIT,
                status=RelationshipStatus.RESOLVED,
                source=RelationshipSource.MANUAL,
                component_id=placement.component_id,
                indoor_unit_id=iu_id,
                system_id=system_id,
                actor=actor,
                reason=reason,
                metadata=({"project_key": ctx.project_key} if ctx.project_key else {}),
            )
            if ctx.project_relationships.get(new_rel.relationship_id) is None:
                ctx.project_relationships = ctx.project_relationships.with_relationship(new_rel)
            else:
                ctx.project_relationships = ctx.project_relationships.with_replaced(new_rel)
        for sys_name, item in ctx.cart.items():
            if isinstance(item, dict) and item.get("outdoor_component_id") == old_id:
                item["outdoor_component_id"] = placement.component_id
                if item.get("canonical_room_id"):
                    affected_rooms.add(str(item["canonical_room_id"]))

        payload = {"old_component_id": old_id, "new_component_id": placement.component_id,
                   "connected_indoor_unit_ids": list(placement.connected_indoor_unit_ids)}
        _advance_project_equipment_dependency(
            ctx, reason=reason, source_value=payload, invalidate=True,
        )
        for rid in sorted(affected_rooms):
            _record_room_equipment_dependency(
                ctx, rid, input_value=payload, result_value=placement.to_dict(),
                reason=reason, invalidate_downstream_nodes=True,
            )
        return placement
    except Exception as exc:
        _restore(ctx, snap)
        if isinstance(exc, EquipmentCartError):
            raise
        raise EquipmentCartError(f"Outdoor Unit replacement failed and was rolled back: {exc}") from exc


def remove_equipment_selection(
    ctx: ProjectEquipmentContext,
    system_id: str,
    *,
    room_id: str | None = None,
    reason: str = "Equipment selection removed",
) -> dict[str, Any]:
    """Atomically remove equipment from cart/confirmed selections and clean up links."""
    snap = _snapshot(ctx)
    try:
        sys_key = str(system_id or "").strip()
        if not sys_key:
            raise EquipmentCartError("system_id is required to remove equipment.")
        removed_keys = [
            key for key in list(ctx.confirmed_selections)
            if key[0] == sys_key and (room_id is None or key[1] == room_id)
        ]
        removed_cart = ctx.cart.pop(sys_key, None) if room_id is None or sys_key in ctx.cart else None
        if not removed_keys and removed_cart is None:
            raise EquipmentCartError(f"No equipment selection found for system {sys_key!r}.")

        affected_rooms: set[str] = set()
        for key in removed_keys:
            sel = ctx.confirmed_selections.pop(key)
            if sel.room_id:
                affected_rooms.add(sel.room_id)
        indoor_ids: set[str] = set()
        if isinstance(removed_cart, Mapping):
            if removed_cart.get("indoor_unit_id"):
                indoor_ids.add(str(removed_cart["indoor_unit_id"]))
            if removed_cart.get("canonical_room_id"):
                affected_rooms.add(str(removed_cart["canonical_room_id"]))
            for rid in removed_cart.get("equipment_served_systems") or ():
                if ctx.project_room_service.find_room(str(rid)) is not None:
                    affected_rooms.add(str(rid))

        for rel in list(ctx.project_relationships.for_system(sys_key)):
            if rel.relationship_type in {
                RelationshipType.ROOM_INDOOR_UNIT,
                RelationshipType.OUTDOOR_INDOOR_UNIT,
            }:
                if room_id is None or rel.room_id == room_id or rel.indoor_unit_id in indoor_ids:
                    if rel.indoor_unit_id:
                        indoor_ids.add(rel.indoor_unit_id)
                    if rel.room_id:
                        affected_rooms.add(rel.room_id)
                    ctx.project_relationships = ctx.project_relationships.without(rel.relationship_id)

        # Strip removed indoor units from outdoor unit connections
        units = list(ctx.project_components.get("outdoor_units") or [])
        for comp in units:
            if isinstance(comp, dict) and comp.get("connected_indoor_unit_ids"):
                comp["connected_indoor_unit_ids"] = [
                    cid for cid in comp["connected_indoor_unit_ids"] if cid not in indoor_ids
                ]
        ctx.project_components.clear()
        ctx.project_components.update(normalize_project_components({"outdoor_units": units}))

        payload = {"removed_system_id": sys_key, "removed_indoor_unit_ids": sorted(indoor_ids)}
        _advance_project_equipment_dependency(
            ctx, reason=reason, source_value=payload, invalidate=True,
        )
        for rid in sorted(affected_rooms):
            if ctx.project_room_service.find_room(rid) is not None:
                state = ctx.project_room_service.dependency_state(rid)
                rev = int(state["equipment"].get("revision", 0)) + 1
                ctx.project_room_service.invalidate_dependencies(
                    rid,
                    source="equipment",
                    source_revision=rev,
                    reason=reason,
                    source_status="STALE",
                )
        return {
            "removed_selection_keys": removed_keys,
            "removed_indoor_unit_ids": sorted(indoor_ids),
            "affected_room_ids": sorted(affected_rooms),
        }
    except Exception as exc:
        _restore(ctx, snap)
        if isinstance(exc, EquipmentCartError):
            raise
        raise EquipmentCartError(f"Equipment removal failed and was rolled back: {exc}") from exc


def require_confirmed_cart_item(
    item: Mapping[str, Any] | None,
    *,
    confirmed_selections: Mapping[tuple[str, str], ConfirmedSelection] | None = None,
    require_confirmed: bool = False,
) -> float:
    """Ensure cart item is confirmed (when required/staged) and has valid positive airflow."""
    if not isinstance(item, Mapping):
        raise EquipmentCartError("Selected equipment cart record is missing.")
    if item.get("selection_confirmed") is False:
        raise EquipmentCartError(
            f"Equipment for system {item.get('system', '')!r} is an unconfirmed temporary cart item; "
            "explicitly confirm the selection before running downstream engineering."
        )
    if require_confirmed and item.get("selection_confirmed") is not True:
        raise EquipmentCartError(
            f"Equipment for system {item.get('system', '')!r} is not explicitly confirmed."
        )
    if confirmed_selections is not None and item.get("selection_confirmed") is True:
        sel_id = item.get("confirmed_selection_id")
        if not sel_id or not any(s.selection_id == sel_id for s in confirmed_selections.values()):
            raise EquipmentCartError(
                f"Confirmed selection ID {sel_id!r} for system {item.get('system', '')!r} "
                "is missing from confirmed project selections."
            )
    raw_unit = item.get("airflow_unit")
    if raw_unit is not None:
        try:
            normalize_airflow_unit(raw_unit)
        except ValueError as exc:
            raise EquipmentCartError(str(exc)) from exc
    airflow = _finite_positive(
        item.get("equipment_airflow_cfm", item.get("catalog_airflow_cfm", item.get("available_unit_cfm")))
    )
    if airflow is None:
        raise EquipmentCartError(
            f"Confirmed equipment for system {item.get('system', '')!r} has no valid positive airflow; "
            "cooling capacity cannot be treated as airflow."
        )
    return airflow


__all__ = [
    "EquipmentCartError",
    "ProjectEquipmentContext",
    "confirm_equipment_selection",
    "remove_equipment_selection",
    "replace_equipment_selection",
    "replace_outdoor_unit",
    "require_confirmed_cart_item",
    "stage_cart_equipment",
    "validate_equipment_confirmation",
]
