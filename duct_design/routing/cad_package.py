"""Width-aware preliminary CAD package and fitting schedule for routed ducts.

The package contains centerlines, true 2D duct-width envelopes, and a
traceable fitting inventory. Fitting entries are explicitly schematic /
preliminary: they are not fabrication geometry or coefficient selections.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from shapely.geometry import LineString

from duct_design.routing.project_adapter import ProjectRoutingResult
from integration.project_cad_geometry import (
    GeneratedCadGeometry,
    GeometrySourceReference,
    ProjectCadGeometry,
)
from integration.project_cad_export import DuctNetworkExportSnapshot

SUPPLY_DUCT_LAYER = "HVAC_DUCT_SUPPLY"
RETURN_DUCT_LAYER = "HVAC_DUCT_RETURN"
SUPPLY_OUTLINE_LAYER = "HVAC_DUCT_SUPPLY_OUTLINE"
RETURN_OUTLINE_LAYER = "HVAC_DUCT_RETURN_OUTLINE"


@dataclass(frozen=True)
class FittingScheduleEntry:
    """A topology-derived fitting requirement, not a selected product."""

    fitting_id: str
    network_id: str
    fitting_type: str
    node_id: str | None
    segment_id: str | None
    connected_segment_ids: tuple[str, ...]
    location_m: tuple[float, float]
    inlet_width_in: float | None
    inlet_height_in: float | None
    outlet_width_in: float | None
    outlet_height_in: float | None
    status: str = "PRELIMINARY_REQUIRES_ENGINEERING_SELECTION"


@dataclass(frozen=True)
class RoutedCadPackage:
    geometry: ProjectCadGeometry
    fitting_schedule: tuple[FittingScheduleEntry, ...]
    fitting_resolutions: tuple[Any, ...] = ()

    @property
    def is_complete(self) -> bool:
        return bool(self.geometry.entities)

    def fitting_inputs_for_network(self, network_id: str) -> tuple[Any, ...]:
        """Return one network's complete fitting set, refusing partial results."""
        if not isinstance(network_id, str) or not network_id.strip():
            raise ValueError("network_id must be non-empty.")
        entries = tuple(item for item in self.fitting_schedule if item.network_id == network_id)
        if not entries:
            return ()
        if len(self.fitting_resolutions) != len(self.fitting_schedule):
            raise ValueError("Fitting schedule has not been resolved against an ASHRAE database.")
        scheduled_ids = tuple(item.fitting_id for item in self.fitting_schedule)
        resolution_ids = tuple(item.fitting_id for item in self.fitting_resolutions)
        if len(set(scheduled_ids)) != len(scheduled_ids):
            raise ValueError("Fitting schedule contains duplicate fitting identities.")
        if len(set(resolution_ids)) != len(resolution_ids):
            raise ValueError("ASHRAE fitting resolutions contain duplicate fitting identities.")
        if set(resolution_ids) != set(scheduled_ids):
            raise ValueError("ASHRAE fitting-resolution identities do not match the fitting schedule.")
        required_ids = {item.fitting_id for item in entries}
        resolution_by_id = {item.fitting_id: item for item in self.fitting_resolutions}
        resolutions = tuple(resolution_by_id[item.fitting_id] for item in entries)
        if len(resolutions) != len(required_ids):
            raise ValueError(f"Network {network_id!r} fitting resolutions are incomplete.")
        unresolved = [item for item in resolutions if item.fitting_input is None]
        if unresolved:
            details = "; ".join(f"{item.fitting_id}: {item.status} - {item.message}" for item in unresolved)
            raise ValueError("Fitting schedule is not fully calculable: " + details)
        return tuple(item.fitting_input for item in resolutions if item.fitting_input is not None)

    @property
    def fitting_inputs(self) -> tuple[Any, ...]:
        """Return all networks only when every scheduled fitting is resolved."""
        return tuple(
            fitting
            for network_id in dict.fromkeys(item.network_id for item in self.fitting_schedule)
            for fitting in self.fitting_inputs_for_network(network_id)
        )


def _segment_dimensions(segment: object) -> tuple[float | None, float | None]:
    return getattr(segment, "width_in", None), getattr(segment, "height_in", None)


