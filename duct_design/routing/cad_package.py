"""Width-aware preliminary CAD package and fitting schedule for routed ducts.

The package contains centerlines, true 2D duct-width envelopes, and a
traceable fitting inventory. Fitting entries are explicitly schematic /
preliminary: they are not fabrication geometry or coefficient selections.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from math import hypot, isclose, isfinite
from pathlib import Path
from typing import Any, Mapping, Sequence

from shapely.geometry import LineString

from duct_design.routing.project_adapter import ProjectRoutingResult
from duct_design.routing.spatial_router import RouteObstacle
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
P6_PRELIMINARY_NOTE_LAYER = "P6_PRELIMINARY_NOTE"
P6_DUCT_SIZE_LAYER = "P6_DUCT_SIZE_LABEL"
P6_CLEARANCE_ENVELOPE_LAYER = "P6_CLEARANCE_ENVELOPE"
P6_CLEARANCE_OBSTACLE_LAYER = "P6_CLEARANCE_OBSTACLE"
P6_CLEARANCE_HOLE_LAYER = "P6_CLEARANCE_OBSTACLE_HOLE"
P6_CLEARANCE_NOTE_LAYER = "P6_CLEARANCE_NOTE"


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
    inlet_shape: str = "RECTANGULAR"
    outlet_shape: str = "RECTANGULAR"
    inlet_segment_id: str | None = None
    outlet_segment_id: str | None = None
    branch_segment_id: str | None = None
    angle_deg: float | None = None
    construction_type: str | None = None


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
        from duct_design.fitting.models import FittingInput, FittingType, ReferenceVelocity

        resolved_inputs = []
        for entry, resolution in zip(entries, resolutions, strict=True):
            fitting_input = resolution.fitting_input
            if not isinstance(fitting_input, FittingInput):
                raise ValueError(f"Fitting {entry.fitting_id!r} does not contain a typed FittingInput.")
            if fitting_input.fitting_id != entry.fitting_id:
                raise ValueError(
                    f"Typed fitting identity {fitting_input.fitting_id!r} does not match "
                    f"schedule identity {entry.fitting_id!r}."
                )
            if fitting_input.segment_id not in entry.connected_segment_ids:
                raise ValueError(
                    f"Fitting {entry.fitting_id!r} references segment {fitting_input.segment_id!r} "
                    "outside its scheduled connected-segment inventory."
                )
            if entry.segment_id is not None:
                expected_segment_id = entry.segment_id
            else:
                reference = ReferenceVelocity(fitting_input.coefficient.reference_velocity)
                expected_segment_id = {
                    ReferenceVelocity.INLET: entry.inlet_segment_id,
                    ReferenceVelocity.STRAIGHT_THROUGH: entry.inlet_segment_id,
                    ReferenceVelocity.OUTLET: entry.outlet_segment_id,
                    ReferenceVelocity.BRANCH: entry.branch_segment_id,
                    ReferenceVelocity.USER_DEFINED: fitting_input.segment_id,
                }[reference]
            if not expected_segment_id:
                raise ValueError(
                    f"Fitting {entry.fitting_id!r} has no explicit segment identity for "
                    f"ReferenceVelocity={fitting_input.coefficient.reference_velocity}."
                )
            if fitting_input.segment_id != expected_segment_id:
                raise ValueError(
                    f"Fitting {entry.fitting_id!r} uses segment {fitting_input.segment_id!r}, "
                    f"but scheduled ReferenceVelocity requires segment {expected_segment_id!r}."
                )
            geometry = fitting_input.geometry
            if geometry is None:
                raise ValueError(f"Fitting {entry.fitting_id!r} has no typed fitting geometry.")
            for side in ("inlet", "outlet"):
                shape = str(getattr(entry, f"{side}_shape", "RECTANGULAR")).upper()
                if shape == "ROUND":
                    expected_diameter = getattr(entry, f"{side}_width_in")
                    if expected_diameter is None:
                        expected_diameter = getattr(entry, f"{side}_height_in")
                    actual_diameter = getattr(geometry, f"{side}_diameter_in")
                    if (
                        side == "outlet"
                        and actual_diameter is None
                        and fitting_input.fitting_type is FittingType.ELBOW_ROUND
                        and entry.outlet_width_in == entry.inlet_width_in
                    ):
                        actual_diameter = geometry.inlet_diameter_in
                    if expected_diameter is not None and (
                        actual_diameter is None
                        or not isclose(
                            float(actual_diameter), float(expected_diameter),
                            rel_tol=1e-6, abs_tol=1e-6,
                        )
                    ):
                        raise ValueError(
                            f"Fitting {entry.fitting_id!r} {side} round diameter does not "
                            "match the scheduled section dimension."
                        )
                elif shape == "RECTANGULAR":
                    for dimension in ("width", "height"):
                        expected_value = getattr(entry, f"{side}_{dimension}_in")
                        actual_value = getattr(geometry, f"{side}_{dimension}_in")
                        if (
                            side == "outlet"
                            and actual_value is None
                            and fitting_input.fitting_type is FittingType.ELBOW_90_RECTANGULAR
                            and getattr(entry, f"outlet_{dimension}_in")
                            == getattr(entry, f"inlet_{dimension}_in")
                        ):
                            actual_value = getattr(geometry, f"inlet_{dimension}_in")
                        if expected_value is not None and (
                            actual_value is None
                            or not isclose(
                                float(actual_value), float(expected_value),
                                rel_tol=1e-6, abs_tol=1e-6,
                            )
                        ):
                            raise ValueError(
                                f"Fitting {entry.fitting_id!r} {side} {dimension} does not "
                                "match the scheduled section dimension."
                            )
                else:
                    raise ValueError(
                        f"Fitting {entry.fitting_id!r} has unsupported scheduled shape {shape!r}."
                    )
            resolved_inputs.append(fitting_input)
        return tuple(resolved_inputs)

    @property
    def fitting_inputs(self) -> tuple[Any, ...]:
        """Return all networks only when every scheduled fitting is resolved."""
        return tuple(
            fitting
            for network_id in dict.fromkeys(item.network_id for item in self.fitting_schedule)
            for fitting in self.fitting_inputs_for_network(network_id)
        )


def _two_port_turn_kind(
    incoming_route: object,
    outgoing_route: object,
) -> str:
    """Classify the directed turn where two routed segments meet."""
    incoming_points = getattr(incoming_route, "points_m", ())
    outgoing_points = getattr(outgoing_route, "points_m", ())
    if len(incoming_points) < 2 or len(outgoing_points) < 2:
        return "UNSUPPORTED"
    node = incoming_points[-1]
    if node != outgoing_points[0]:
        return "UNSUPPORTED"
    incoming = (node[0] - incoming_points[-2][0], node[1] - incoming_points[-2][1])
    outgoing = (outgoing_points[1][0] - node[0], outgoing_points[1][1] - node[1])
    denominator = hypot(*incoming) * hypot(*outgoing)
    if not isfinite(denominator) or denominator <= 0:
        return "UNSUPPORTED"
    cosine = (incoming[0] * outgoing[0] + incoming[1] * outgoing[1]) / denominator
    if abs(cosine) <= 1e-8:
        return "ELBOW_90"
    if cosine >= 1.0 - 1e-8:
        return "STRAIGHT"
    return "UNSUPPORTED"


def _segment_dimensions(
    segment: object,
    override: tuple[float, float] | None = None,
) -> tuple[float | None, float | None]:
    if override is not None:
        return override
    if str(getattr(segment, "duct_shape", "RECTANGULAR")).upper() == "ROUND":
        diameter = getattr(segment, "diameter_in", None)
        return diameter, diameter
    return getattr(segment, "width_in", None), getattr(segment, "height_in", None)


def _validate_route_against_p4(
    *,
    network: DuctNetworkExportSnapshot,
    routes: Sequence[object],
    dimension_overrides: Mapping[str, tuple[float, float]] | None = None,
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
        dimensions = (dimension_overrides or {}).get(
            source.segment_id, _segment_dimensions(source)
        )
        if (
            not isinstance(dimensions, (tuple, list)) or len(dimensions) != 2
            or isinstance(dimensions[0], bool)
            or not isinstance(dimensions[0], (int, float))
            or not isfinite(dimensions[0]) or dimensions[0] <= 0
            or (
                dimensions[1] is not None
                and (
                    isinstance(dimensions[1], bool)
                    or not isinstance(dimensions[1], (int, float))
                    or not isfinite(dimensions[1]) or dimensions[1] <= 0
                )
            )
        ):
            raise ValueError(f"Segment {source.segment_id!r} has no valid selected duct dimensions.")
        expected_width_m = dimensions[0] * 0.0254
        if not isclose(route.required_width_m, expected_width_m, rel_tol=1e-9, abs_tol=1e-9):
            raise ValueError(
                f"Route {route.segment_id!r} width does not match its selected segment width."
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
    segment_dimension_overrides_in: Mapping[tuple[str, str], tuple[float, float]] | None = None,
    ashrae_database: Any | None = None,
    fitting_resolution_rules: Mapping[str, Any] | None = None,
    air_density_kg_m3: float | None = None,
    obstacles: Sequence[RouteObstacle] = (),
    clearance_m: float = 0.05,
) -> RoutedCadPackage:
    """Build traceable centerlines, width envelopes, and a topology fitting schedule.

    Width outlines and duct-plus-clearance envelopes are Shapely swept envelopes
    of each routed centerline. Approved obstacle outlines and holes are included
    for visual clearance review. Junction overlap is retained as a schematic
    representation. The fitting schedule identifies elbows, tees, and size
    transitions, but does not invent fitting lengths, radii, turning vanes,
    dampers, or loss coefficients. All generated geometry is plan-view only.
    When an ASHRAE database, reviewed rules, and air density are supplied, each
    schedule entry is resolved. The returned package refuses to expose a partial
    fitting-input list through its fitting_inputs property.
    """
    if not isinstance(result, ProjectRoutingResult):
        raise TypeError("result must be a ProjectRoutingResult.")
    if not result.networks or not result.is_complete:
        raise ValueError("A complete, diagnostic-free routing result is required.")
    if (
        isinstance(clearance_m, bool)
        or not isinstance(clearance_m, (int, float))
        or not isfinite(clearance_m)
        or clearance_m < 0
    ):
        raise ValueError("clearance_m must be finite and non-negative.")
    if isinstance(outline_resolution, bool) or not isinstance(outline_resolution, int) or outline_resolution < 1:
        raise ValueError("outline_resolution must be a positive integer.")
    network_map = {item.network_id: item for item in networks}
    if len(network_map) != len(tuple(networks)):
        raise ValueError("Network snapshot IDs must be unique.")
    routed_ids = {item.network_id for item in result.networks}
    if routed_ids != set(network_map):
        raise ValueError("Routed networks and source network snapshots must match exactly.")

    if segment_dimension_overrides_in is not None and not isinstance(segment_dimension_overrides_in, Mapping):
        raise TypeError("segment_dimension_overrides_in must be a mapping or None.")
    dimension_overrides: dict[tuple[str, str], tuple[float, float]] = {}
    for key, dimensions in (segment_dimension_overrides_in or {}).items():
        if (
            not isinstance(key, tuple) or len(key) != 2
            or any(not isinstance(part, str) or not part.strip() for part in key)
            or not isinstance(dimensions, (tuple, list)) or len(dimensions) != 2
            or any(
                isinstance(value, bool) or not isinstance(value, (int, float))
                or not isfinite(value) or value <= 0
                for value in dimensions
            )
        ):
            raise ValueError(
                "Selected dimension overrides must map (network_id, segment_id) "
                "to positive finite width/height pairs."
            )
        dimension_overrides[key] = (float(dimensions[0]), float(dimensions[1]))
    valid_keys = {
        (network_id, segment_id)
        for network_id, network in network_map.items()
        for segment_id in (item.segment_id for item in network.segments)
    }
    if set(dimension_overrides) - valid_keys:
        raise ValueError("Selected dimension overrides reference an unknown P4 network or segment.")


    entities: list[GeneratedCadGeometry] = []
    schedule: list[FittingScheduleEntry] = []
    for obstacle in obstacles:
        exterior = tuple((float(x), float(y)) for x, y in obstacle.exterior)
        if len(exterior) > 1 and exterior[0] == exterior[-1]:
            exterior = exterior[:-1]
        if len(exterior) < 3:
            raise ValueError(f"Clearance obstacle {obstacle.obstacle_id!r} has invalid exterior geometry.")
        entities.append(GeneratedCadGeometry(
            key=("clearance_obstacle", obstacle.obstacle_id, "exterior"),
            geometry_kind="LWPOLYLINE",
            layer=P6_CLEARANCE_OBSTACLE_LAYER,
            points_m=exterior,
            sources=(GeometrySourceReference(
                "cad_obstacle", obstacle.obstacle_id, "approved_clearance_obstacle"
            ),),
            closed=True,
        ))
        for hole_index, hole in enumerate(obstacle.holes):
            hole_points = tuple((float(x), float(y)) for x, y in hole)
            if len(hole_points) > 1 and hole_points[0] == hole_points[-1]:
                hole_points = hole_points[:-1]
            if len(hole_points) < 3:
                raise ValueError(
                    f"Clearance obstacle {obstacle.obstacle_id!r} hole {hole_index} is invalid."
                )
            entities.append(GeneratedCadGeometry(
                key=("clearance_obstacle_hole", obstacle.obstacle_id, str(hole_index)),
                geometry_kind="LWPOLYLINE",
                layer=P6_CLEARANCE_HOLE_LAYER,
                points_m=hole_points,
                sources=(GeometrySourceReference(
                    "cad_obstacle", obstacle.obstacle_id, "approved_clearance_obstacle_hole"
                ),),
                closed=True,
            ))
    for routed_network in result.networks:
        source_network = network_map[routed_network.network_id]
        source_segments = {item.segment_id: item for item in source_network.segments}
        route_by_id = {item.segment_id: item for item in routed_network.routes}
        network_dimension_overrides = {
            segment_id: dimensions
            for (network_id, segment_id), dimensions in dimension_overrides.items()
            if network_id == routed_network.network_id
        }
        if routed_network.network_type != source_network.network_type:
            raise ValueError(f"Routed network type does not match P4 network {source_network.network_id!r}.")
        if len(route_by_id) != len(routed_network.routes):
            raise ValueError(f"Routed network {source_network.network_id!r} contains duplicate segment routes.")
        _validate_route_against_p4(
            network=source_network, routes=routed_network.routes,
            dimension_overrides=network_dimension_overrides,
        )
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
            clearance_envelope = line.buffer(
                route.required_width_m / 2.0 + float(clearance_m),
                cap_style="flat",
                join_style="mitre",
                mitre_limit=2.0,
                quad_segs=outline_resolution,
            )
            clearance_polygons = (
                tuple(clearance_envelope.geoms)
                if hasattr(clearance_envelope, "geoms")
                else (clearance_envelope,)
            )
            for envelope_index, clearance_polygon in enumerate(clearance_polygons):
                if clearance_polygon.is_empty or not clearance_polygon.is_valid:
                    raise ValueError(
                        f"Could not create a valid clearance envelope for {route.segment_id!r}."
                    )
                clearance_points = tuple(
                    (float(x), float(y))
                    for x, y in list(clearance_polygon.exterior.coords)[:-1]
                )
                entities.append(GeneratedCadGeometry(
                    key=(
                        "clearance_envelope", routed_network.network_id,
                        f"{route.segment_id}:{envelope_index}",
                    ),
                    geometry_kind="LWPOLYLINE",
                    layer=P6_CLEARANCE_ENVELOPE_LAYER,
                    points_m=clearance_points,
                    sources=source_refs,
                    closed=True,
                ))
            width_in, height_in = _segment_dimensions(
                source_segment, network_dimension_overrides.get(route.segment_id)
            )
            label_line = LineString(route.points_m)
            label_midpoint = label_line.interpolate(0.5, normalized=True)
            first_dx = route.points_m[1][0] - route.points_m[0][0]
            first_dy = route.points_m[1][1] - route.points_m[0][1]
            first_length = hypot(first_dx, first_dy)
            if first_length <= 0:
                raise ValueError(f"Cannot annotate zero-length route {route.segment_id!r}.")
            label_offset_m = 0.12
            label_point = (
                float(label_midpoint.x - first_dy / first_length * label_offset_m),
                float(label_midpoint.y + first_dx / first_length * label_offset_m),
            )
            if str(source_segment.duct_shape).upper() == "ROUND":
                size_label = f"D={width_in:g} in"
            else:
                size_label = f"{width_in:g} x {height_in:g} in"
            entities.append(GeneratedCadGeometry(
                key=("duct_size_label", routed_network.network_id, route.segment_id),
                geometry_kind="TEXT",
                layer=P6_DUCT_SIZE_LAYER,
                points_m=(label_point,),
                sources=(
                    GeometrySourceReference(
                        "duct_segment", route.segment_id, "selected_duct_size_annotation"
                    ),
                    GeometrySourceReference(
                        "duct_network", routed_network.network_id, "selected_duct_size_annotation"
                    ),
                ),
                text=size_label,
                text_height_m=0.08,
            ))
            for bend_index, point in enumerate(route.points_m[1:-1], start=1):
                schedule.append(FittingScheduleEntry(
                    fitting_id=f"{routed_network.network_id}:{route.segment_id}:ELBOW:{bend_index}",
                    network_id=routed_network.network_id,
                    fitting_type=f"ELBOW_90_{source_segment.duct_shape}",
                    node_id=None,
                    segment_id=route.segment_id,
                    connected_segment_ids=(route.segment_id,),
                    location_m=point,
                    inlet_width_in=width_in,
                    inlet_height_in=height_in,
                    outlet_width_in=width_in,
                    outlet_height_in=height_in,
                    inlet_shape=source_segment.duct_shape,
                    outlet_shape=source_segment.duct_shape,
                    inlet_segment_id=route.segment_id,
                    outlet_segment_id=route.segment_id,
                    angle_deg=90.0,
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
                segment_id: _segment_dimensions(
                    source_segments[segment_id], network_dimension_overrides.get(segment_id)
                )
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
                inlet_shape = str(source_segments[inlet_id].duct_shape).upper()
                outlet_shape = str(source_segments[outlet_id].duct_shape).upper()
                section_change = inlet_size != outlet_size or inlet_shape != outlet_shape
                turn_kind = (
                    _two_port_turn_kind(route_by_id[inlet_id], route_by_id[outlet_id])
                    if flow_direction_known else "UNSUPPORTED"
                )
                if section_change:
                    if not flow_direction_known:
                        status = "FLOW_DIRECTION_UNRESOLVED_MANUAL_REVIEW"
                        fitting_type = (
                            f"{source_segments[inlet_id].duct_shape}_TO_"
                            f"{source_segments[outlet_id].duct_shape}_TRANSITION"
                        )
                    elif turn_kind == "ELBOW_90":
                        status = "COMBINED_ELBOW_TRANSITION_REQUIRES_MANUAL_GEOMETRY_AND_LOSS_REVIEW"
                        fitting_type = "ELBOW_WITH_TRANSITION"
                    elif turn_kind == "UNSUPPORTED":
                        status = "UNSUPPORTED_TWO_PORT_TURN_REQUIRES_MANUAL_REVIEW"
                        fitting_type = "UNSUPPORTED_TWO_PORT_TURN"
                    else:
                        if inlet_shape != outlet_shape:
                            status = "PRELIMINARY_REQUIRES_MIXED_SHAPE_TRANSITION_GEOMETRY_AND_LOSS_REVIEW"
                        else:
                            status = (
                                "PRELIMINARY_REQUIRES_TRANSITION_LENGTH_AND_OFFSET_SELECTION"
                                if all(value is not None for value in (*inlet_size, *outlet_size))
                                else "SIZE_DATA_INCOMPLETE_MANUAL_REVIEW"
                            )
                        fitting_type = (
                            f"{inlet_shape}_TRANSITION"
                            if inlet_shape == outlet_shape
                            else f"{inlet_shape}_TO_{outlet_shape}_TRANSITION"
                        )
                    schedule.append(FittingScheduleEntry(
                        fitting_id=f"{routed_network.network_id}:{node_id}:TRANSITION",
                        network_id=routed_network.network_id,
                        fitting_type=fitting_type,
                        node_id=node_id,
                        segment_id=None,
                        connected_segment_ids=unique,
                        location_m=node_xy[node_id],
                        inlet_width_in=inlet_size[0],
                        inlet_height_in=inlet_size[1],
                        outlet_width_in=outlet_size[0],
                        outlet_height_in=outlet_size[1],
                        status=status,
                        inlet_shape=inlet_shape,
                        outlet_shape=outlet_shape,
                        inlet_segment_id=inlet_id if flow_direction_known else None,
                        outlet_segment_id=outlet_id if flow_direction_known else None,
                    ))
                elif turn_kind == "ELBOW_90":
                    shape = inlet_shape
                    schedule.append(FittingScheduleEntry(
                        fitting_id=f"{routed_network.network_id}:{node_id}:ELBOW",
                        network_id=routed_network.network_id,
                        fitting_type=f"ELBOW_90_{shape}",
                        node_id=node_id,
                        segment_id=None,
                        connected_segment_ids=unique,
                        location_m=node_xy[node_id],
                        inlet_width_in=inlet_size[0],
                        inlet_height_in=inlet_size[1],
                        outlet_width_in=outlet_size[0],
                        outlet_height_in=outlet_size[1],
                        status="PRELIMINARY_REQUIRES_RADIUS_AND_LOSS_SELECTION",
                        inlet_shape=shape,
                        outlet_shape=shape,
                        inlet_segment_id=inlet_id,
                        outlet_segment_id=outlet_id,
                    ))
                elif turn_kind == "UNSUPPORTED":
                    schedule.append(FittingScheduleEntry(
                        fitting_id=f"{routed_network.network_id}:{node_id}:TURN",
                        network_id=routed_network.network_id,
                        fitting_type="UNSUPPORTED_TWO_PORT_TURN",
                        node_id=node_id,
                        segment_id=None,
                        connected_segment_ids=unique,
                        location_m=node_xy[node_id],
                        inlet_width_in=inlet_size[0],
                        inlet_height_in=inlet_size[1],
                        outlet_width_in=outlet_size[0],
                        outlet_height_in=outlet_size[1],
                        status="UNSUPPORTED_TWO_PORT_TURN_REQUIRES_MANUAL_REVIEW",
                        inlet_shape=inlet_shape,
                        outlet_shape=outlet_shape,
                        inlet_segment_id=inlet_id if flow_direction_known else None,
                        outlet_segment_id=outlet_id if flow_direction_known else None,
                    ))
            elif len(unique) >= 3:
                # Topology and airflow magnitude do not prove physical run/branch ports.
                is_three_port = len(unique) == 3
                shapes = {str(source_segments[item].duct_shape).upper() for item in unique}
                common_shape = next(iter(shapes)) if len(shapes) == 1 else None
                fitting_type = (
                    f"{common_shape}_TEE" if is_three_port and common_shape
                    else "MIXED_SHAPE_TEE" if is_three_port
                    else "UNSUPPORTED_MULTI_PORT_JUNCTION"
                )
                schedule.append(FittingScheduleEntry(
                    fitting_id=f"{routed_network.network_id}:{node_id}:TEE",
                    network_id=routed_network.network_id,
                    fitting_type=fitting_type,
                    node_id=node_id,
                    segment_id=None,
                    connected_segment_ids=unique,
                    location_m=node_xy[node_id],
                    inlet_width_in=None,
                    inlet_height_in=None,
                    outlet_width_in=None,
                    outlet_height_in=None,
                    inlet_shape=common_shape or "MIXED",
                    outlet_shape=common_shape or "MIXED",
                    status=(
                        "PRELIMINARY_REQUIRES_EXPLICIT_RUN_BRANCH_IDENTIFICATION_AND_LOSS_SELECTION"
                        if is_three_port
                        else "UNSUPPORTED_MULTI_PORT_JUNCTION_REQUIRES_MANUAL_REVIEW"
                    ),
                ))

    generated_points = tuple(
        point
        for entity in entities
        if entity.layer not in {P6_CLEARANCE_OBSTACLE_LAYER, P6_CLEARANCE_HOLE_LAYER}
        for point in entity.points_m
    )
    if not generated_points:
        raise ValueError("A routed CAD package requires at least one generated route point.")
    note_sources = tuple(
        GeometrySourceReference(
            "duct_network", network_id, "preliminary_not_for_construction_note"
        )
        for network_id in sorted(network_map)
    )
    entities.append(GeneratedCadGeometry(
        key=("preliminary_note", "P6", "NOT_FOR_CONSTRUCTION"),
        geometry_kind="TEXT",
        layer=P6_PRELIMINARY_NOTE_LAYER,
        points_m=((
            min(point[0] for point in generated_points),
            max(point[1] for point in generated_points) + 0.30,
        ),),
        sources=note_sources,
        text="PRELIMINARY - NOT FOR CONSTRUCTION",
        text_height_m=0.20,
    ))
    entities.append(GeneratedCadGeometry(
        key=("clearance_note", "P6", "ROUTE_CLEARANCE"),
        geometry_kind="TEXT",
        layer=P6_CLEARANCE_NOTE_LAYER,
        points_m=((
            min(point[0] for point in generated_points),
            max(point[1] for point in generated_points) + 0.12,
        ),),
        sources=note_sources,
        text=f"ROUTE CLEARANCE: {float(clearance_m) * 1000.0:g} mm",
        text_height_m=0.08,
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
        "project_status", "fitting_id", "network_id", "fitting_type", "node_id", "segment_id",
        "connected_segment_ids", "inlet_segment_id", "outlet_segment_id",
        "branch_segment_id", "location_x_m", "location_y_m",
        "inlet_width_in", "inlet_height_in", "outlet_width_in",
        "outlet_height_in", "inlet_shape", "outlet_shape", "status", "resolution_status", "resolution_message",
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
                "project_status": "PRELIMINARY - NOT FOR CONSTRUCTION",
                "fitting_id": item.fitting_id,
                "network_id": item.network_id,
                "fitting_type": item.fitting_type,
                "node_id": item.node_id or "",
                "segment_id": item.segment_id or "",
                "connected_segment_ids": ";".join(item.connected_segment_ids),
                "inlet_segment_id": item.inlet_segment_id or "",
                "outlet_segment_id": item.outlet_segment_id or "",
                "branch_segment_id": item.branch_segment_id or "",
                "location_x_m": item.location_m[0],
                "location_y_m": item.location_m[1],
                "inlet_width_in": item.inlet_width_in,
                "inlet_height_in": item.inlet_height_in,
                "outlet_width_in": item.outlet_width_in,
                "outlet_height_in": item.outlet_height_in,
                "inlet_shape": item.inlet_shape,
                "outlet_shape": item.outlet_shape,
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
