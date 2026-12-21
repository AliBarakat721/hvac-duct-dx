"""P4.2 Multi-room and multi-equipment airflow allocation contracts and validation.

Supports:
- One confirmed equipment unit serving multiple canonical project rooms.
- Multiple confirmed equipment units serving one canonical project room.
- Explicit airflow units with tested conversion to canonical CFM.
- Strict diagnostics without ever inventing, splitting, or mutating allocations.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
import math
from typing import Any

from airflow_utils import (
    AIRFLOW_TO_CFM,
    convert_airflow,
    normalize_airflow_unit,
    validate_room_airflow_allocations,
)
from equipment_selection.persistence import ConfirmedSelection
from integration.dependency_invalidation import (
    graph_for_persistence,
    invalidate_downstream,
    mark_current,
)
from integration.equipment_cart_integration import ProjectEquipmentContext
from integration.project_relationships import (
    ProjectRelationshipRegistry,
    RelationshipStatus,
    RelationshipType,
)
from integration.project_room_service import ProjectRoomService


VALID_ALLOCATION_STATUSES = frozenset({"valid", "current"})
ALL_ALLOCATION_STATUSES = frozenset({"valid", "current", "stale", "blocked", "invalid"})


class AirflowAllocationError(ValueError):
    """Raised when multi-room airflow allocations fail validation."""

    def __init__(self, message: str, diagnostics: tuple["AllocationDiagnostic", ...] = ()) -> None:
        super().__init__(message)
        self.diagnostics = diagnostics


@dataclass(frozen=True)
class AllocationDiagnostic:
    """Actionable diagnostic identifying exact equipment, room, value, and fix."""

    code: str
    equipment_id: str | None
    project_room_id: str | None
    invalid_value: Any
    reason: str
    required_action: str

    @property
    def message(self) -> str:
        return (
            f"[{self.code}] equipment={self.equipment_id or '—'} "
            f"room={self.project_room_id or '—'} value={self.invalid_value!r}: "
            f"{self.reason} Action: {self.required_action}"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "equipment_id": self.equipment_id,
            "project_room_id": self.project_room_id,
            "invalid_value": self.invalid_value,
            "reason": self.reason,
            "required_action": self.required_action,
        }


@dataclass(frozen=True)
class AirflowAllocationRecord:
    """One explicit equipment-to-room airflow allocation with unit & provenance."""

    equipment_id: str
    project_room_id: str
    allocated_airflow: float
    airflow_unit: str = "CFM"
    allocation_source: str = "user_explicit"
    allocation_status: str = "valid"
    system_id: str = ""
    project_key: str | None = None
    indoor_unit_id: str | None = None
    confirmed_selection_id: str | None = None
    allocation_revision: int = 1
    room_required_airflow_cfm: float | None = None
    provenance: Mapping[str, Any] = field(default_factory=dict)

    @property
    def allocated_airflow_cfm(self) -> float:
        return convert_airflow(self.allocated_airflow, self.airflow_unit, "CFM")

    def to_dict(self) -> dict[str, Any]:
        canonical_unit = normalize_airflow_unit(self.airflow_unit)
        factor = AIRFLOW_TO_CFM[canonical_unit.lower()]
        return {
            "equipment_id": self.equipment_id,
            "project_room_id": self.project_room_id,
            "allocated_airflow": float(self.allocated_airflow),
            "airflow_unit": canonical_unit,
            "allocated_airflow_cfm": float(self.allocated_airflow) * factor,
            "allocation_source": self.allocation_source,
            "allocation_status": self.allocation_status,
            "system_id": self.system_id,
            "project_key": self.project_key,
            "indoor_unit_id": self.indoor_unit_id,
            "confirmed_selection_id": self.confirmed_selection_id,
            "allocation_revision": int(self.allocation_revision),
            "room_required_airflow_cfm": self.room_required_airflow_cfm,
            "provenance": {
                **dict(self.provenance),
                "conversion_factor_to_cfm": factor,
            },
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AirflowAllocationRecord":
        if not isinstance(payload, Mapping):
            raise ValueError("Allocation record must be an object.")
        if isinstance(payload.get("allocated_airflow"), bool):
            raise ValueError("allocated_airflow must be a positive finite number, not bool.")
        try:
            flow = float(payload["allocated_airflow"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("allocated_airflow must be a numeric value.") from exc
        if not math.isfinite(flow) or flow <= 0:
            raise ValueError("allocated_airflow must be positive and finite.")
        unit = normalize_airflow_unit(payload.get("airflow_unit", "CFM"))
        revision = payload.get("allocation_revision", 1)
        if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
            raise ValueError("allocation_revision must be an integer >= 1.")
        req_cfm = payload.get("room_required_airflow_cfm")
        if req_cfm is not None:
            if isinstance(req_cfm, bool):
                raise ValueError("room_required_airflow_cfm must be numeric.")
            req_cfm = float(req_cfm)
            if not math.isfinite(req_cfm) or req_cfm < 0:
                raise ValueError("room_required_airflow_cfm must be finite and non-negative.")
        eq_id = str(payload.get("equipment_id") or "").strip()
        room_id = str(payload.get("project_room_id") or "").strip()
        if not eq_id or not room_id:
            raise ValueError("equipment_id and project_room_id are required.")
        status = str(payload.get("allocation_status") or "valid").strip().lower()
        if status not in ALL_ALLOCATION_STATUSES:
            raise ValueError(f"Unsupported allocation_status: {status!r}")
        source = str(payload.get("allocation_source") or "user_explicit").strip()
        if not source:
            raise ValueError("allocation_source must be non-empty.")
        return cls(
            equipment_id=eq_id,
            project_room_id=room_id,
            allocated_airflow=flow,
            airflow_unit=unit,
            allocation_source=source,
            allocation_status=status,
            system_id=str(payload.get("system_id") or "").strip(),
            project_key=(str(payload["project_key"]).strip() if payload.get("project_key") else None),
            indoor_unit_id=(str(payload["indoor_unit_id"]).strip() if payload.get("indoor_unit_id") else None),
            confirmed_selection_id=(
                str(payload["confirmed_selection_id"]).strip()
                if payload.get("confirmed_selection_id")
                else None
            ),
            allocation_revision=revision,
            room_required_airflow_cfm=req_cfm,
            provenance=dict(payload.get("provenance") or {}),
        )


@dataclass(frozen=True)
class EquipmentAllocationSummary:
    equipment_id: str
    system_id: str
    equipment_total_airflow_cfm: float
    allocated_airflow_cfm: float
    unallocated_airflow_cfm: float
    allocations_by_room: Mapping[str, float]


@dataclass(frozen=True)
class RoomAllocationSummary:
    project_room_id: str
    system_id: str
    room_required_airflow_cfm: float | None
    allocated_airflow_cfm: float
    equipment_contributions: Mapping[str, float]
    delta_from_required_cfm: float | None


@dataclass(frozen=True)
class AllocationValidationReport:
    valid: bool
    diagnostics: tuple[AllocationDiagnostic, ...]
    normalized_records: tuple[AirflowAllocationRecord, ...]
    equipment_summaries: Mapping[str, EquipmentAllocationSummary]
    room_summaries: Mapping[str, RoomAllocationSummary]


def _raw_field(item: Any, key: str, default: Any = None) -> Any:
    if isinstance(item, Mapping):
        return item.get(key, default)
    return getattr(item, key, default)


def _positive_finite(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) and num > 0 else None


def _confirmed_equipment_index(
    confirmed_selections: Mapping[tuple[str, str], ConfirmedSelection] | Iterable[ConfirmedSelection] = (),
    cart: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Build equipment_id -> authoritative equipment capacity/ownership metadata."""
    index: dict[str, dict[str, Any]] = {}
    selections_iter = (
        confirmed_selections.values()
        if isinstance(confirmed_selections, Mapping)
        else confirmed_selections
    )
    for sel in selections_iter or ():
        if not isinstance(sel, ConfirmedSelection):
            continue
        airflow = _positive_finite(sel.catalog_airflow_cfm)
        entry = {
            "equipment_id": sel.equipment_id,
            "selection_id": sel.selection_id,
            "system_id": sel.system_id,
            "equipment_airflow_cfm": airflow,
            "confirmed": True,
            "indoor_unit_id": None,
            "cart_present": False,
        }
        index[sel.equipment_id] = entry

    for sys_id, item in (cart or {}).items():
        if not isinstance(item, Mapping):
            continue
        if item.get("selection_confirmed") is False:
            continue
        if item.get("selection_confirmed") is not True and not item.get("confirmed_selection_id"):
            continue
        eq_id = str(item.get("equipment_id") or item.get("indoor_unit_id") or "").strip()
        if not eq_id:
            continue
        airflow = _positive_finite(
            item.get("equipment_airflow_cfm", item.get("catalog_airflow_cfm", item.get("available_unit_cfm")))
        )
        existing = index.get(eq_id, {})
        index[eq_id] = {
            "equipment_id": eq_id,
            "selection_id": item.get("confirmed_selection_id") or existing.get("selection_id"),
            "system_id": str(item.get("system_id") or item.get("system") or existing.get("system_id") or sys_id),
            "equipment_airflow_cfm": airflow or existing.get("equipment_airflow_cfm"),
            "confirmed": True,
            "indoor_unit_id": item.get("indoor_unit_id") or existing.get("indoor_unit_id"),
            "cart_present": True,
        }
        # Also allow lookup by indoor_unit_id when cart links one to the same selection
        iu_id = item.get("indoor_unit_id")
        if isinstance(iu_id, str) and iu_id.strip() and iu_id.strip() != eq_id:
            index.setdefault(iu_id.strip(), index[eq_id])
    return index


