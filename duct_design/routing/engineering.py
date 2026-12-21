"""Route-dependent P4 duct re-sizing and provisional critical-path assessment."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
import re

from duct_design.engine import DuctDesignOptions
from duct_design.network.models import (
    DuctNetwork, DuctNetworkResult, DuctNetworkSegment, DuctNode, DuctTerminal,
    DuctShape, NodeType, NetworkType, NetworkValidationPolicy,
)
from duct_design.round import RoundDuctResult

from duct_design.network.network_engine import calculate_duct_network
from duct_design.network.pressure_analysis import CriticalPathAnalysisResult, analyze_critical_path
from integration.project_cad_export import (
    DataAvailability, DuctNetworkExportSnapshot, ProjectCadExportSnapshot,
)
from duct_design.routing.project_adapter import RoutedNetwork


def _has_verified_esp_provenance(value: object, provenance: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and isfinite(value)
        and value >= 0
        and isinstance(provenance, Mapping)
        and provenance.get("status") == "VERIFIED_CATALOG_OPERATING_POINT"
        and provenance.get("value_inwg") == value
        and all(
            isinstance(provenance.get(key), str) and bool(provenance.get(key, "").strip())
            for key in ("source", "catalog_id", "catalog_version")
        )
        and isinstance(provenance.get("catalog_sha256"), str)
        and re.fullmatch(r"[0-9a-fA-F]{64}", provenance["catalog_sha256"]) is not None
    )


def _has_source_reference_provenance(value: object) -> bool:
    return (
        isinstance(value, Mapping)
        and isinstance(value.get("source"), str)
        and bool(value.get("source", "").strip())
        and isinstance(value.get("reference"), str)
        and bool(value.get("reference", "").strip())
    )


@dataclass(frozen=True)
class RoutedEngineeringAssessment:
    """Route-length sizing candidates and an explicitly provisional pressure assessment."""

    network_result: DuctNetworkResult | None
    critical_path: CriticalPathAnalysisResult | None
    route_lengths_ft: tuple[tuple[str, float], ...]
    diagnostics: tuple[str, ...]
    fitting_losses_fully_selected: bool = False
    pressure_budget_complete: bool = False
    duct_dimensions_reselected: bool = False
    route_clearance_revalidated: bool = False
    fan_available_esp_inwg: float | None = None
    fan_static_margin_inwg: float | None = None
    fan_static_adequate: bool = False

    @property
    def selected_dimensions_in(self) -> tuple[tuple[str, float, float], ...]:
        if self.network_result is None:
            return ()
        rows = []
        for item in self.network_result.segments:
            sizing = item.sizing_result
            if sizing is None:
                continue
            if isinstance(sizing, RoundDuctResult):
                # The route kernel uses a single plan-envelope width. Passing D,D
                # preserves the circular outside diameter as that envelope width.
                rows.append((item.segment_id, sizing.diameter_in, sizing.diameter_in))
            else:
                rows.append((item.segment_id, sizing.width_in, sizing.height_in))
        return tuple(rows)

    @property
    def is_valid(self) -> bool:
        return self.network_result is not None and self.network_result.validation.is_valid

    @property
    def is_final_design(self) -> bool:
        return (
            self.is_valid and self.duct_dimensions_reselected
            and self.route_clearance_revalidated
            and self.fitting_losses_fully_selected and self.pressure_budget_complete
            and self.fan_static_adequate
        )


def assess_routed_network_engineering(
    *,
    snapshot: ProjectCadExportSnapshot,
    network: DuctNetworkExportSnapshot,
    routed: RoutedNetwork,
    options: DuctDesignOptions,
    fitting_loss_selections: Mapping[str, tuple[float, str, str]] | None = None,
    validation_policy: NetworkValidationPolicy = NetworkValidationPolicy(),
) -> RoutedEngineeringAssessment:
    """Reselect sections from calculated downstream airflow and generated route lengths.

    Existing P4 dimensions are not reused as constraints. The network engine
    selects new sections from the configured velocity, friction, size-grid, and
    aspect-ratio limits. The caller must route again with selected widths and
    revalidate clearances. This P6 assessment does not accept aggregate segment
    K as complete fitting evidence; typed per-fitting losses and the complete
    fan-system boundary are handled by the P4 engineering calculation path.
    """
    if not isinstance(snapshot, ProjectCadExportSnapshot):
        raise TypeError("snapshot must be a ProjectCadExportSnapshot.")
    if not isinstance(network, DuctNetworkExportSnapshot):
        raise TypeError("network must be a DuctNetworkExportSnapshot.")
    if not isinstance(routed, RoutedNetwork):
        raise TypeError("routed must be a RoutedNetwork.")
    if not isinstance(options, DuctDesignOptions):
        raise TypeError("options must be a DuctDesignOptions instance.")

    diagnostics: list[str] = []
    pressure_diagnostics: list[str] = []
    if snapshot.dependency_status != "CURRENT":
        diagnostics.append("Project export snapshot is not current.")
    if network.dependency_status != "CURRENT":
        diagnostics.append("P4 network snapshot is not current.")
    if routed.network_id != network.network_id or routed.network_type != network.network_type:
        diagnostics.append("Routed network identity/type does not match the P4 network.")
    if not routed.is_complete:
        diagnostics.append("Routed network contains missing routes or routing diagnostics.")
    matching = [item for item in snapshot.networks if item.network_id == network.network_id]
    if len(matching) != 1 or matching[0] != network:
        diagnostics.append("P4 network snapshot is not the unique matching network in the project snapshot.")
    source_segments = {item.segment_id: item for item in network.segments}
    routed_segments = {item.segment_id: item for item in routed.routes}
    source_ids = tuple(item.segment_id for item in network.segments)
    routed_ids = tuple(item.segment_id for item in routed.routes)
    manifest = routed.expected_source_segment_ids
    if (
        not isinstance(manifest, tuple)
        or any(not isinstance(item, str) or not item.strip() for item in manifest)
    ):
        diagnostics.append("Independent P4 source-segment manifest is unavailable or invalid.")
    elif (
        len(manifest) != len(set(manifest))
        or set(manifest) != set(source_ids)
        or len(manifest) != len(source_ids)
    ):
        diagnostics.append("Routed source-segment manifest does not match the immutable P4 snapshot.")
    if len(routed_ids) != len(set(routed_ids)):
        diagnostics.append("Duplicate routed segment IDs prevent engineering assessment.")
    if len(source_segments) != len(network.segments):
        diagnostics.append("P4 network contains duplicate segment IDs.")
    if set(source_segments) != set(routed_segments):
        diagnostics.append("Routed segment inventory does not exactly match P4 segment inventory.")
    if fitting_loss_selections is not None and not isinstance(fitting_loss_selections, Mapping):
        raise TypeError("fitting_loss_selections must be a mapping or None.")
    fitting_evidence = dict(fitting_loss_selections or {})
    if set(fitting_evidence) - set(source_segments):
        pressure_diagnostics.append("Fitting loss selections reference unknown P4 segment IDs.")
    for segment_id, evidence in fitting_evidence.items():
        if (
            not isinstance(segment_id, str) or not isinstance(evidence, (tuple, list))
            or len(evidence) != 3
        ):
            pressure_diagnostics.append(f"Fitting loss evidence for {segment_id!r} is malformed.")
            continue
        coefficient, source, reference = evidence
        if (
            isinstance(coefficient, bool) or not isinstance(coefficient, (int, float))
            or not isfinite(coefficient) or coefficient < 0
            or not isinstance(source, str) or not source.strip()
            or not isinstance(reference, str) or not reference.strip()
        ):
            pressure_diagnostics.append(
                f"Fitting loss evidence for segment {segment_id!r} needs a non-negative finite K "
                "and non-empty source/reference provenance."
            )
            continue
    # A numeric aggregate K plus free-text provenance cannot prove each fitting's
    # ReferenceVelocity (INLET/OUTLET/BRANCH/STRAIGHT_THROUGH). P6 must not mark
    # this pressure budget accepted; typed FittingInput records are resolved and
    # calculated by the P4 EngineeringOrchestrator path.
    fitting_losses_fully_selected = False
    if diagnostics:
        return RoutedEngineeringAssessment(None, None, (), tuple(diagnostics))

    terminals = tuple(
        item for item in snapshot.terminals
        if item.network_id == network.network_id and item.system_id == network.system_id
    )
    if not terminals:
        diagnostics.append("No project terminal snapshots are mapped to this network.")
    expected_kind = "diffuser" if network.network_type == "SUPPLY" else "return_grille"
    terminal_models: list[DuctTerminal] = []
    for terminal in terminals:
        if terminal.air_terminal_kind != expected_kind:
            diagnostics.append(
                f"Terminal {terminal.air_terminal_id!r} has kind {terminal.air_terminal_kind!r}; "
                f"{network.network_type} requires {expected_kind!r}."
            )
            continue
        if terminal.identity_availability is not DataAvailability.AVAILABLE:
            diagnostics.append(f"Terminal {terminal.air_terminal_id!r} identity is unavailable.")
            continue
        if terminal.dependency_status != "CURRENT":
            diagnostics.append(f"Terminal {terminal.air_terminal_id!r} is not current.")
            continue
        if not terminal.placement.has_coordinates:
            diagnostics.append(f"Terminal {terminal.air_terminal_id!r} has no verified placement.")
            continue
        if not terminal.terminal_id or not terminal.node_id:
            diagnostics.append(f"Terminal {terminal.air_terminal_id!r} has no exact P4 terminal/node mapping.")
            continue
        if terminal.airflow_unit != "CFM" or terminal.airflow_cfm is None:
            diagnostics.append(f"Terminal {terminal.air_terminal_id!r} has no CFM airflow demand.")
            continue
        room_terminal = any(
            rel.relationship_type == "room_terminal" and rel.status == "resolved"
            and rel.room_id == terminal.project_room_id and rel.system_id == network.system_id
            and rel.terminal_id == terminal.terminal_id
            and rel.air_terminal_id == terminal.air_terminal_id
            for rel in snapshot.relationships
        )
        terminal_network = any(
            rel.relationship_type == "terminal_network" and rel.status == "resolved"
            and rel.system_id == network.system_id and rel.terminal_id == terminal.terminal_id
            and rel.network_id == network.network_id and rel.node_id == terminal.node_id
            for rel in snapshot.relationships
        )
        if not room_terminal or not terminal_network:
            diagnostics.append(
                f"Terminal {terminal.air_terminal_id!r} relationship evidence does not match P4."
            )
            continue
        terminal_pressure_loss = terminal.pressure_loss_inwg
        terminal_pressure_provenance = terminal.pressure_loss_provenance
        if terminal_pressure_loss is None:
            terminal_pressure_loss = terminal.metadata.get("pressure_loss_inwg")
        if not terminal_pressure_provenance:
            terminal_pressure_provenance = terminal.metadata.get("pressure_loss_provenance")
        if terminal_pressure_loss is not None and not isinstance(terminal_pressure_loss, (int, float)):
            pressure_diagnostics.append(
                f"Terminal {terminal.air_terminal_id!r} pressure loss must be a finite numeric in.w.g. value."
            )
            terminal_pressure_loss = None
        elif terminal_pressure_loss is not None and (
            isinstance(terminal_pressure_loss, bool) or not isfinite(terminal_pressure_loss)
            or terminal_pressure_loss < 0
        ):
            pressure_diagnostics.append(
                f"Terminal {terminal.air_terminal_id!r} pressure loss must be finite and non-negative."
            )
            terminal_pressure_loss = None
        if terminal_pressure_loss is not None and not _has_source_reference_provenance(
            terminal_pressure_provenance
        ):
            pressure_diagnostics.append(
                f"Terminal {terminal.air_terminal_id!r} pressure loss lacks valid source/reference provenance."
            )
            terminal_pressure_loss = None
        terminal_models.append(DuctTerminal(
            terminal_id=terminal.terminal_id, node_id=terminal.node_id,
            required_airflow_cfm=terminal.airflow_cfm, room_id=terminal.project_room_id,
            pressure_loss_inwg=(
                float(terminal_pressure_loss)
                if terminal_pressure_loss is not None and terminal_pressure_provenance
                else None
            ),
            pressure_loss_data_source=(
                str(terminal_pressure_provenance.get("source"))
                if isinstance(terminal_pressure_provenance, Mapping) else None
            ),
            pressure_loss_source_reference=(
                str(terminal_pressure_provenance.get("reference"))
                if isinstance(terminal_pressure_provenance, Mapping) else None
            ),
            pressure_loss_source_revision=(
                str(terminal_pressure_provenance.get("revision"))
                if isinstance(terminal_pressure_provenance, Mapping)
                and terminal_pressure_provenance.get("revision") is not None else None
            ),
        ))
    if diagnostics:
        return RoutedEngineeringAssessment(None, None, (), tuple(diagnostics))

    node_models: list[DuctNode] = []
    node_ids: set[str] = set()
    aliases = {"SINK": NodeType.END, "SOURCE": NodeType.SOURCE}
    for node in network.nodes:
        try:
            node_type = aliases[node.node_type] if node.node_type in aliases else NodeType(node.node_type)
        except ValueError:
            diagnostics.append(
                f"P4 node {node.node_id!r} has unsupported node type {node.node_type!r}."
            )
            continue
        if node.node_id in node_ids:
            diagnostics.append(f"Duplicate P4 node ID {node.node_id!r}.")
            continue
        node_ids.add(node.node_id)
        node_models.append(DuctNode(node.node_id, node_type, node.name))
    if diagnostics:
        return RoutedEngineeringAssessment(None, None, (), tuple(diagnostics))

    segment_models: list[DuctNetworkSegment] = []
    route_lengths: list[tuple[str, float]] = []
    for segment_id, source in sorted(source_segments.items()):
        length_ft = routed_segments[segment_id].centerline_length_m / 0.3048
        if not isfinite(length_ft) or length_ft <= 0:
            diagnostics.append(f"Segment {segment_id!r} has an invalid routed centerline length.")
            continue
        if source.airflow_cfm is not None and (
            not isfinite(source.airflow_cfm) or source.airflow_cfm < 0
        ):
            diagnostics.append(f"Segment {segment_id!r} has invalid specified airflow.")
            continue
        route_lengths.append((segment_id, length_ft))
        segment_models.append(DuctNetworkSegment(
            segment_id=segment_id, start_node_id=source.start_node_id,
            end_node_id=source.end_node_id, length_ft=length_ft,
            airflow_cfm=source.airflow_cfm, width_in=None, height_in=None,
            # P6's aggregate segment-K metadata has no typed per-fitting velocity basis.
            # Keep it out of the pressure calculation; the authoritative typed fitting
            # engine is applied through the P4 recalculation workflow after schedule review.
            fitting_k=0.0,
            duct_shape=DuctShape(source.duct_shape),
            diameter_in=None,
        ))
    if diagnostics:
        return RoutedEngineeringAssessment(None, None, tuple(route_lengths), tuple(diagnostics))
    if any(item.node_id not in node_ids for item in terminal_models):
        return RoutedEngineeringAssessment(
            None, None, tuple(route_lengths),
            ("A terminal references a node absent from the P4 network.",),
        )

    try:
        model = DuctNetwork(
            network_id=network.network_id, network_type=NetworkType(network.network_type),
            nodes=tuple(node_models), segments=tuple(segment_models),
            terminals=tuple(terminal_models), source_node_id=network.source_node_id,
            source_airflow_cfm=network.source_airflow_cfm, sink_node_id=network.sink_node_id,
        )
        calculation = calculate_duct_network(model, options, validation_policy)
        critical_path = analyze_critical_path(model, calculation)
    except (TypeError, ValueError, ArithmeticError) as exc:
        return RoutedEngineeringAssessment(
            None, None, tuple(route_lengths),
            (f"Route-dependent P4 engineering calculation failed: {exc}",),
        )

    source_relationships = [
        rel for rel in snapshot.relationships
        if rel.relationship_type == "room_indoor_unit"
        and rel.status == "resolved"
        and rel.system_id == network.system_id
        and rel.room_id in set(network.mapped_room_ids)
        and rel.indoor_unit_id
    ]
    indoor_ids = {rel.indoor_unit_id for rel in source_relationships}
    fan_available_esp = None
    if len(indoor_ids) == 1:
        equipment_rows = [
            item for item in snapshot.equipment
            if item.equipment_role == "indoor_unit"
            and item.persistent_id in indoor_ids
            and item.system_id == network.system_id
            and item.identity_availability is DataAvailability.AVAILABLE
        ]
        if len(equipment_rows) == 1 and equipment_rows[0].confirmed_selection is not None:
            selection = equipment_rows[0].confirmed_selection
            if (
                selection.selection_confirmed
                and selection.confirmation_status.casefold() in {"confirmed", "verified"}
                and selection.dependency_status == "CURRENT"
                and _has_verified_esp_provenance(
                    selection.available_esp_inwg,
                    selection.available_esp_provenance,
                )
            ):
                fan_available_esp = selection.available_esp_inwg
    sized_count = sum(item.sizing_result is not None for item in calculation.segments)
    sizing_complete = sized_count == len(source_segments) and bool(source_segments)
    if not sizing_complete:
        diagnostics.append("One or more routed segments could not be re-sized from calculated downstream airflow.")
    diagnostics.extend((
        "Selected dimensions are provisional until the network is routed again using the new widths "
        "and all duct/obstacle clearances are revalidated.",
    ))
    if fitting_evidence:
        diagnostics.append(
            "Aggregate per-segment K metadata is provisional and cannot satisfy pressure acceptance "
            "without typed per-fitting ReferenceVelocity and geometry evidence; resolve the routed "
            "fitting schedule and apply it through the P4 calculation workflow."
        )
    else:
        diagnostics.append(
            "Typed per-fitting ReferenceVelocity, geometry, and source evidence are required "
            "before the routed pressure budget can be accepted through P4 recalculation."
        )
    terminal_losses_complete = True
    for terminal in terminals:
        pressure_loss = terminal.pressure_loss_inwg
        pressure_provenance = terminal.pressure_loss_provenance
        if pressure_loss is None:
            pressure_loss = terminal.metadata.get("pressure_loss_inwg")
        if not pressure_provenance:
            pressure_provenance = terminal.metadata.get("pressure_loss_provenance")
        if (
            isinstance(pressure_loss, bool)
            or not isinstance(pressure_loss, (int, float))
            or not isfinite(pressure_loss)
            or pressure_loss < 0
            or not _has_source_reference_provenance(pressure_provenance)
        ):
            terminal_losses_complete = False
            break
    diagnostics.extend(pressure_diagnostics)
    if not terminal_losses_complete:
        diagnostics.append("One or more terminal pressure losses are missing, invalid, or lack provenance.")
    pressure_budget_complete = (
        fitting_losses_fully_selected
        and terminal_losses_complete
        and fan_available_esp is not None
        and critical_path.pressure_budget_complete
    )
    fan_static_margin = None
    if pressure_budget_complete and critical_path.critical_path_pressure_loss_inwg is not None:
        fan_static_margin = fan_available_esp - critical_path.critical_path_pressure_loss_inwg
    if fan_available_esp is None:
        diagnostics.append("A confirmed indoor-unit available ESP with provenance is required for fan-static acceptance.")
    elif fan_static_margin is not None and fan_static_margin < 0:
        diagnostics.append(
            f"Fan available ESP is short of the modeled critical path by {-fan_static_margin:.4f} in.w.g."
        )
    return RoutedEngineeringAssessment(
        network_result=calculation, critical_path=critical_path,
        route_lengths_ft=tuple(route_lengths), diagnostics=tuple(diagnostics),
        fitting_losses_fully_selected=fitting_losses_fully_selected,
        duct_dimensions_reselected=sizing_complete, route_clearance_revalidated=False,
        fan_available_esp_inwg=fan_available_esp,
        fan_static_margin_inwg=fan_static_margin,
        pressure_budget_complete=pressure_budget_complete,
        fan_static_adequate=(
            fitting_losses_fully_selected
            and terminal_losses_complete
            and fan_available_esp is not None
            and fan_static_margin is not None
            and fan_static_margin >= 0.0
            and critical_path.pressure_budget_complete
        ),
    )


__all__ = ["RoutedEngineeringAssessment", "assess_routed_network_engineering"]
