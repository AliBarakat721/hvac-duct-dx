"""Width-aware preliminary CAD package and fitting schedule for routed ducts.

The package contains centerlines, true 2D duct-width envelopes, and a
traceable fitting inventory. Fitting entries are explicitly schematic /
preliminary: they are not fabrication geometry or coefficient selections.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isclose
from typing import Sequence

from shapely.geometry import LineString

from duct_design.routing.project_adapter import ProjectRoutingResult
from integration.project_cad_geometry import (
    GeneratedCadGeometry,
    GeometrySourceReference,
    ProjectCadGeometry,
)
from integration.project_cad_export import DuctNetworkExportSnapshot
from integration.project_cad_routing_export import (
    RETURN_DUCT_LAYER,
    SUPPLY_DUCT_LAYER,
)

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

    @property
    def is_complete(self) -> bool:
        return bool(self.geometry.entities)


def _segment_dimensions(segment: object) -> tuple[float | None, float | None]:
    return getattr(segment, "width_in", None), getattr(segment, "height_in", None)


def build_routed_cad_package(
    result: ProjectRoutingResult,
    networks: Sequence[DuctNetworkExportSnapshot],
    *,
    outline_resolution: int = 2,
) -> RoutedCadPackage:
    """Build traceable centerlines, width envelopes, and a topology fitting schedule.

    Width outlines are Shapely swept envelopes of each routed centerline.
    Junction overlap is retained as a schematic representation. The fitting
    schedule identifies elbows, tees, and size transitions, but does not
    invent fitting lengths, radii, turning vanes, dampers, or loss coefficients.
    """
    if not isinstance(result, ProjectRoutingResult):
        raise TypeError("result must be a ProjectRoutingResult.")
    if not result.networks or not result.is_complete:
        raise ValueError("A complete, diagnostic-free routing result is required.")
    if outline_resolution < 1:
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
            ordered = sorted(unique)
            reference = dimensions[ordered[0]]
            for segment_id in ordered[1:]:
                other = dimensions[segment_id]
                same_width = (
                    reference[0] is not None and other[0] is not None
                    and isclose(reference[0], other[0], rel_tol=0.0, abs_tol=1e-6)
                )
                same_height = (
                    reference[1] is not None and other[1] is not None
                    and isclose(reference[1], other[1], rel_tol=0.0, abs_tol=1e-6)
                )
                if not (same_width and same_height):
                    schedule.append(FittingScheduleEntry(
                        fitting_id=f"{routed_network.network_id}:{node_id}:TRANSITION:{segment_id}",
                        network_id=routed_network.network_id,
                        fitting_type="RECTANGULAR_TRANSITION",
                        node_id=node_id,
                        segment_id=None,
                        connected_segment_ids=unique,
                        location_m=node_xy[node_id],
                        inlet_width_in=reference[0],
                        inlet_height_in=reference[1],
                        outlet_width_in=other[0],
                        outlet_height_in=other[1],
                    ))
                    reference = other
            if len(unique) >= 3:
                schedule.append(FittingScheduleEntry(
                    fitting_id=f"{routed_network.network_id}:{node_id}:TEE",
                    network_id=routed_network.network_id,
                    fitting_type="RECTANGULAR_TEE",
                    node_id=node_id,
                    segment_id=None,
                    connected_segment_ids=unique,
                    location_m=node_xy[node_id],
                    inlet_width_in=None,
                    inlet_height_in=None,
                    outlet_width_in=None,
                    outlet_height_in=None,
                    status=(
                        "PRELIMINARY_REQUIRES_BRANCH_ORIENTATION_AND_LOSS_SELECTION"
                        if len(unique) == 3
                        else "UNSUPPORTED_MULTI_PORT_JUNCTION_REQUIRES_MANUAL_DESIGN"
                    ),
                ))

    geometry = ProjectCadGeometry(
        project_key=None,
        units="meters",
        entities=tuple(entities),
        unavailable=(),
        findings=(),
    )
    return RoutedCadPackage(
        geometry=geometry,
        fitting_schedule=tuple(sorted(schedule, key=lambda item: item.fitting_id)),
    )


__all__ = [
    "FittingScheduleEntry",
    "RoutedCadPackage",
    "SUPPLY_OUTLINE_LAYER",
    "RETURN_OUTLINE_LAYER",
    "build_routed_cad_package",
]