def validate_multi_room_allocations(
    allocations: Iterable[AirflowAllocationRecord | Mapping[str, Any]],
    *,
    project_room_service: ProjectRoomService | None = None,
    confirmed_selections: Mapping[tuple[str, str], ConfirmedSelection] | Iterable[ConfirmedSelection] = (),
    cart: Mapping[str, Mapping[str, Any]] | None = None,
    project_relationships: ProjectRelationshipRegistry | None = None,
    project_key: str | None = None,
    expected_rooms_by_equipment: Mapping[str, Sequence[str]] | None = None,
    expected_served_rooms: Sequence[str] = (),
    allow_cross_system: bool = False,
    absolute_tolerance_cfm: float = 1.0,
    relative_tolerance: float = 0.01,
) -> AllocationValidationReport:
    """Validate explicit multi-room and multi-equipment airflow allocations."""
    diagnostics: list[AllocationDiagnostic] = []
    normalized: list[AirflowAllocationRecord] = []

    def add_diag(
        code: str,
        equipment_id: str | None,
        room_id: str | None,
        invalid_value: Any,
        reason: str,
        required_action: str,
    ) -> None:
        diagnostics.append(
            AllocationDiagnostic(
                code=code,
                equipment_id=equipment_id,
                project_room_id=room_id,
                invalid_value=invalid_value,
                reason=reason,
                required_action=required_action,
            )
        )

    if (
        project_key is not None
        and project_room_service is not None
        and project_room_service.project_key is not None
        and project_key != project_room_service.project_key
    ):
        add_diag(
            "cross_project_room_registry",
            None,
            None,
            project_room_service.project_key,
            f"Room registry belongs to project {project_room_service.project_key!r}, not {project_key!r}.",
            "Use the canonical room registry belonging to the active project.",
        )

    equipment_index = _confirmed_equipment_index(confirmed_selections, cart)
    raw_items = list(allocations or ())
    requested_equipment_ids = {
        str(_raw_field(raw, "equipment_id") or "").strip()
        for raw in raw_items
        if str(_raw_field(raw, "equipment_id") or "").strip()
    }
    requested_equipment_ids.update(str(eq_id) for eq_id in (expected_rooms_by_equipment or {}))
    requested_room_ids = {
        str(_raw_field(raw, "project_room_id") or "").strip()
        for raw in raw_items
        if str(_raw_field(raw, "project_room_id") or "").strip()
    }
    requested_room_ids.update(str(room_id) for room_id in expected_served_rooms)
    for room_ids in (expected_rooms_by_equipment or {}).values():
        requested_room_ids.update(str(room_id) for room_id in room_ids)

    # Scope relationship completeness to equipment participating in this
    # allocation operation or confirmed to serve one of its requested rooms.
    # Other systems in the same project must not block an unrelated operation.
    derived_expected_rooms: dict[str, tuple[str, ...]] = {}
    for eq_id, meta in equipment_index.items():
        if eq_id != meta.get("equipment_id"):
            continue  # Ignore the indoor_unit_id lookup alias.
        indoor_id = meta.get("indoor_unit_id")
        if not indoor_id:
            if meta.get("cart_present") and eq_id in requested_equipment_ids:
                add_diag(
                    "missing_indoor_unit_identity", eq_id, None, None,
                    "Confirmed equipment in the project cart has no indoor_unit_id and cannot be linked to canonical rooms.",
                    "Restore or confirm the Indoor Unit identity and its ROOM_INDOOR_UNIT relationships before allocation.",
                )
            continue
        all_room_links = (
            [
                rel for rel in project_relationships.for_indoor_unit(str(indoor_id))
                if rel.relationship_type is RelationshipType.ROOM_INDOOR_UNIT
            ]
            if project_relationships is not None else []
        )
        link_room_ids = {str(rel.room_id) for rel in all_room_links if rel.room_id}
        relevant = eq_id in requested_equipment_ids or bool(link_room_ids & requested_room_ids)
        if not relevant:
            continue
        if project_relationships is None:
            add_diag(
                "missing_relationship_registry", eq_id, None, indoor_id,
                "Cannot verify the confirmed rooms served by this Indoor Unit without the project relationship registry.",
                "Pass the active ProjectRelationshipRegistry and validate its resolved ROOM_INDOOR_UNIT links.",
            )
            continue
        if not all_room_links:
            add_diag(
                "missing_confirmed_room_relationship", eq_id, None, indoor_id,
                "The confirmed Indoor Unit has no canonical ROOM_INDOOR_UNIT relationship.",
                "Resolve the Indoor Unit to every canonical room it serves before airflow allocation.",
            )
            continue
        for rel in all_room_links:
            if rel.status is not RelationshipStatus.RESOLVED:
                add_diag(
                    "stale_equipment_relationship", eq_id, rel.room_id, rel.relationship_id,
                    f"Confirmed room relationship {rel.relationship_id!r} is {rel.status.value}.",
                    "Re-resolve every Indoor Unit to canonical room relationship before allocating airflow.",
                )
            if meta.get("system_id") and rel.system_id != meta.get("system_id"):
                add_diag(
                    "equipment_system_mismatch", eq_id, rel.room_id, rel.system_id,
                    f"Indoor Unit relationship system {rel.system_id!r} does not match equipment system {meta.get('system_id')!r}.",
                    "Correct the confirmed equipment-to-room system relationship.",
                )
        linked_rooms = [
            rel.room_id for rel in all_room_links
            if rel.room_id and (not meta.get("system_id") or rel.system_id == meta.get("system_id"))
        ]
        if linked_rooms:
            derived_expected_rooms[eq_id] = tuple(dict.fromkeys(str(r) for r in linked_rooms))

    for eq_id, supplied_rooms in (expected_rooms_by_equipment or {}).items():
        authoritative = set(derived_expected_rooms.get(eq_id, ()))
        supplied = set(str(r) for r in supplied_rooms)
        if authoritative and supplied != authoritative:
            add_diag(
                "expected_served_room_mismatch", eq_id, None, sorted(supplied),
                f"Caller-supplied expected rooms do not match confirmed relationships: {sorted(authoritative)!r}.",
                "Use the confirmed ROOM_INDOOR_UNIT relationships as the source of truth.",
            )
        elif not authoritative and supplied:
            add_diag(
                "missing_confirmed_room_relationship", eq_id, None, sorted(supplied),
                "Caller-supplied expected rooms cannot replace missing confirmed Indoor Unit relationships.",
                "Create and resolve the canonical ROOM_INDOOR_UNIT relationships before airflow allocation.",
            )
    if not raw_items and (expected_rooms_by_equipment or expected_served_rooms):
        add_diag(
            "missing_room_allocation",
            None,
            next(iter(expected_served_rooms), None),
            None,
            "No room airflow allocation records were provided.",
            "Enter explicit positive airflow allocations for each served canonical room.",
        )

    seen_pairs: set[tuple[str, str]] = set()
    by_equipment: dict[str, list[AirflowAllocationRecord]] = defaultdict(list)
    by_room: dict[str, list[AirflowAllocationRecord]] = defaultdict(list)

    for raw in raw_items:
        eq_id = str(_raw_field(raw, "equipment_id") or "").strip() or None
        room_id = str(_raw_field(raw, "project_room_id") or "").strip() or None
        raw_flow = _raw_field(raw, "allocated_airflow")
        raw_unit = _raw_field(raw, "airflow_unit", "CFM")
        raw_status = str(_raw_field(raw, "allocation_status") or "valid").strip().lower()
        raw_system = str(_raw_field(raw, "system_id") or "").strip()
        raw_proj = _raw_field(raw, "project_key")

        # 6. Invalid equipment identity
        if not eq_id:
            add_diag(
                "invalid_equipment_identity",
                eq_id,
                room_id,
                eq_id,
                "Allocation is missing equipment_id.",
                "Bind the allocation to a confirmed equipment_id.",
            )
            continue
        eq_meta = equipment_index.get(eq_id)
        if eq_meta is None:
            add_diag(
                "unconfirmed_or_unknown_equipment",
                eq_id,
                room_id,
                eq_id,
                f"Equipment {eq_id!r} is not a confirmed project equipment selection.",
                "Confirm the equipment selection before allocating airflow to rooms.",
            )
            continue
        if eq_meta.get("equipment_airflow_cfm") is None:
            add_diag(
                "missing_equipment_airflow",
                eq_id,
                room_id,
                None,
                f"Confirmed equipment {eq_id!r} has no valid catalog/operating airflow.",
                "Select equipment with a verified airflow rating before allocating.",
            )
            continue

        # 2. Missing/unknown project_room_id
        if not room_id:
            add_diag(
                "missing_project_room_id",
                eq_id,
                room_id,
                room_id,
                "Allocation is missing canonical project_room_id.",
                "Specify the canonical project_room_id for this allocation.",
            )
            continue

        # 3. Duplicate allocation record
        pair = (eq_id, room_id)
        if pair in seen_pairs:
            add_diag(
                "duplicate_allocation_record",
                eq_id,
                room_id,
                pair,
                f"Duplicate airflow allocation for equipment {eq_id!r} and room {room_id!r}.",
                "Keep exactly one allocation record per (equipment_id, project_room_id).",
            )
            continue
        seen_pairs.add(pair)

        # 4. Non-positive airflow
        flow_val = _positive_finite(raw_flow)
        if flow_val is None:
            add_diag(
                "non_positive_airflow",
                eq_id,
                room_id,
                raw_flow,
                f"Allocated airflow {raw_flow!r} must be a positive finite number.",
                "Enter a positive finite airflow value.",
            )
            continue

        # 5. Invalid or unsupported units
        try:
            unit_norm = normalize_airflow_unit(raw_unit)
            flow_cfm = convert_airflow(flow_val, unit_norm, "CFM")
        except ValueError as exc:
            add_diag(
                "invalid_airflow_unit",
                eq_id,
                room_id,
                raw_unit,
                str(exc),
                f"Use a supported airflow unit ({', '.join(sorted({'CFM', 'L/s', 'm³/s', 'm³/h'}))}).",
            )
            continue

        # 10. Invalid allocation state
        if raw_status not in VALID_ALLOCATION_STATUSES:
            add_diag(
                "invalid_allocation_state",
                eq_id,
                room_id,
                raw_status,
                f"Allocation state {raw_status!r} is not valid/current.",
                "Revalidate and confirm the allocation so its state is 'valid'.",
            )
            continue

        # 7. Cross-project allocation
        if project_key is not None and raw_proj is not None and str(raw_proj) != str(project_key):
            add_diag(
                "cross_project_allocation",
                eq_id,
                room_id,
                raw_proj,
                f"Allocation project {raw_proj!r} does not match active project {project_key!r}.",
                "Move or recreate the allocation inside the active project.",
            )
            continue

        # 8. Cross-system allocation check
        eq_system = str(eq_meta.get("system_id") or "")
        effective_system = raw_system or eq_system
        if raw_system and eq_system and raw_system != eq_system:
            add_diag(
                "equipment_system_mismatch",
                eq_id,
                room_id,
                raw_system,
                f"Allocation system {raw_system!r} does not match equipment {eq_id!r} system {eq_system!r}.",
                "Assign the allocation to the equipment's owning system.",
            )
            continue

        # 2 & 11. Canonical room lookup, system ownership, and stale/unapproved mapping gate
        if project_room_service is not None:
            canonical = project_room_service.find_room(room_id)
            if canonical is None:
                add_diag(
                    "unknown_project_room_id",
                    eq_id,
                    room_id,
                    room_id,
                    f"Canonical room {room_id!r} does not exist in ProjectRoomService.",
                    "Select an accepted canonical project room from ProjectRoomService.",
                )
                continue
            if not allow_cross_system and effective_system and canonical.system_id != effective_system:
                add_diag(
                    "cross_system_allocation",
                    eq_id,
                    room_id,
                    effective_system,
                    f"Room {room_id!r} belongs to system {canonical.system_id!r}, not {effective_system!r}.",
                    "Allocate airflow only to rooms in the equipment's owning system.",
                )
                continue
            try:
                project_room_service.require_ready_for_calculation(
                    room_id,
                    expected_system_id=(canonical.system_id if allow_cross_system else effective_system or canonical.system_id),
                    expected_project_key=project_key,
                )
            except ValueError as exc:
                add_diag(
                    "stale_or_unapproved_room_mapping",
                    eq_id,
                    room_id,
                    room_id,
                    str(exc),
                    "Confirm HAP mapping, revalidate geometry, and approve the canonical room first.",
                )
                continue

        if project_relationships is not None:
            iu_id = _raw_field(raw, "indoor_unit_id") or eq_meta.get("indoor_unit_id")
            bad_rels = [
                rel for rel in project_relationships.for_room(room_id)
                if rel.relationship_type is RelationshipType.ROOM_INDOOR_UNIT
                and (not iu_id or rel.indoor_unit_id == iu_id)
                and rel.status is not RelationshipStatus.RESOLVED
            ]
            if not bad_rels and iu_id:
                bad_rels = [
                    rel for rel in project_relationships.for_indoor_unit(str(iu_id))
                    if rel.relationship_type in {
                        RelationshipType.ROOM_INDOOR_UNIT,
                        RelationshipType.OUTDOOR_INDOOR_UNIT,
                    }
                    and rel.status is not RelationshipStatus.RESOLVED
                ]
            if bad_rels:
                add_diag(
                    "stale_equipment_relationship",
                    eq_id,
                    room_id,
                    bad_rels[0].relationship_id,
                    f"Equipment relationship {bad_rels[0].relationship_id!r} is {bad_rels[0].status.value}.",
                    "Review and re-resolve the equipment relationship before allocating airflow.",
                )
                continue

        req_cfm = _raw_field(raw, "room_required_airflow_cfm")
        if req_cfm is not None:
            if isinstance(req_cfm, bool):
                add_diag(
                    "invalid_required_airflow", eq_id, room_id, req_cfm,
                    "Room required airflow must be a finite, non-negative CFM value.",
                    "Provide the single validated room-required airflow in CFM.",
                )
                continue
            try:
                req_cfm = float(req_cfm)
            except (TypeError, ValueError):
                req_cfm = math.nan
            if not math.isfinite(req_cfm) or req_cfm < 0:
                add_diag(
                    "invalid_required_airflow", eq_id, room_id, _raw_field(raw, "room_required_airflow_cfm"),
                    "Room required airflow must be a finite, non-negative CFM value.",
                    "Provide the single validated room-required airflow in CFM.",
                )
                continue
        revision = int(_raw_field(raw, "allocation_revision", 1) or 1)
        record = AirflowAllocationRecord(
            equipment_id=eq_id,
            project_room_id=room_id,
            allocated_airflow=flow_val,
            airflow_unit=unit_norm,
            allocation_source=str(_raw_field(raw, "allocation_source") or "user_explicit"),
            allocation_status=raw_status,
            system_id=effective_system,
            project_key=str(raw_proj) if raw_proj is not None else project_key,
            indoor_unit_id=_raw_field(raw, "indoor_unit_id") or eq_meta.get("indoor_unit_id"),
            confirmed_selection_id=_raw_field(raw, "confirmed_selection_id") or eq_meta.get("selection_id"),
            allocation_revision=revision,
            room_required_airflow_cfm=req_cfm,
            provenance=dict(_raw_field(raw, "provenance") or {}),
        )
        # Sanity check converted finite value
        if not math.isfinite(flow_cfm) or flow_cfm <= 0:
            add_diag(
                "non_positive_airflow",
                eq_id,
                room_id,
                raw_flow,
                "Converted airflow must be positive and finite.",
                "Enter a positive finite airflow.",
            )
            continue
        normalized.append(record)
        by_equipment[eq_id].append(record)
        by_room[room_id].append(record)

    # 1. Missing room allocation checks against relationship-derived served rooms
    for eq_id, expected_rooms in derived_expected_rooms.items():
        present_rooms = {rec.project_room_id for rec in by_equipment.get(eq_id, ())}
        for rid in expected_rooms:
            if rid not in present_rooms:
                add_diag(
                    "missing_room_allocation",
                    eq_id,
                    rid,
                    None,
                    f"Equipment {eq_id!r} serves room {rid!r}, but no allocation is recorded.",
                    f"Provide an explicit airflow allocation for room {rid!r}.",
                )
    for rid in expected_served_rooms:
        if rid not in by_room:
            add_diag(
                "missing_room_allocation",
                None,
                rid,
                None,
                f"Room {rid!r} has no airflow allocation from any confirmed equipment.",
                f"Allocate confirmed equipment airflow to room {rid!r}.",
            )

    # 9. Over-capacity checks per equipment using consistent CFM + airflow_utils policy
    equipment_summaries: dict[str, EquipmentAllocationSummary] = {}
    for eq_id, recs in sorted(by_equipment.items()):
        eq_meta = equipment_index[eq_id]
        eq_cfm = float(eq_meta["equipment_airflow_cfm"])
        room_map = {rec.project_room_id: rec.allocated_airflow_cfm for rec in recs}
        check = validate_room_airflow_allocations(
            {
                "equipment_airflow_cfm": eq_cfm,
                "equipment_served_systems": list(room_map.keys()),
                "room_airflow_allocations": room_map,
            },
            absolute_tolerance_cfm=absolute_tolerance_cfm,
            relative_tolerance=relative_tolerance,
        )
        if not check["valid"]:
            for issue in check["issues"]:
                add_diag(
                    "over_capacity_allocation" if "exceeds equipment airflow" in issue else "invalid_equipment_allocation",
                    eq_id,
                    None,
                    check["allocated_airflow_cfm"],
                    issue,
                    f"Reduce allocated room airflows for {eq_id!r} to <= {eq_cfm:g} CFM or select higher-airflow equipment.",
                )
        equipment_summaries[eq_id] = EquipmentAllocationSummary(
            equipment_id=eq_id,
            system_id=str(eq_meta.get("system_id") or ""),
            equipment_total_airflow_cfm=eq_cfm,
            allocated_airflow_cfm=check["allocated_airflow_cfm"],
            unallocated_airflow_cfm=check["unallocated_airflow_cfm"],
            allocations_by_room=room_map,
        )

    room_summaries: dict[str, RoomAllocationSummary] = {}
    for room_id, recs in sorted(by_room.items()):
        contributions = {rec.equipment_id: rec.allocated_airflow_cfm for rec in recs}
        total_room_cfm = math.fsum(contributions.values())
        req_values = [rec.room_required_airflow_cfm for rec in recs if rec.room_required_airflow_cfm is not None]
        room_req = req_values[0] if req_values else None
        required_conflict = bool(req_values) and any(
            not math.isclose(value, room_req, rel_tol=1e-9, abs_tol=1e-6)
            for value in req_values[1:]
        )
        if required_conflict:
            add_diag(
                "conflicting_room_required_airflow", None, room_id, req_values,
                "Equipment allocation records disagree on the required airflow for this canonical room.",
                "Use one validated HAP/room-engineering required airflow value for every equipment contribution to this room.",
            )
            # Do not expose an arbitrary first-record value as the room's
            # required airflow when the source records conflict.
            room_req = None
        delta = (total_room_cfm - room_req) if room_req is not None else None
        room_summaries[room_id] = RoomAllocationSummary(
            project_room_id=room_id,
            system_id=recs[0].system_id,
            room_required_airflow_cfm=room_req,
            allocated_airflow_cfm=total_room_cfm,
            equipment_contributions=contributions,
            delta_from_required_cfm=delta,
        )

    return AllocationValidationReport(
        valid=not diagnostics,
        diagnostics=tuple(diagnostics),
        normalized_records=tuple(normalized),
        equipment_summaries=equipment_summaries,
        room_summaries=room_summaries,
    )