def _validate_route_against_p4(
    *,
    network: DuctNetworkExportSnapshot,
    routes: Sequence[object],
) -> None:
    """Fail closed when routed geometry disagrees with the canonical P4 graph."""
    from math import hypot, isclose, isfinite
    from shapely.geometry import LineString

    nodes = {item.node_id: item for item in network.nodes}
    if len(nodes) != len(network.nodes):
        raise ValueError(f"P4 network {network.network_id!r} contains duplicate node IDs.")
    segments = {item.segment_id: item for item in network.segments}
    if len(segments) != len(network.segments):
        raise ValueError(f"P4 network {network.network_id!r} contains duplicate segment IDs.")
    endpoints: dict[str, list[tuple[float, float, str]]] = {}
    for route in routes:
        source = segments.get(route.segment_id)
        if source is None:
            raise ValueError(f"Route {route.segment_id!r} has no matching P4 segment.")
        if source.start_node_id not in nodes or source.end_node_id not in nodes:
            raise ValueError(f"P4 segment {source.segment_id!r} references an unknown node.")
        if source.width_in is None or not isfinite(source.width_in) or source.width_in <= 0:
            raise ValueError(f"P4 segment {source.segment_id!r} has no valid width.")
        expected_width_m = source.width_in * 0.0254
        if not isclose(route.required_width_m, expected_width_m, rel_tol=1e-9, abs_tol=1e-9):
            raise ValueError(
                f"Route {route.segment_id!r} width does not match its P4 segment width."
            )
        points = tuple(route.points_m)
        if len(points) < 2:
            raise ValueError(f"Route {route.segment_id!r} must contain at least two points.")
        if any(
            len(point) != 2
            or any(isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value)
                   for value in point)
            for point in points
        ):
            raise ValueError(f"Route {route.segment_id!r} contains invalid metre coordinates.")
        if any(
            (a[0] == b[0]) == (a[1] == b[1])
            for a, b in zip(points, points[1:])
        ):
            raise ValueError(f"Route {route.segment_id!r} contains a zero-length or non-orthogonal leg.")
        line = LineString(points)
        if not line.is_simple or line.length <= 0:
            raise ValueError(f"Route {route.segment_id!r} is self-intersecting or degenerate.")
        measured_length = sum(
            hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:])
        )
        if not isclose(route.centerline_length_m, measured_length, rel_tol=1e-8, abs_tol=1e-8):
            raise ValueError(f"Route {route.segment_id!r} stored length disagrees with its geometry.")
        if route.bend_count != len(points) - 2:
            raise ValueError(f"Route {route.segment_id!r} bend count disagrees with its geometry.")
        for node_id, point in (
            (source.start_node_id, points[0]),
            (source.end_node_id, points[-1]),
        ):
            node_placement = nodes[node_id].placement
            if node_placement.has_coordinates and (
                not isclose(point[0], node_placement.x_m, rel_tol=0.0, abs_tol=1e-8)
                or not isclose(point[1], node_placement.y_m, rel_tol=0.0, abs_tol=1e-8)
            ):
                raise ValueError(
                    f"Route {route.segment_id!r} endpoint does not match the explicit "
                    f"spatial placement of P4 node {node_id!r}."
                )
        endpoints.setdefault(source.start_node_id, []).append((points[0][0], points[0][1], source.segment_id))
        endpoints.setdefault(source.end_node_id, []).append((points[-1][0], points[-1][1], source.segment_id))
    for node_id, claims in endpoints.items():
        reference = claims[0][:2]
        if any(
            not isclose(x, reference[0], rel_tol=0.0, abs_tol=1e-8)
            or not isclose(y, reference[1], rel_tol=0.0, abs_tol=1e-8)
            for x, y, _ in claims[1:]
        ):
            raise ValueError(
                f"Routes incident to P4 node {node_id!r} do not share one geometric junction coordinate."
            )


