"""P4.3 Diffuser, independent return air, terminal identity, and duct network integration.

Reuses the existing authoritative engines:
- diffuser_selection.DiffuserSelectionService
- duct_design.network (DuctNetwork, validate_network)
- duct_design.orchestrator (EngineeringOrchestrator, FanBoundaryInput)
- duct_design.integration (verify_equipment_esp)
- integration.project_relationships & integration.referential_integrity
- integration.dependency_invalidation
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
import math
from typing import Any

from airflow_utils import (
    AIRFLOW_TO_CFM,
    convert_airflow,
    normalize_airflow_unit,
)
from equipment_selection.persistence import available_esp_evidence_is_valid
from diffuser_selection import (
    DiffuserSelectionResult,
    DiffuserSelectionService,
)
from diffuser_selection.service import request_from_equipment
from duct_design.engine import DuctDesignOptions
from duct_design.fitting.models import FittingInput
from duct_design.integration import (
    EspVerification,
    EspVerificationStatus,
    verify_equipment_esp,
)
from duct_design.network import DuctNetwork, NetworkType, validate_network
from duct_design.orchestrator import (
    EngineeringCalculationResult,
    EngineeringOrchestrator,
    FanBoundaryInput,
    to_primitive,
)
from integration.airflow_allocation import (
    AirflowAllocationRecord,
    validate_multi_room_allocations,
)
from integration.dependency_invalidation import (
    fingerprint,
    graph_for_persistence,
    invalidate_downstream,
    mark_current,
)
from integration.equipment_cart_integration import ProjectEquipmentContext
from integration.project_relationships import (
    AirTerminalKind,
    ProjectRelationship,
    ProjectRelationshipRegistry,
    RelationshipContractError,
    RelationshipSource,
    RelationshipStatus,
    RelationshipType,
)
from integration.referential_integrity import (
    CadDrawingContext,
    validate_project_relationships,
)


class DuctNetworkIntegrationError(ValueError):
    """Raised when P4.3 diffuser, return, terminal, or network integration fails."""


def _canonical_room_dimensions(
    canonical_room: Any,
    room_id: str,
) -> tuple[tuple[float, ...] | None, float | None]:
    """Return horizontal room dimensions and add height only when verified."""
    if canonical_room is None:
        return None, None
    room_points = tuple(canonical_room.exterior_polygon_m)
    if not room_points:
        return None, None
    room_x = [point[0] for point in room_points]
    room_y = [point[1] for point in room_points]
    width_m = max(room_x) - min(room_x)
    length_m = max(room_y) - min(room_y)
    raw_height = canonical_room.ceiling_height_m
    if raw_height is None:
        # Horizontal span remains valid for plan-view screening; do not invent
        # a third dimension or a mounting height.
        return (width_m, length_m), None
    height_m = float(raw_height)
    if not math.isfinite(height_m) or height_m <= 0:
        raise DuctNetworkIntegrationError(
            f"Canonical room {room_id!r} has an invalid ceiling height."
        )
    return (width_m, length_m, height_m), height_m


@dataclass(frozen=True)
class RoomDiffuserIntegrationResult:
    """Explicit diffuser result preserving every distinct airflow quantity and provenance."""

    project_room_id: str
    system_id: str
    equipment_id: str
    confirmed_selection_id: str | None
    indoor_unit_id: str | None
    allocation_revision: int
    room_required_airflow_cfm: float | None
    equipment_available_airflow_cfm: float
    allocated_room_airflow_cfm: float
    diffuser_design_airflow_cfm: float
    selected_diffuser_rated_airflow_cfm: float | None
    airflow_unit: str
    airflow_source: str
    airflow_provenance: str
    placement_ids: tuple[str, ...]
    diffuser_result: DiffuserSelectionResult
    input_fingerprint: str
    result_fingerprint: str
    dependency_status: str = "CURRENT"
    stale_reason: str | None = None

    @property
    def placement_quantity_status(self) -> str:
        if not self.placement_ids:
            return "unverified"
        return (
            "matched"
            if len(self.placement_ids) == self.diffuser_result.quantity
            else "mismatch"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_room_id": self.project_room_id,
            "system_id": self.system_id,
            "equipment_id": self.equipment_id,
            "confirmed_selection_id": self.confirmed_selection_id,
            "indoor_unit_id": self.indoor_unit_id,
            "allocation_revision": self.allocation_revision,
            "room_required_airflow_cfm": self.room_required_airflow_cfm,
            "equipment_available_airflow_cfm": self.equipment_available_airflow_cfm,
            "allocated_room_airflow_cfm": self.allocated_room_airflow_cfm,
            "diffuser_design_airflow_cfm": self.diffuser_design_airflow_cfm,
            "selected_diffuser_rated_airflow_cfm": self.selected_diffuser_rated_airflow_cfm,
            "airflow_unit": self.airflow_unit,
            "airflow_source": self.airflow_source,
            "airflow_provenance": self.airflow_provenance,
            "placement_ids": list(self.placement_ids),
            "physical_placement_count": len(self.placement_ids),
            "placement_quantity_status": self.placement_quantity_status,
            "diffuser_result": self.diffuser_result.as_dict(),
            "input_fingerprint": self.input_fingerprint,
            "result_fingerprint": self.result_fingerprint,
            "dependency_status": self.dependency_status,
            "stale_reason": self.stale_reason,
        }


@dataclass(frozen=True)
class ReturnAirTerminalRecord:
    """Independent typed return grille/terminal record (never derived from supply)."""

    return_grille_id: str
    project_room_id: str
    system_id: str
    return_airflow: float
    return_airflow_unit: str = "CFM"
    terminal_id: str | None = None
    network_id: str | None = None
    placement_id: str | None = None
    source: str = "user_explicit_return"
    project_key: str | None = None
    revision: int = 1
    provenance: Mapping[str, Any] = field(default_factory=dict)
    pressure_loss_inwg: float | None = None
    pressure_loss_provenance: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.pressure_loss_inwg is not None and (
            isinstance(self.pressure_loss_inwg, bool)
            or not isinstance(self.pressure_loss_inwg, (int, float))
            or not math.isfinite(self.pressure_loss_inwg)
            or self.pressure_loss_inwg < 0
        ):
            raise DuctNetworkIntegrationError("Return terminal pressure loss must be finite and non-negative in.w.g.")
        if not isinstance(self.pressure_loss_provenance, Mapping):
            raise DuctNetworkIntegrationError("Return terminal pressure-loss provenance must be an object.")
        if not str(self.return_grille_id or "").strip():
            raise DuctNetworkIntegrationError("return_grille_id is required.")
        if not str(self.project_room_id or "").strip():
            raise DuctNetworkIntegrationError("Return terminal requires canonical project_room_id.")
        if not str(self.system_id or "").strip():
            raise DuctNetworkIntegrationError("Return terminal requires system_id.")
        if isinstance(self.return_airflow, bool):
            raise DuctNetworkIntegrationError("return_airflow must be numeric.")
        try:
            flow = float(self.return_airflow)
        except (TypeError, ValueError) as exc:
            raise DuctNetworkIntegrationError("return_airflow must be numeric.") from exc
        if not math.isfinite(flow) or flow <= 0:
            raise DuctNetworkIntegrationError("return_airflow must be positive and finite.")
        normalize_airflow_unit(self.return_airflow_unit)
        if not str(self.source or "").strip():
            raise DuctNetworkIntegrationError("Return terminal source/provenance is required.")
        if not isinstance(self.revision, int) or isinstance(self.revision, bool) or self.revision < 1:
            raise DuctNetworkIntegrationError("Return terminal revision must be an integer >= 1.")

    @property
    def return_airflow_cfm(self) -> float:
        return convert_airflow(self.return_airflow, self.return_airflow_unit, "CFM")

    def to_dict(self) -> dict[str, Any]:
        unit = normalize_airflow_unit(self.return_airflow_unit)
        factor = AIRFLOW_TO_CFM[unit.lower()]
        return {
            "return_grille_id": self.return_grille_id,
            "project_room_id": self.project_room_id,
            "system_id": self.system_id,
            "return_airflow": float(self.return_airflow),
            "return_airflow_unit": unit,
            "return_airflow_cfm": float(self.return_airflow) * factor,
            "terminal_id": self.terminal_id,
            "network_id": self.network_id,
            "placement_id": self.placement_id or self.return_grille_id,
            "source": self.source,
            "project_key": self.project_key,
            "revision": int(self.revision),
            "pressure_loss_inwg": self.pressure_loss_inwg,
            "pressure_loss_provenance": dict(self.pressure_loss_provenance),
            "provenance": {
                **dict(self.provenance),
                "conversion_factor_to_cfm": factor,
            },
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ReturnAirTerminalRecord":
        if not isinstance(payload, Mapping):
            raise DuctNetworkIntegrationError("Return terminal payload must be an object.")
        return cls(
            return_grille_id=str(payload.get("return_grille_id") or "").strip(),
            project_room_id=str(payload.get("project_room_id") or "").strip(),
            system_id=str(payload.get("system_id") or "").strip(),
            return_airflow=payload.get("return_airflow"),
            return_airflow_unit=str(payload.get("return_airflow_unit") or "CFM"),
            terminal_id=(str(payload["terminal_id"]).strip() if payload.get("terminal_id") else None),
            network_id=(str(payload["network_id"]).strip() if payload.get("network_id") else None),
            placement_id=(str(payload["placement_id"]).strip() if payload.get("placement_id") else None),
            source=str(payload.get("source") or "user_explicit_return"),
            project_key=(str(payload["project_key"]).strip() if payload.get("project_key") else None),
            revision=int(payload.get("revision", 1) or 1),
            provenance=dict(payload.get("provenance") or {}),
            pressure_loss_inwg=payload.get("pressure_loss_inwg"),
            pressure_loss_provenance=dict(payload.get("pressure_loss_provenance") or {}),
        )


@dataclass(frozen=True)
class P4NetworkCalculationOutcome:
    """Authoritative network result with provenance, ESP check, and fingerprints."""

    network_id: str
    network_type: str
    system_id: str
    engineering_result: EngineeringCalculationResult
    esp_verification: EspVerification | None
    mapped_room_ids: tuple[str, ...]
    terminal_mappings: tuple[dict[str, Any], ...]
    provenance: Mapping[str, Any]
    input_fingerprint: str
    result_fingerprint: str
    dependency_status: str = "CURRENT"
    stale_reason: str | None = None


def _validated_placements(
    placements: Sequence[Mapping[str, Any]],
    *,
    room_id: str,
    expected_geometry_revision: int | None,
    label: str,
) -> tuple[str, ...]:
    ids: list[str] = []
    for item in placements:
        if not isinstance(item, Mapping):
            raise DuctNetworkIntegrationError(f"{label} placement record must be an object.")
        pid = str(item.get("id") or "").strip()
        if not pid:
            raise DuctNetworkIntegrationError(f"{label} placement is missing stable id.")
        if item.get("stale"):
            reason = item.get("stale_reason") or "placement is marked stale"
            raise DuctNetworkIntegrationError(f"{label} placement {pid!r} is stale: {reason}")
        item_room = item.get("canonical_room_id")
        if item_room is not None and str(item_room) != room_id:
            raise DuctNetworkIntegrationError(
                f"{label} placement {pid!r} references room {item_room!r}, not {room_id!r}."
            )
        item_rev = item.get("geometry_revision")
        if (
            expected_geometry_revision is not None
            and item_rev is not None
            and int(item_rev) != int(expected_geometry_revision)
        ):
            raise DuctNetworkIntegrationError(
                f"{label} placement {pid!r} geometry revision {item_rev} does not match "
                f"canonical room revision {expected_geometry_revision}."
            )
        ids.append(pid)
    if len(ids) != len(set(ids)):
        raise DuctNetworkIntegrationError(f"Duplicate {label} placement IDs in room {room_id!r}.")
    return tuple(ids)


def run_room_diffuser_selection(
    ctx: ProjectEquipmentContext,
    allocation: AirflowAllocationRecord,
    *,
    all_allocations: Sequence[AirflowAllocationRecord] | None = None,
    room_required_airflow_cfm: float | None = None,
    diffuser_placements: Sequence[Mapping[str, Any]] = (),
    diffuser_service: DiffuserSelectionService | None = None,
    catalog_id: str | None = None,
    family: str | None = None,
    quantity: int = 1,
    max_nc: float | None = None,
    max_pressure_drop_inwg: float | None = 0.5,
    required_throw_ft: float | None = None,
    neck_size: str | None = None,
    allow_additional_diffusers: bool = True,
) -> RoomDiffuserIntegrationResult:
    """Connect confirmed equipment + room allocation into DiffuserSelectionService."""
    records_to_validate = tuple(all_allocations) if all_allocations is not None else (allocation,)
    report = validate_multi_room_allocations(
        records_to_validate,
        project_room_service=ctx.project_room_service,
        confirmed_selections=ctx.confirmed_selections,
        cart=ctx.cart,
        project_relationships=ctx.project_relationships,
        project_key=ctx.project_key,
    )
    if not report.valid:
        raise DuctNetworkIntegrationError(
            "Cannot run diffuser selection: "
            + "; ".join(diag.message for diag in report.diagnostics)
        )

    normalized_matches = [
        record for record in report.normalized_records
        if record.equipment_id == allocation.equipment_id
        and record.project_room_id == allocation.project_room_id
        and record.allocation_revision == allocation.allocation_revision
    ]
    if len(normalized_matches) != 1:
        raise DuctNetworkIntegrationError(
            "Validated airflow allocation could not be uniquely resolved."
        )
    allocation = normalized_matches[0]

    room_id = allocation.project_room_id
    system_id = allocation.system_id
    canonical_room = ctx.project_room_service.find_room(room_id)
    if ctx.project_room_service.has_rooms and canonical_room is None:
        raise DuctNetworkIntegrationError(f"Unknown canonical room {room_id!r}.")

    placement_ids = _validated_placements(
        diffuser_placements,
        room_id=room_id,
        expected_geometry_revision=(canonical_room.geometry_revision if canonical_room else None),
        label="Diffuser",
    )

    eq_summary = report.equipment_summaries[allocation.equipment_id]
    equipment_airflow_cfm = eq_summary.equipment_total_airflow_cfm
    allocated_cfm = allocation.allocated_airflow_cfm

    # Find matching ConfirmedSelection contract for provenance
    matched_sel = next(
        (
            sel for sel in ctx.confirmed_selections.values()
            if sel.equipment_id == allocation.equipment_id and sel.system_id == system_id
        ),
        None,
    )
    if matched_sel is not None:
        equipment_contract = matched_sel.downstream_contract()
        confirmed_selection_id = matched_sel.selection_id
    else:
        cart_item = ctx.cart.get(system_id, {})
        if cart_item.get("selection_confirmed") is False:
            raise DuctNetworkIntegrationError(
                f"Equipment for system {system_id!r} is unconfirmed."
            )
        equipment_contract = {
            "selected_equipment_id": allocation.equipment_id,
            "rated_airflow_cfm": equipment_airflow_cfm,
            "confirmed": True,
        }
        confirmed_selection_id = allocation.confirmed_selection_id

    room_dimensions_m, mounting_height_m = _canonical_room_dimensions(
        canonical_room, room_id
    )

    effective_qty = max(quantity, len(placement_ids)) if placement_ids else quantity
    request = request_from_equipment(
        room_id=room_id,
        equipment=equipment_contract,
        room_airflow_cfm=allocated_cfm,
        equipment_id=allocation.equipment_id,
        catalog_id=catalog_id,
        family=family,
        quantity=effective_qty,
        max_nc=max_nc,
        max_pressure_drop_inwg=max_pressure_drop_inwg,
        required_throw_ft=required_throw_ft,
        neck_size=neck_size,
        allow_additional_diffusers=allow_additional_diffusers,
        metadata={
            "system_id": system_id,
            "confirmed_selection_id": confirmed_selection_id,
            "indoor_unit_id": allocation.indoor_unit_id,
            "allocation_revision": allocation.allocation_revision,
            "room_required_airflow_cfm": room_required_airflow_cfm,
            "equipment_available_airflow_cfm": equipment_airflow_cfm,
            "allocated_room_airflow_cfm": allocated_cfm,
            "airflow_source": allocation.allocation_source,
            "placement_ids": list(placement_ids),
            "room_dimensions_m": list(room_dimensions_m) if room_dimensions_m else None,
            "mounting_height_m": mounting_height_m,
            "room_geometry_revision": (
                canonical_room.geometry_revision if canonical_room is not None else None
            ),
        },
    )
    service = diffuser_service or DiffuserSelectionService()
    result = service.select(
        request,
        room_registry=ctx.project_room_service if ctx.project_room_service.has_rooms else None,
        project_key=ctx.project_key,
        expected_system_id=system_id,
    )
    if result.selected:
        from air_distribution.selection import evaluate_selected_diffuser_screening

        screening = evaluate_selected_diffuser_screening(
            result.candidate,
            airflow_per_diffuser_cfm=float(result.airflow_per_diffuser_cfm or 0.0),
            quantity=result.quantity,
            room_dimensions_m=room_dimensions_m,
            mounting_height_m=mounting_height_m,
        )
        candidate = dict(result.candidate)
        candidate["air_distribution_screening"] = screening
        result = replace(
            result,
            candidate=candidate,
            result_fingerprint=fingerprint({
                "catalog_result_fingerprint": result.result_fingerprint,
                "air_distribution_screening": screening,
            }),
        )
    if not result.selected:
        raise DuctNetworkIntegrationError(
            f"Diffuser selection failed for room {room_id!r}: "
            + "; ".join(result.rejection_reasons)
        )
    if placement_ids and result.quantity != len(placement_ids):
        raise DuctNetworkIntegrationError(
            f"Diffuser selection for room {room_id!r} requires {result.quantity} physical "
            f"placement(s), but {len(placement_ids)} placement ID(s) were supplied. "
            "Add and geometrically validate the missing placements, or recalculate with "
            "a diffuser quantity that matches the existing placements."
        )

    rated_total_cfm = (
        float(result.catalog_airflow_cfm) * int(result.quantity)
        if result.catalog_airflow_cfm is not None
        else None
    )
    in_fp = result.input_fingerprint or fingerprint(request.metadata)
    out_fp = result.result_fingerprint or fingerprint(result.as_dict())

    room_state = (
        ctx.project_room_service.dependency_state(room_id)
        if canonical_room is not None
        else {}
    )
    upstream = {}
    if canonical_room is not None:
        for dep_kind in ("geometry", "hap", "approval", "equipment"):
            if room_state[dep_kind]["status"] == "CURRENT":
                upstream[dep_kind] = int(room_state[dep_kind]["revision"])
        next_rev = int(room_state["diffuser"].get("revision", 0)) + 1
        ctx.project_room_service.record_dependency(
            room_id,
            "diffuser",
            revision=next_rev,
            input_value={
                "request": request.metadata,
                "allocated_room_airflow_cfm": allocated_cfm,
                "placement_ids": list(placement_ids),
            },
            result_value=result.as_dict(),
            upstream=upstream,
        )
        ctx.project_room_service.invalidate_dependencies(
            room_id,
            source="diffuser",
            source_revision=next_rev,
            reason=f"Diffuser selection updated for room {room_id}.",
        )

    proj_graph = graph_for_persistence(ctx.unified_dependencies)
    proj_rev = int(proj_graph["diffuser"].get("revision", 0)) + 1
    proj_graph = mark_current(
        proj_graph,
        "diffuser",
        revision=proj_rev,
        input_value={"room_id": room_id, "allocated_cfm": allocated_cfm},
        result_value=result.as_dict(),
    )
    proj_graph = invalidate_downstream(
        proj_graph,
        "diffuser",
        source_revision=proj_rev,
        reason=f"Diffuser selection updated for room {room_id}.",
    )
    ctx.unified_dependencies.clear()
    ctx.unified_dependencies.update(proj_graph)

    return RoomDiffuserIntegrationResult(
        project_room_id=room_id,
        system_id=system_id,
        equipment_id=allocation.equipment_id,
        confirmed_selection_id=confirmed_selection_id,
        indoor_unit_id=allocation.indoor_unit_id,
        allocation_revision=allocation.allocation_revision,
        room_required_airflow_cfm=room_required_airflow_cfm,
        equipment_available_airflow_cfm=equipment_airflow_cfm,
        allocated_room_airflow_cfm=allocated_cfm,
        diffuser_design_airflow_cfm=allocated_cfm,
        selected_diffuser_rated_airflow_cfm=rated_total_cfm,
        airflow_unit="CFM",
        airflow_source=allocation.allocation_source,
        airflow_provenance="confirmed_equipment_room_allocation",
        placement_ids=placement_ids,
        diffuser_result=result,
        input_fingerprint=in_fp,
        result_fingerprint=out_fp,
        dependency_status="CURRENT",
        stale_reason=None,
    )


def validate_return_air_terminals(
    ctx: ProjectEquipmentContext,
    return_records: Sequence[ReturnAirTerminalRecord | Mapping[str, Any]],
    *,
    networks: Sequence[DuctNetwork] = (),
    room_layouts_by_system: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
) -> tuple[ReturnAirTerminalRecord, ...]:
    """Validate independent return air terminals without inferring from supply airflow."""
    networks_by_id = {net.network_id: net for net in networks}
    placements_by_id: dict[str, tuple[str | None, Mapping[str, Any]]] = {}
    for sys_id, layouts in (room_layouts_by_system or {}).items():
        for layout in layouts:
            room_id = layout.get("canonical_room_id")
            for ret in layout.get("returns") or ():
                if isinstance(ret, Mapping) and ret.get("id"):
                    placements_by_id[str(ret["id"])] = (room_id, ret)

    validated: list[ReturnAirTerminalRecord] = []
    seen_grilles: set[str] = set()
    for raw in return_records:
        rec = raw if isinstance(raw, ReturnAirTerminalRecord) else ReturnAirTerminalRecord.from_dict(raw)
        if rec.return_grille_id in seen_grilles:
            raise DuctNetworkIntegrationError(
                f"Duplicate return_grille_id {rec.return_grille_id!r}."
            )
        seen_grilles.add(rec.return_grille_id)
        if ctx.project_key is not None and rec.project_key is not None and rec.project_key != ctx.project_key:
            raise DuctNetworkIntegrationError(
                f"Return terminal {rec.return_grille_id!r} belongs to project {rec.project_key!r}, not {ctx.project_key!r}."
            )
        canonical = ctx.project_room_service.find_room(rec.project_room_id)
        if ctx.project_room_service.has_rooms:
            if canonical is None:
                raise DuctNetworkIntegrationError(
                    f"Return terminal {rec.return_grille_id!r} references unknown canonical room {rec.project_room_id!r}."
                )
            ctx.project_room_service.require_ready_for_calculation(
                rec.project_room_id,
                expected_system_id=rec.system_id,
                expected_project_key=ctx.project_key,
            )
        if placements_by_id:
            if rec.return_grille_id not in placements_by_id:
                raise DuctNetworkIntegrationError(
                    f"Return grille {rec.return_grille_id!r} is missing from room layout placements."
                )
            layout_room_id, placement = placements_by_id[rec.return_grille_id]
            if layout_room_id is not None and layout_room_id != rec.project_room_id:
                raise DuctNetworkIntegrationError(
                    f"Return grille {rec.return_grille_id!r} belongs to room {layout_room_id!r}, not {rec.project_room_id!r}."
                )
            if placement.get("stale"):
                raise DuctNetworkIntegrationError(
                    f"Return grille placement {rec.return_grille_id!r} is stale."
                )
            if canonical is not None and placement.get("geometry_revision") not in (None, canonical.geometry_revision):
                raise DuctNetworkIntegrationError(
                    f"Return grille placement {rec.return_grille_id!r} geometry revision is stale."
                )
        if rec.network_id:
            net = networks_by_id.get(rec.network_id)
            if net is None:
                raise DuctNetworkIntegrationError(
                    f"Return terminal {rec.return_grille_id!r} references unknown network {rec.network_id!r}."
                )
            if NetworkType(net.network_type) is not NetworkType.RETURN:
                raise DuctNetworkIntegrationError(
                    f"Return terminal {rec.return_grille_id!r} cannot target {net.network_type.value} network {net.network_id!r}."
                )
        validated.append(rec)
    return tuple(validated)


def map_terminal_to_network(
    ctx: ProjectEquipmentContext,
    *,
    air_terminal_id: str,
    air_terminal_kind: AirTerminalKind | str,
    project_room_id: str,
    system_id: str,
    terminal_id: str,
    network: DuctNetwork,
    node_id: str | None = None,
    cad_handle: str | None = None,
    cad_drawing_id: str | None = None,
    cad_session_id: str | None = None,
    cad_revision: str | None = None,
    geometry_signature: str | None = None,
    replace_existing: bool = False,
    actor: str = "user",
    reason: str = "Explicit terminal-to-network mapping",
) -> ProjectRelationshipRegistry:
    """Explicitly connect an air terminal placement to a DuctTerminal & DuctNetwork."""
    kind = (
        air_terminal_kind
        if isinstance(air_terminal_kind, AirTerminalKind)
        else AirTerminalKind(str(air_terminal_kind))
    )
    if not isinstance(network, DuctNetwork):
        raise DuctNetworkIntegrationError("network must be a DuctNetwork.")

    expected_network_type = (
        NetworkType.SUPPLY if kind is AirTerminalKind.DIFFUSER else NetworkType.RETURN
    )
    if NetworkType(network.network_type) is not expected_network_type:
        raise DuctNetworkIntegrationError(
            f"Cannot map {kind.value} {air_terminal_id!r} to {network.network_type.value} "
            f"network {network.network_id!r}; expected {expected_network_type.value}."
        )

    topo_report = validate_network(network)
    if not topo_report.is_valid:
        raise DuctNetworkIntegrationError(
            f"Network {network.network_id!r} topology is invalid: "
            + "; ".join(d.message for d in topo_report.diagnostics if d.severity.value == "ERROR")
        )

    terminal = next((t for t in network.terminals if t.terminal_id == terminal_id), None)
    if terminal is None:
        raise DuctNetworkIntegrationError(
            f"Terminal {terminal_id!r} does not exist in network {network.network_id!r}."
        )
    target_node_id = node_id or terminal.node_id
    if terminal.node_id != target_node_id:
        raise DuctNetworkIntegrationError(
            f"Terminal {terminal_id!r} is attached to node {terminal.node_id!r}, not {target_node_id!r}."
        )
    if not any(n.node_id == target_node_id for n in network.nodes):
        raise DuctNetworkIntegrationError(
            f"Node {target_node_id!r} does not exist in network {network.network_id!r}."
        )
    if terminal.room_id is not None and terminal.room_id != project_room_id:
        raise DuctNetworkIntegrationError(
            f"DuctTerminal {terminal_id!r} specifies room_id={terminal.room_id!r}, not {project_room_id!r}."
        )

    if ctx.project_room_service.has_rooms or ctx.project_room_service.find_room(project_room_id) is not None:
        ctx.project_room_service.require_ready_for_calculation(
            project_room_id,
            expected_system_id=system_id,
            expected_project_key=ctx.project_key,
        )

    metadata: dict[str, Any] = {}
    if ctx.project_key:
        metadata["project_key"] = ctx.project_key
    if cad_handle is not None:
        if not cad_drawing_id or not str(cad_drawing_id).strip():
            raise DuctNetworkIntegrationError(
                "CAD-backed terminal mappings require explicit cad_drawing_id scope."
            )
        metadata["cad_drawing_id"] = str(cad_drawing_id).strip()
        if cad_session_id:
            metadata["cad_session_id"] = str(cad_session_id).strip()
        if cad_revision:
            metadata["cad_revision"] = str(cad_revision).strip()

    room_terminal_rel = ProjectRelationship.create(
        RelationshipType.ROOM_TERMINAL,
        status=RelationshipStatus.RESOLVED,
        source=RelationshipSource.MANUAL,
        room_id=project_room_id,
        system_id=system_id,
        terminal_id=terminal_id,
        air_terminal_id=air_terminal_id,
        air_terminal_kind=kind,
        cad_handle=cad_handle,
        geometry_signature=geometry_signature,
        actor=actor,
        reason=reason,
        metadata=metadata,
    )
    terminal_net_rel = ProjectRelationship.create(
        RelationshipType.TERMINAL_NETWORK,
        status=RelationshipStatus.RESOLVED,
        source=RelationshipSource.MANUAL,
        system_id=system_id,
        terminal_id=terminal_id,
        network_id=network.network_id,
        node_id=target_node_id,
        actor=actor,
        reason=reason,
        metadata=({"project_key": ctx.project_key} if ctx.project_key else {}),
    )
    room_net_rel = ProjectRelationship.create(
        RelationshipType.ROOM_NETWORK,
        status=RelationshipStatus.RESOLVED,
        source=RelationshipSource.MANUAL,
        room_id=project_room_id,
        system_id=system_id,
        network_id=network.network_id,
        actor=actor,
        reason=reason,
        metadata=({"project_key": ctx.project_key} if ctx.project_key else {}),
    )

    candidate = ctx.project_relationships
    try:
        for rel in (room_terminal_rel, terminal_net_rel, room_net_rel):
            existing = candidate.get(rel.relationship_id)
            if existing is None:
                candidate = candidate.with_relationship(rel)
            else:
                if not replace_existing and rel.relationship_type is not RelationshipType.ROOM_NETWORK:
                    raise DuctNetworkIntegrationError(
                        f"Terminal mapping {rel.relationship_id!r} already exists; use replace_existing=True to update."
                    )
                if existing.to_dict() != rel.to_dict():
                    candidate = candidate.with_replaced(rel)
    except RelationshipContractError as exc:
        raise DuctNetworkIntegrationError(str(exc)) from exc

    ctx.project_relationships = candidate
    return candidate


def run_integrated_duct_network(
    ctx: ProjectEquipmentContext,
    network: DuctNetwork,
    options: DuctDesignOptions,
    *,
    system_id: str,
    fittings: tuple[FittingInput, ...] = (),
    routed_cad_package: Any | None = None,
    fan_boundary: FanBoundaryInput = FanBoundaryInput(),
    allocations: Sequence[AirflowAllocationRecord] = (),
    diffuser_results_by_room: Mapping[str, RoomDiffuserIntegrationResult] = (),
    return_terminals: Sequence[ReturnAirTerminalRecord] = (),
    all_networks: Sequence[DuctNetwork] | None = None,
    network_system_ids: Mapping[str, str] | None = None,
    room_layouts_by_system: Mapping[str, Sequence[Any]] | None = None,
    cad_drawings: Sequence[CadDrawingContext] = (),
) -> P4NetworkCalculationOutcome:
    """Validate project relationships, domain ownership, and run authoritative engines."""
    if not isinstance(network, DuctNetwork):
        raise DuctNetworkIntegrationError("A typed DuctNetwork is required.")

    if routed_cad_package is not None:
        if fittings:
            raise DuctNetworkIntegrationError(
                "Pass either explicit fittings or routed_cad_package, not both; refusing duplicate fitting inputs."
            )
        try:
            network_resolver = getattr(routed_cad_package, "fitting_inputs_for_network", None)
            resolved_fittings = (
                network_resolver(network.network_id)
                if callable(network_resolver)
                else routed_cad_package.fitting_inputs
            )
        except (AttributeError, TypeError, ValueError) as exc:
            raise DuctNetworkIntegrationError(
                f"Routed CAD fitting schedule is not fully resolved: {exc}"
            ) from exc
        if not isinstance(resolved_fittings, tuple):
            raise DuctNetworkIntegrationError(
                "Routed CAD package fitting_inputs must provide an immutable tuple."
            )
        fittings = resolved_fittings

    net_type = NetworkType(network.network_type)
    topo_report = validate_network(network)
    if not topo_report.is_valid:
        raise DuctNetworkIntegrationError(
            f"Network {network.network_id!r} topology is invalid: "
            + "; ".join(d.message for d in topo_report.diagnostics if d.severity.value == "ERROR")
        )

    networks_tuple = tuple(all_networks) if all_networks is not None else (network,)
    sys_map = dict(network_system_ids or {})
    sys_map.setdefault(network.network_id, system_id)

    integrity = validate_project_relationships(
        ctx.project_relationships,
        project_key=ctx.project_key,
        project_rooms=ctx.project_room_service,
        room_layouts_by_system=room_layouts_by_system,
        project_components=ctx.project_components,
        networks=networks_tuple,
        cad_drawings=cad_drawings,
        network_system_ids=sys_map,
    )
    if not integrity.is_valid:
        raise DuctNetworkIntegrationError(
            "Project relationship integrity check failed: "
            + "; ".join(d.message for d in integrity.errors)
        )
    # Block stale/non-resolved relationship warnings on the active network or its terminals
    net_terminal_ids = {t.terminal_id for t in network.terminals}
    for rel in ctx.project_relationships.relationships:
        touches_network = (
            rel.network_id == network.network_id
            or (rel.terminal_id is not None and rel.terminal_id in net_terminal_ids)
        )
        if touches_network and rel.status is not RelationshipStatus.RESOLVED:
            raise DuctNetworkIntegrationError(
                f"Relationship {rel.relationship_id!r} ({rel.relationship_type.value}) is "
                f"{rel.status.value}: {', '.join(rel.stale_reasons) or 'review required'}."
            )
    stale_cad = [
        d for d in integrity.warnings
        if d.code == "stale_cad_geometry_signature"
    ]
    if stale_cad:
        raise DuctNetworkIntegrationError(
            "CAD source geometry changed since mapping: "
            + "; ".join(d.message for d in stale_cad)
        )

    # Every terminal in this network must have explicit ROOM_TERMINAL + TERMINAL_NETWORK
    mapped_rooms: list[str] = []
    terminal_mapping_records: list[dict[str, Any]] = []
    for terminal in network.terminals:
        t_net_rels = [
            r for r in ctx.project_relationships.for_terminal(terminal.terminal_id)
            if r.relationship_type is RelationshipType.TERMINAL_NETWORK
            and r.network_id == network.network_id
        ]
        r_term_rels = [
            r for r in ctx.project_relationships.for_terminal(terminal.terminal_id)
            if r.relationship_type is RelationshipType.ROOM_TERMINAL
        ]
        if not t_net_rels or not r_term_rels:
            raise DuctNetworkIntegrationError(
                f"Terminal {terminal.terminal_id!r} in network {network.network_id!r} "
                "lacks explicit ROOM_TERMINAL and TERMINAL_NETWORK relationships."
            )
        t_net = t_net_rels[0]
        r_term = r_term_rels[0]
        if t_net.system_id and t_net.system_id != system_id:
            raise DuctNetworkIntegrationError(
                f"Terminal {terminal.terminal_id!r} belongs to system {t_net.system_id!r}, not {system_id!r}."
            )
        if r_term.room_id:
            mapped_rooms.append(r_term.room_id)
        terminal_mapping_records.append({
            "terminal_id": terminal.terminal_id,
            "node_id": terminal.node_id,
            "air_terminal_id": r_term.air_terminal_id,
            "air_terminal_kind": r_term.air_terminal_kind.value if r_term.air_terminal_kind else None,
            "project_room_id": r_term.room_id,
            "airflow_cfm": terminal.required_airflow_cfm,
            "cad_handle": r_term.cad_handle,
        })

    mapped_rooms_tuple = tuple(dict.fromkeys(mapped_rooms))
    esp_verification: EspVerification | None = None
    provenance: dict[str, Any] = {
        "network_id": network.network_id,
        "network_type": net_type.value,
        "system_id": system_id,
        "mapped_room_ids": list(mapped_rooms_tuple),
        "terminal_mappings": terminal_mapping_records,
        # Persist the exact engineering inputs so a later P4 recalculation is
        # reproducible and cannot silently fall back to defaults or lose fittings.
        "calculation_inputs": {
            "options": to_primitive(options),
            "fittings": to_primitive(fittings),
            "fan_boundary": to_primitive(fan_boundary),
        },
    }

    if net_type is NetworkType.SUPPLY:
        if not allocations:
            raise DuctNetworkIntegrationError(
                f"SUPPLY network {network.network_id!r} requires validated equipment room allocations."
            )
        alloc_report = validate_multi_room_allocations(
            allocations,
            project_room_service=ctx.project_room_service,
            confirmed_selections=ctx.confirmed_selections,
            cart=ctx.cart,
            project_relationships=ctx.project_relationships,
            project_key=ctx.project_key,
            expected_served_rooms=mapped_rooms_tuple,
        )
        if not alloc_report.valid:
            raise DuctNetworkIntegrationError(
                "Supply allocation check failed: "
                + "; ".join(d.message for d in alloc_report.diagnostics)
            )
        for rid in mapped_rooms_tuple:
            if ctx.project_room_service.find_room(rid) is not None:
                room_deps = ctx.project_room_service.dependency_state(rid)
                if room_deps["diffuser"]["status"] != "CURRENT":
                    raise DuctNetworkIntegrationError(
                        f"Diffuser result for room {rid!r} is {room_deps['diffuser']['status']}; "
                        "recalculate diffuser selection before running duct network."
                    )
            if diffuser_results_by_room:
                diff_res = diffuser_results_by_room.get(rid)
                if diff_res is None or diff_res.dependency_status != "CURRENT":
                    raise DuctNetworkIntegrationError(
                        f"Diffuser selection result for room {rid!r} is missing or stale."
                    )
        # Check network terminal demand per room matches room allocation
        demand_by_room: dict[str, float] = {}
        for rec in terminal_mapping_records:
            rid = rec["project_room_id"]
            demand_by_room[rid] = math.fsum((demand_by_room.get(rid, 0.0), float(rec["airflow_cfm"])))
        for rid, demand in demand_by_room.items():
            allocated_room_cfm = alloc_report.room_summaries[rid].allocated_airflow_cfm
            if abs(demand - allocated_room_cfm) > 1.0:
                raise DuctNetworkIntegrationError(
                    f"Supply terminal demand {demand:g} CFM in room {rid!r} does not match "
                    f"allocated airflow {allocated_room_cfm:g} CFM."
                )

        # Verify against total confirmed equipment airflow & ESP
        eq_ids = sorted(alloc_report.equipment_summaries.keys())
        total_eq_cfm = math.fsum(
            s.equipment_total_airflow_cfm for s in alloc_report.equipment_summaries.values()
        )
        total_demand = math.fsum(t.required_airflow_cfm for t in network.terminals)
        if total_demand > total_eq_cfm + 1.0:
            raise DuctNetworkIntegrationError(
                f"Supply network airflow {total_demand:g} CFM exceeds confirmed equipment capacity {total_eq_cfm:g} CFM."
            )
        provenance["equipment_ids"] = eq_ids
        provenance["allocations"] = [r.to_dict() for r in alloc_report.normalized_records]

    elif net_type is NetworkType.RETURN:
        validated_returns = validate_return_air_terminals(
            ctx,
            return_terminals,
            networks=networks_tuple,
            room_layouts_by_system=room_layouts_by_system,
        )
        by_grille = {r.return_grille_id: r for r in validated_returns}
        by_terminal = {r.terminal_id: r for r in validated_returns if r.terminal_id}
        for rec in terminal_mapping_records:
            tid = rec["terminal_id"]
            gid = rec["air_terminal_id"]
            ret_rec = by_terminal.get(tid) or by_grille.get(gid)
            if ret_rec is None:
                raise DuctNetworkIntegrationError(
                    f"Return terminal {tid!r} ({gid!r}) has no explicit independent ReturnAirTerminalRecord."
                )
            if abs(float(rec["airflow_cfm"]) - ret_rec.return_airflow_cfm) > 1.0:
                raise DuctNetworkIntegrationError(
                    f"Return terminal {tid!r} network airflow {rec['airflow_cfm']:g} CFM does not match "
                    f"return record {ret_rec.return_airflow_cfm:g} CFM."
                )
        provenance["return_terminals"] = [r.to_dict() for r in validated_returns]

    fp_context = {
        "equipment_diffuser": {
            "system_id": system_id,
            "equipment_allocations": provenance.get("allocations", []),
            "return_terminals": provenance.get("return_terminals", []),
            "terminal_mappings": terminal_mapping_records,
        },
        "units": {"airflow": "CFM", "pressure": "in.w.g."},
        "calculation_assumptions": {"network_type": net_type.value},
    }
    if cad_drawings:
        fp_context["cad_assignments"] = {
            "assignments": [
                {
                    "handle": rec["cad_handle"],
                    "room_id": rec["project_room_id"],
                    "terminal_id": rec["terminal_id"],
                }
                for rec in terminal_mapping_records
                if rec.get("cad_handle")
            ]
        }

    calculation_network = network
    if net_type is NetworkType.RETURN:
        by_grille = {item.return_grille_id: item for item in validated_returns}
        by_terminal = {item.terminal_id: item for item in validated_returns if item.terminal_id}
        enriched_terminals = []
        for terminal in network.terminals:
            terminal_record = by_terminal.get(terminal.terminal_id) or by_grille.get(terminal.terminal_id)
            pressure_provenance = terminal_record.pressure_loss_provenance if terminal_record is not None else {}
            enriched_terminals.append(replace(
                terminal,
                pressure_loss_inwg=terminal_record.pressure_loss_inwg if terminal_record is not None else None,
                pressure_loss_data_source=str(pressure_provenance.get("source")) if pressure_provenance.get("source") else None,
                pressure_loss_source_reference=str(pressure_provenance.get("reference")) if pressure_provenance.get("reference") else None,
                pressure_loss_source_revision=str(pressure_provenance.get("revision")) if pressure_provenance.get("revision") is not None else None,
            ))
        calculation_network = replace(network, terminals=tuple(enriched_terminals))
    if net_type is NetworkType.SUPPLY:
        # The terminal loss belongs to the selected diffuser, not to the duct
        # segment. Keep it on the network terminal so critical-path analysis
        # includes it and missing values remain explicitly unverified.
        enriched_terminals = []
        for terminal in network.terminals:
            diffuser_result = (
                diffuser_results_by_room.get(terminal.room_id)
                if diffuser_results_by_room and terminal.room_id is not None
                else None
            )
            selected = getattr(diffuser_result, "diffuser_result", None)
            pressure_loss = getattr(selected, "pressure_drop_inwg", None)
            selected_provenance = getattr(selected, "provenance", {}) or {}
            has_documented_source = (
                isinstance(selected_provenance, Mapping)
                and bool(selected_provenance.get("source_file"))
                and bool(selected_provenance.get("source_sha256"))
            )
            is_manufacturer_source = (
                has_documented_source
                and bool(selected_provenance.get("manufacturer"))
                and str(selected_provenance.get("manufacturer")).casefold() != "test fixture only"
            )
            enriched_terminals.append(replace(
                terminal,
                pressure_loss_inwg=pressure_loss,
                pressure_loss_data_source=(
                    "MANUFACTURER" if is_manufacturer_source
                    else "USER_PROVIDED" if has_documented_source else None
                ),
                pressure_loss_source_reference=(
                    f"{selected_provenance.get('source_file')} page {selected_provenance.get('printed_page')}"
                    if has_documented_source else None
                ),
                pressure_loss_source_revision=(
                    str(selected_provenance.get("catalog_version") or selected_provenance.get("source_sha256"))
                    if has_documented_source else None
                ),
            ))
        calculation_network = replace(
            network, terminals=tuple(enriched_terminals),
        )

    calc_result = EngineeringOrchestrator().calculate(
        calculation_network,
        options,
        fittings=fittings,
        fan_boundary=fan_boundary,
        fingerprint_context=fp_context,
    )

    if (
        net_type in (NetworkType.SUPPLY, NetworkType.RETURN)
        and calc_result.critical_path is not None
    ):
        # Derive available ESP from confirmed selection(s) in system
        sels = [
            s for s in ctx.confirmed_selections.values()
            if s.system_id == system_id
        ]
        verified_selections = tuple(
            s
            for s in sels
            if available_esp_evidence_is_valid(
                s.available_esp_inwg,
                getattr(s, "available_esp_provenance", {}),
            )
        )
        verified_selections = tuple(
            selection for selection in verified_selections
            if selection.available_esp_inwg is not None
        )
        limiting_selection = min(
            verified_selections,
            key=lambda selection: selection.available_esp_inwg,
            default=None,
        )
        avail_esp = (
            limiting_selection.available_esp_inwg
            if limiting_selection is not None else None
        )
        esp_verification = verify_equipment_esp(
            {
                "available_esp_inwg": avail_esp,
                "available_esp_provenance": (
                    limiting_selection.available_esp_provenance
                    if limiting_selection is not None else None
                ),
            },
            calc_result.critical_path,
        )
        if net_type is NetworkType.RETURN:
            esp_verification = EspVerification(
                status=EspVerificationStatus.UNVERIFIED,
                available_esp_inwg=esp_verification.available_esp_inwg,
                critical_path_pressure_inwg=(
                    esp_verification.critical_path_pressure_inwg
                ),
                margin_inwg=esp_verification.margin_inwg,
                reasons=(
                    *esp_verification.reasons,
                    "Return-side pressure is only one part of the fan-system "
                    "pressure budget; supply-side pressure has not been combined.",
                ),
            )

    # Record duct dependency on project and mapped rooms
    proj_graph = graph_for_persistence(ctx.unified_dependencies)
    duct_rev = int(proj_graph["duct"].get("revision", 0)) + 1
    proj_graph = mark_current(
        proj_graph,
        "duct",
        revision=duct_rev,
        input_value={"network_id": network.network_id, "input_fingerprint": calc_result.input_fingerprint},
        result_value={"result_fingerprint": calc_result.result_fingerprint},
    )
    proj_graph = invalidate_downstream(
        proj_graph, "duct", source_revision=duct_rev,
        reason=f"Duct network {network.network_id} recalculated.",
    )
    ctx.unified_dependencies.clear()
    ctx.unified_dependencies.update(proj_graph)

    for rid in mapped_rooms_tuple:
        if ctx.project_room_service.find_room(rid) is None:
            continue
        room_state = ctx.project_room_service.dependency_state(rid)
        upstream = {}
        for kind in ("geometry", "hap", "approval", "equipment", "diffuser"):
            if room_state[kind]["status"] == "CURRENT":
                upstream[kind] = int(room_state[kind]["revision"])
        r_rev = int(room_state["duct"].get("revision", 0)) + 1
        ctx.project_room_service.record_dependency(
            rid,
            "duct",
            revision=r_rev,
            input_value={"network_id": network.network_id, "input_fingerprint": calc_result.input_fingerprint},
            result_value={"result_fingerprint": calc_result.result_fingerprint},
            upstream=upstream,
        )
        ctx.project_room_service.invalidate_dependencies(
            rid,
            source="duct",
            source_revision=r_rev,
            reason=f"Duct network {network.network_id} recalculated.",
        )

    return P4NetworkCalculationOutcome(
        network_id=network.network_id,
        network_type=net_type.value,
        system_id=system_id,
        engineering_result=calc_result,
        esp_verification=esp_verification,
        mapped_room_ids=mapped_rooms_tuple,
        terminal_mappings=tuple(terminal_mapping_records),
        provenance=provenance,
        input_fingerprint=calc_result.input_fingerprint,
        result_fingerprint=calc_result.result_fingerprint,
        dependency_status="CURRENT",
        stale_reason=None,
    )


__all__ = [
    "DuctNetworkIntegrationError",
    "P4NetworkCalculationOutcome",
    "ReturnAirTerminalRecord",
    "RoomDiffuserIntegrationResult",
    "map_terminal_to_network",
    "run_integrated_duct_network",
    "run_room_diffuser_selection",
    "validate_return_air_terminals",
]