def apply_room_airflow_allocations(
    ctx: ProjectEquipmentContext,
    allocations: Sequence[AirflowAllocationRecord | Mapping[str, Any]],
    *,
    previous_allocations: Sequence[AirflowAllocationRecord | Mapping[str, Any]] = (),
    expected_rooms_by_equipment: Mapping[str, Sequence[str]] | None = None,
    expected_served_rooms: Sequence[str] = (),
    allow_cross_system: bool = False,
) -> AllocationValidationReport:
    """Validate and apply multi-room allocations onto cart and dependency graphs."""
    report = validate_multi_room_allocations(
        allocations,
        project_room_service=ctx.project_room_service,
        confirmed_selections=ctx.confirmed_selections,
        cart=ctx.cart,
        project_relationships=ctx.project_relationships,
        project_key=ctx.project_key,
        expected_rooms_by_equipment=expected_rooms_by_equipment,
        expected_served_rooms=expected_served_rooms,
        allow_cross_system=allow_cross_system,
    )
    if not report.valid:
        summary = "; ".join(diag.message for diag in report.diagnostics)
        raise AirflowAllocationError(summary, report.diagnostics)

    # Index previous allocations by (equipment_id, room_id) to detect per-room changes
    prev_map: dict[tuple[str, str], dict[str, Any]] = {}
    for raw in previous_allocations:
        if isinstance(raw, AirflowAllocationRecord):
            prev_map[(raw.equipment_id, raw.project_room_id)] = raw.to_dict()
        elif isinstance(raw, Mapping):
            eq_id = str(raw.get("equipment_id") or "")
            room_id = str(raw.get("project_room_id") or "")
            if eq_id and room_id:
                prev_map[(eq_id, room_id)] = dict(raw)

    # Reconcile every cart system touched by either the previous or new
    # allocation set. Iterating only new records leaves stale values behind
    # when the last allocation for a system/equipment unit is removed.
    by_system_records: dict[str, list[AirflowAllocationRecord]] = defaultdict(list)
    for rec in report.normalized_records:
        by_system_records[rec.system_id].append(rec)

    touched_systems = {
        str(raw.get("system_id") or "").strip()
        for raw in prev_map.values()
        if str(raw.get("system_id") or "").strip()
    }
    touched_systems.update(
        str(rec.system_id or "").strip()
        for rec in report.normalized_records
        if str(rec.system_id or "").strip()
    )

    changed_rooms: set[str] = set()
    allocation_cart_fields = (
        "equipment_served_systems",
        "room_airflow_allocations",
        "room_allocation_records",
        "room_airflow_allocation_cfm",
        "allocated_airflow_cfm",
        "diffuser_design_airflow_cfm",
    )
    for sys_id in sorted(touched_systems):
        item = ctx.cart.get(sys_id)
        if not isinstance(item, dict):
            continue
        eq_id = str(item.get("equipment_id") or "")
        system_records = by_system_records.get(sys_id, ())
        eq_recs = [
            rec for rec in system_records
            if not eq_id or rec.equipment_id == eq_id
        ]
        # Clear the previous allocation projection first, then rebuild it
        # exclusively from the validated current records.
        for field_name in allocation_cart_fields:
            item.pop(field_name, None)
        served = list(dict.fromkeys(rec.project_room_id for rec in eq_recs))
        room_cfm_map = {
            rec.project_room_id: rec.allocated_airflow_cfm for rec in eq_recs
        }
        item["equipment_served_systems"] = served
        item["room_airflow_allocations"] = room_cfm_map
        item["room_allocation_records"] = [rec.to_dict() for rec in eq_recs]
        if len(served) == 1:
            item["room_airflow_allocation_cfm"] = room_cfm_map[served[0]]
            item["allocated_airflow_cfm"] = room_cfm_map[served[0]]
            item["diffuser_design_airflow_cfm"] = room_cfm_map[served[0]]

    new_pairs = {(r.equipment_id, r.project_room_id): r for r in report.normalized_records}
    for pair, rec in new_pairs.items():
        prev = prev_map.get(pair)
        if prev is None or (
            abs(float(prev.get("allocated_airflow_cfm", -1)) - rec.allocated_airflow_cfm) > 1e-9
            or prev.get("allocation_revision") != rec.allocation_revision
        ):
            changed_rooms.add(rec.project_room_id)
    for pair in prev_map:
        if pair not in new_pairs:
            changed_rooms.add(pair[1])

    if changed_rooms:
        reason = "Multi-room airflow allocation changed."
        graph = graph_for_persistence(ctx.unified_dependencies)
        rev = int(graph["equipment"].get("revision", 0)) + 1
        graph = mark_current(
            graph,
            "equipment",
            revision=rev,
            input_value={"changed_rooms": sorted(changed_rooms)},
            result_value=[r.to_dict() for r in report.normalized_records],
        )
        graph = invalidate_downstream(graph, "equipment", source_revision=rev, reason=reason)
        ctx.unified_dependencies.clear()
        ctx.unified_dependencies.update(graph)

        for room_id in sorted(changed_rooms):
            if ctx.project_room_service.find_room(room_id) is None:
                continue
            state = ctx.project_room_service.dependency_state(room_id)
            eq_rev = int(state["equipment"].get("revision", 0)) + 1
            room_recs = [r.to_dict() for r in report.normalized_records if r.project_room_id == room_id]
            ctx.project_room_service.record_dependency(
                room_id,
                "equipment",
                revision=eq_rev,
                input_value=room_recs,
                result_value=room_recs,
            )
            ctx.project_room_service.invalidate_dependencies(
                room_id,
                source="equipment",
                source_revision=eq_rev,
                reason=reason,
            )

    return report