def build_routed_cad_package(
    result: ProjectRoutingResult,
    networks: Sequence[DuctNetworkExportSnapshot],
    *,
    outline_resolution: int = 2,
    ashrae_database: Any | None = None,
    fitting_resolution_rules: Mapping[str, Any] | None = None,
    air_density_kg_m3: float | None = None,
) -> RoutedCadPackage:
    """Build traceable centerlines, width envelopes, and a topology fitting schedule.

    Width outlines are Shapely swept envelopes of each routed centerline.
    Junction overlap is retained as a schematic representation. The fitting
    schedule identifies elbows, tees, and size transitions, but does not
    invent fitting lengths, radii, turning vanes, dampers, or loss coefficients.
    When an ASHRAE database, reviewed rules, and air density are supplied, each
    schedule entry is resolved. The returned package refuses to expose a partial
    fitting-input list through its fitting_inputs property.
    """
    if not isinstance(result, ProjectRoutingResult):
        raise TypeError("result must be a ProjectRoutingResult.")
    if not result.networks or not result.is_complete:
        raise ValueError("A complete, diagnostic-free routing result is required.")
    if isinstance(outline_resolution, bool) or not isinstance(outline_resolution, int) or outline_resolution < 1:
        raise ValueError("outline_resolution must be a positive integer.")
    network_map = {item.network_id: item for item in networks}
    if len(network_map) != len(tuple(networks)):
        raise ValueError("Network snapshot IDs must be unique.")
    routed_ids = {item.network_id for item in result.networks}
    if routed_ids != set(network_map):
        raise ValueError("Routed networks and source network snapshots must match exactly.")

    entities: list[GeneratedCadGeometry] = []
    schedule: list[FittingScheduleEntry] = []
    for routed_network in result.networks:
        source_network = network_map[routed_network.network_id]
        source_segments = {item.segment_id: item for item in source_network.segments}
        route_by_id = {item.segment_id: item for item in routed_network.routes}
        if routed_network.network_type != source_network.network_type:
            raise ValueError(f"Routed network type does not match P4 network {source_network.network_id!r}.")
        if len(route_by_id) != len(routed_network.routes):
            raise ValueError(f"Routed network {source_network.network_id!r} contains duplicate segment routes.")
        _validate_route_against_p4(network=source_network, routes=routed_network.routes)
        if set(route_by_id) != set(source_segments):
            raise ValueError(
                f"Routed segment inventory does not match P4 network {source_network.network_id!r}."
            )
        centerline_layer = (
            SUPPLY_DUCT_LAYER if routed_network.network_type == "SUPPLY"
            else RETURN_DUCT_LAYER
        )
        outline_layer = (
            SUPPLY_OUTLINE_LAYER if routed_network.network_type == "SUPPLY"
            else RETURN_OUTLINE_LAYER
        )
        for route in routed_network.routes:
            source_segment = source_segments[route.segment_id]
            source_refs = (
                GeometrySourceReference(
                    "duct_segment", route.segment_id, "generated_spatial_route"
                ),
                GeometrySourceReference(
                    "duct_network", routed_network.network_id, "generated_spatial_route"
                ),
            )
            entities.append(GeneratedCadGeometry(
                key=("duct_route", routed_network.network_id, route.segment_id),
                geometry_kind="LWPOLYLINE",
                layer=centerline_layer,
                points_m=route.points_m,
                sources=source_refs,
            ))
            line = LineString(route.points_m)
            envelope = line.buffer(
                route.required_width_m / 2.0,
                cap_style="flat",
                join_style="mitre",
                mitre_limit=2.0,
                quad_segs=outline_resolution,
            )
            if envelope.is_empty or envelope.geom_type != "Polygon" or not envelope.is_valid:
                raise ValueError(
                    f"Could not create a valid duct width envelope for {route.segment_id!r}."
                )
            outline_points = tuple(
                (float(x), float(y)) for x, y in list(envelope.exterior.coords)[:-1]
            )
            entities.append(GeneratedCadGeometry(
                key=("duct_outline", routed_network.network_id, route.segment_id),
                geometry_kind="LWPOLYLINE",
                layer=outline_layer,
                points_m=outline_points,
                sources=source_refs,
                closed=True,
            ))
            width_in, height_in = _segment_dimensions(source_segment)
            for bend_index, point in enumerate(route.points_m[1:-1], start=1):
                schedule.append(FittingScheduleEntry(
                    fitting_id=f"{routed_network.network_id}:{route.segment_id}:ELBOW:{bend_index}",
                    network_id=routed_network.network_id,
                    fitting_type="ELBOW_90_RECTANGULAR",
                    node_id=None,
                    segment_id=route.segment_id,
                    connected_segment_ids=(route.segment_id,),
                    location_m=point,
                    inlet_width_in=width_in,
                    inlet_height_in=height_in,
                    outlet_width_in=width_in,
                    outlet_height_in=height_in,
                ))

        # Derive junction fittings only from the explicit P4 graph.
        incident: dict[str, list[str]] = {}
        node_xy: dict[str, tuple[float, float]] = {}
        for segment in source_network.segments:
            route = route_by_id[segment.segment_id]
            incident.setdefault(segment.start_node_id, []).append(segment.segment_id)
            incident.setdefault(segment.end_node_id, []).append(segment.segment_id)
            node_xy[segment.start_node_id] = route.points_m[0]
            node_xy[segment.end_node_id] = route.points_m[-1]
        for node_id, connected in sorted(incident.items()):
            unique = tuple(sorted(set(connected)))
            if len(unique) < 2:
                continue
            dimensions = {
                segment_id: _segment_dimensions(source_segments[segment_id])
                for segment_id in unique
            }
            if len(unique) == 2:
                incoming = [
                    segment_id for segment_id in unique
                    if source_segments[segment_id].end_node_id == node_id
                ]
                outgoing = [
                    segment_id for segment_id in unique
                    if source_segments[segment_id].start_node_id == node_id
                ]
                flow_direction_known = len(incoming) == 1 and len(outgoing) == 1
                inlet_id = incoming[0] if flow_direction_known else unique[0]
                outlet_id = outgoing[0] if flow_direction_known else unique[1]
                inlet_size, outlet_size = dimensions[inlet_id], dimensions[outlet_id]
                if inlet_size != outlet_size:
                    if not flow_direction_known:
                        status = "FLOW_DIRECTION_UNRESOLVED_MANUAL_REVIEW"
                    elif all(value is not None for value in (*inlet_size, *outlet_size)):
                        status = "PRELIMINARY_REQUIRES_TRANSITION_LENGTH_AND_OFFSET_SELECTION"
                    else:
                        status = "SIZE_DATA_INCOMPLETE_MANUAL_REVIEW"
                    schedule.append(FittingScheduleEntry(
                        fitting_id=f"{routed_network.network_id}:{node_id}:TRANSITION",
                        network_id=routed_network.network_id,
                        fitting_type="RECTANGULAR_TRANSITION",
                        node_id=node_id,
                        segment_id=None,
                        connected_segment_ids=unique,
                        location_m=node_xy[node_id],
                        inlet_width_in=inlet_size[0],
                        inlet_height_in=inlet_size[1],
                        outlet_width_in=outlet_size[0],
                        outlet_height_in=outlet_size[1],
                        status=status,
                    ))
            elif len(unique) >= 3:
                # Topology and airflow magnitude do not prove which physical
                # ports form the straight-through run and which form the branch.
                # Preserve the connected segment identities, but do not assign
                # run/branch dimensions until that relationship is explicit.
                is_three_port = len(unique) == 3
                schedule.append(FittingScheduleEntry(
                    fitting_id=f"{routed_network.network_id}:{node_id}:TEE",
                    network_id=routed_network.network_id,
                    fitting_type=(
                        "RECTANGULAR_TEE" if is_three_port
                        else "UNSUPPORTED_MULTI_PORT_JUNCTION"
                    ),
                    node_id=node_id,
                    segment_id=None,
                    connected_segment_ids=unique,
                    location_m=node_xy[node_id],
                    inlet_width_in=None,
                    inlet_height_in=None,
                    outlet_width_in=None,
                    outlet_height_in=None,
                    status=(
                        "PRELIMINARY_REQUIRES_EXPLICIT_RUN_BRANCH_IDENTIFICATION_AND_LOSS_SELECTION"
                        if is_three_port
                        else "UNSUPPORTED_MULTI_PORT_JUNCTION_REQUIRES_MANUAL_REVIEW"
                    ),
                ))

    geometry = ProjectCadGeometry(
        project_key=None,
        units="meters",
        entities=tuple(entities),
        unavailable=(),
        findings=(),
    )
    ordered_schedule = tuple(sorted(schedule, key=lambda item: item.fitting_id))
    resolution_args = (ashrae_database, fitting_resolution_rules, air_density_kg_m3)
    if any(value is not None for value in resolution_args) and not all(
        value is not None for value in resolution_args
    ):
        raise ValueError(
            "ASHRAE auto-resolution requires database, fitting_resolution_rules, and air_density_kg_m3 together."
        )
    resolutions: tuple[Any, ...] = ()
    if ashrae_database is not None:
        from duct_design.fitting.ashrae_database.auto_resolver import resolve_fitting_schedule
        resolutions = resolve_fitting_schedule(
            ordered_schedule, networks, ashrae_database, fitting_resolution_rules,
            air_density_kg_m3=air_density_kg_m3,
        )
    return RoutedCadPackage(
        geometry=geometry,
        fitting_schedule=ordered_schedule,
        fitting_resolutions=resolutions,
    )


