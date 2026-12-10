import pytest

from duct_design.routing.project_adapter import ProjectRoutingResult, RoutedNetwork
from duct_design.routing.spatial_router import RoutedSegment
from integration.project_cad_geometry import ProjectCadGeometry
from integration.project_cad_routing_export import (
    RETURN_DUCT_LAYER,
    SUPPLY_DUCT_LAYER,
    build_routed_duct_geometry,
    merge_routed_duct_geometry,
)


def _routing_result():
    return ProjectRoutingResult((
        RoutedNetwork(
            "SUP-1",
            "SUPPLY",
            (RoutedSegment("S-1", ((0.0, 0.0), (2.0, 0.0)), 2.0, 0, 0.3),),
            (),
        ),
        RoutedNetwork(
            "RET-1",
            "RETURN",
            (RoutedSegment("R-1", ((2.0, 1.0), (0.0, 1.0)), 2.0, 0, 0.25),),
            (),
        ),
    ))


def test_routed_centerlines_become_traceable_dxf_polylines():
    geometry = build_routed_duct_geometry(_routing_result())
    assert len(geometry.entities) == 2
    supply = next(item for item in geometry.entities if item.layer == SUPPLY_DUCT_LAYER)
    returned = next(item for item in geometry.entities if item.layer == RETURN_DUCT_LAYER)
    assert supply.geometry_kind == "LWPOLYLINE"
    assert supply.points_m == ((0.0, 0.0), (2.0, 0.0))
    assert {item.entity_type for item in supply.sources} == {"duct_segment", "duct_network"}
    assert returned.points_m == ((2.0, 1.0), (0.0, 1.0))


def test_incomplete_routing_result_cannot_be_exported():
    result = ProjectRoutingResult((
        RoutedNetwork("SUP-1", "SUPPLY", (), ()),
        RoutedNetwork("RET-1", "RETURN", (), ()),
    ))
    with pytest.raises(ValueError, match="complete"):
        build_routed_duct_geometry(result)


def test_routed_geometry_merges_without_mutating_verified_base():
    base = ProjectCadGeometry(
        project_key="project-1",
        units="meters",
        entities=(),
        unavailable=(),
        findings=(),
    )
    routed = build_routed_duct_geometry(_routing_result())
    merged = merge_routed_duct_geometry(base, routed)
    assert base.entities == ()
    assert len(merged.entities) == 2
    assert merged.project_key == "project-1"


def test_routed_geometry_merge_rejects_duplicate_route_keys():
    base = build_routed_duct_geometry(_routing_result())
    with pytest.raises(ValueError, match="already exist"):
        merge_routed_duct_geometry(base, base)