def resolve_room_allocation_records(
    cart: Mapping[str, Any],
    p4_state: Mapping[str, Any],
    system_id: str,
) -> tuple[dict[str, Any], ...]:
    """Resolve downstream allocations from the cart's explicit room records.

    room_allocation_records is the authoritative editable allocation source.
    P4 airflow_allocations remains a persisted downstream mirror for project
    snapshots and older projects. When cart records exist, replace only that
    system's mirror rows; never silently combine old and new allocations.
    """
    system = str(system_id or "").strip()
    if not system:
        raise AirflowAllocationError("A system_id is required to resolve room allocations.")
    cart_item = cart.get(system, {}) if isinstance(cart, Mapping) else {}
    if not isinstance(cart_item, Mapping):
        raise AirflowAllocationError(f"Cart entry for system {system!r} is invalid.")

    raw_p4 = p4_state.get("airflow_allocations", ()) if isinstance(p4_state, Mapping) else ()
    if not isinstance(raw_p4, (list, tuple)):
        raise AirflowAllocationError("P4 airflow_allocations must be an array.")

    if "room_allocation_records" not in cart_item:
        return tuple(dict(row) for row in raw_p4 if isinstance(row, Mapping))

    raw_cart = cart_item.get("room_allocation_records")
    if not isinstance(raw_cart, (list, tuple)) or not raw_cart:
        raise AirflowAllocationError(
            f"System {system!r} has an explicit but empty/invalid room_allocation_records set; "
            "P4 calculation is blocked rather than falling back to stale allocation data."
        )

    resolved: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for index, row in enumerate(raw_cart):
        try:
            record = AirflowAllocationRecord.from_dict(row)
        except (TypeError, ValueError, KeyError) as exc:
            raise AirflowAllocationError(
                f"room_allocation_records[{index}] is invalid: {exc}"
            ) from exc
        if record.system_id != system:
            raise AirflowAllocationError(
                f"room_allocation_records[{index}] belongs to system {record.system_id!r}, "
                f"not {system!r}."
            )
        identity = (record.equipment_id, record.project_room_id)
        if identity in seen:
            raise AirflowAllocationError(
                f"Duplicate room allocation for equipment {record.equipment_id!r} "
                f"and canonical room {record.project_room_id!r}."
            )
        seen.add(identity)
        resolved.append(record.to_dict())

    other_system_rows = [
        dict(row) for row in raw_p4
        if isinstance(row, Mapping) and str(row.get("system_id") or "") != system
    ]
    return tuple((*other_system_rows, *resolved))


__all__ = [
    "AirflowAllocationError",
    "AirflowAllocationRecord",
    "AllocationDiagnostic",
    "AllocationValidationReport",
    "EquipmentAllocationSummary",
    "RoomAllocationSummary",
    "apply_room_airflow_allocations",
    "resolve_room_allocation_records",
    "validate_multi_room_allocations",
]