def write_fitting_schedule_csv(
    package: RoutedCadPackage,
    destination: str | Path,
    *,
    overwrite: bool = False,
) -> Path:
    """Write the traceable preliminary fitting schedule as a standalone CSV."""
    if not isinstance(package, RoutedCadPackage):
        raise TypeError("package must be a RoutedCadPackage.")
    path = Path(destination)
    if path.suffix.lower() != ".csv":
        raise ValueError("Fitting schedule destination must use the .csv extension.")
    if not path.parent.is_dir():
        raise FileNotFoundError(f"Fitting schedule directory does not exist: {path.parent}")
    mode = "w" if overwrite else "x"
    scheduled_ids = tuple(item.fitting_id for item in package.fitting_schedule)
    if len(set(scheduled_ids)) != len(scheduled_ids):
        raise ValueError("Cannot export duplicate fitting-schedule identities.")
    if package.fitting_resolutions and len(package.fitting_resolutions) != len(scheduled_ids):
        raise ValueError("Cannot export a partial ASHRAE fitting-resolution set.")
    resolution_by_id = {item.fitting_id: item for item in package.fitting_resolutions}
    if len(resolution_by_id) != len(package.fitting_resolutions):
        raise ValueError("Cannot export duplicate fitting-resolution identities.")
    if package.fitting_resolutions and set(resolution_by_id) != set(scheduled_ids):
        raise ValueError("ASHRAE fitting-resolution identities do not match the fitting schedule.")
    fields = (
        "fitting_id", "network_id", "fitting_type", "node_id", "segment_id",
        "connected_segment_ids", "location_x_m", "location_y_m",
        "inlet_width_in", "inlet_height_in", "outlet_width_in",
        "outlet_height_in", "status", "resolution_status", "resolution_message",
        "ashrae_key", "coefficient_k", "pressure_loss_pa", "pressure_loss_inwg",
        "applicability_status",
        "source_version", "source_database_sha256",
        "evaluation_inputs", "evaluation_input_units", "evaluation_outputs",
        "evaluation_output_units", "fitting_geometry", "air_density_kg_m3",
        "air_density_unit", "reference_velocity", "reference_velocity_fpm",
    )
    with path.open(mode, encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for item in package.fitting_schedule:
            resolution = resolution_by_id.get(item.fitting_id)
            fitting_input = resolution.fitting_input if resolution else None
            coefficient = fitting_input.coefficient if fitting_input else None
            geometry = fitting_input.geometry if fitting_input else None
            reference_velocity = fitting_input.reference_velocity if fitting_input else None
            writer.writerow({
                "fitting_id": item.fitting_id,
                "network_id": item.network_id,
                "fitting_type": item.fitting_type,
                "node_id": item.node_id or "",
                "segment_id": item.segment_id or "",
                "connected_segment_ids": ";".join(item.connected_segment_ids),
                "location_x_m": item.location_m[0],
                "location_y_m": item.location_m[1],
                "inlet_width_in": item.inlet_width_in,
                "inlet_height_in": item.inlet_height_in,
                "outlet_width_in": item.outlet_width_in,
                "outlet_height_in": item.outlet_height_in,
                "status": item.status,
                "resolution_status": resolution.status if resolution else "NOT_RUN",
                "resolution_message": resolution.message if resolution else (
                    "ASHRAE fitting resolution was not requested."
                ),
                "ashrae_key": resolution.ashrae_key if resolution else "",
                "coefficient_k": resolution.coefficient_k if resolution else "",
                "pressure_loss_pa": resolution.pressure_loss_pa if resolution else "",
                "pressure_loss_inwg": resolution.pressure_loss_inwg if resolution else "",
                "applicability_status": resolution.applicability_status if resolution else "",
                "source_version": coefficient.source_version if coefficient else "",
                "source_database_sha256": coefficient.source_database_sha256 if coefficient else "",
                "evaluation_inputs": repr(coefficient.evaluation_inputs) if coefficient else "",
                "evaluation_input_units": repr(coefficient.evaluation_input_units) if coefficient else "",
                "evaluation_outputs": repr(coefficient.evaluation_outputs) if coefficient else "",
                "evaluation_output_units": repr(coefficient.evaluation_output_units) if coefficient else "",
                "fitting_geometry": repr(geometry) if geometry else "",
                "air_density_kg_m3": fitting_input.air_density_kg_m3 if fitting_input else "",
                "air_density_unit": fitting_input.air_density_unit if fitting_input else "",
                "reference_velocity": reference_velocity.value if reference_velocity else "",
                "reference_velocity_fpm": fitting_input.reference_velocity_fpm if fitting_input else "",
            })
    return path


__all__ = [
    "FittingScheduleEntry",
    "RoutedCadPackage",
    "SUPPLY_OUTLINE_LAYER",
    "RETURN_OUTLINE_LAYER",
    "build_routed_cad_package",
    "write_fitting_schedule_csv",
]
