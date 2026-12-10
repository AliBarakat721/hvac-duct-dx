from dataclasses import replace

import pytest

from duct_design.routing.project_adapter import (
    NetworkRoutingDiagnostic, ProjectRoutingResult, RoutedNetwork,
)
from duct_design.routing.spatial_router import RoutedSegment
from integration.project_cad_geometry import ProjectCadGeometry
from integration.project_cad_routing_export import (
    RETURN_DUCT_LAYER, SUPPLY_DUCT_LAYER,
    build_routed_duct_geometry, merge_routed_duct_geometry,
)


def _routing_result():
    return ProjectRoutingResult((
        RoutedNetwork("SUP-1", "SUPPLY", (
            RoutedSegment("S-1", ((0.0, 0.0), (2.0, 0.0)), 2.0, 0, 0.3),
        ), ()),
        RoutedNetwork("RET-1", "RETURN", (
            RoutedSegment("R-1", ((2.0, 1.0), (0.0, 1.0)), 2.0, 0, 0.25),
        ), ()),
    ))


def test_routed_centerlines_become_traceable_dxf_polylines():
    geometry = build_routed_duct_geometry(_routing_result())
    assert len(geometry.entities) == 2
    assert geometry.units == "meters"
    supply = next(item for item in geometry.entities if item.layer == SUPPLY_DUCT_LAYER)
    returned = next(item for item in geometry.entities if item.layer == RETURN_DUCT_LAYER)
    assert supply.geometry_kind == "LWPOLYLINE"
    assert supply.points_m == ((0.0, 0.0), (2.0, 0.0))
    assert {item.entity_type for item in supply.sources} == {"duct_segment", "duct_network"}
    assert returned.points_m == ((2.0, 1.0), (0.0, 1.0))


def test_incomplete_routing_result_cannot_be_exported():
    result = ProjectRoutingResult((RoutedNetwork("SUP-1", "SUPPLY", (), ()),))
    with pytest.raises(ValueError, match="no routed segments"):
        build_routed_duct_geometry(result)


def test_network_diagnostics_block_export_even_if_routes_exist():
    network = replace(_routing_result().networks[0],
        diagnostics=(NetworkRoutingDiagnostic("ROUTE_NOT_FOUND", "blocked", "S-2"),))
    with pytest.raises(ValueError, match="diagnostics"):
        build_routed_duct_geometry(ProjectRoutingResult((network,)))


def test_duplicate_network_ids_block_export():
    first = _routing_result().networks[0]
    duplicate = replace(first, routes=(
        RoutedSegment("S-2", ((0.0, 1.0), (1.0, 1.0)), 1.0, 0, 0.2),
    ))
    with pytest.raises(ValueError, match="Duplicate network ID"):
        build_routed_duct_geometry(ProjectRoutingResult((first, duplicate)))


def test_duplicate_segment_ids_across_networks_block_export():
    result = _routing_result()
    duplicate = replace(result.networks[1], routes=(
        replace(result.networks[1].routes[0], segment_id="S-1"),
    ))
    with pytest.raises(ValueError, match="Duplicate routed segment ID"):
        build_routed_duct_geometry(ProjectRoutingResult((result.networks[0], duplicate)))


@pytest.mark.parametrize("points", [
    ((0.0, 0.0),),
    ((0.0, 0.0), (0.0, 0.0)),
    ((0.0, 0.0), (float("nan"), 1.0)),
])
def test_invalid_centerline_geometry_blocks_export(points):
    result = _routing_result()
    route = replace(result.networks[0].routes[0], points_m=points)
    network = replace(result.networks[0], routes=(route,))
    with pytest.raises(ValueError):
        build_routed_duct_geometry(ProjectRoutingResult((network,)))


def test_inconsistent_centerline_length_blocks_export():
    result = _routing_result()
    route = replace(result.networks[0].routes[0], centerline_length_m=9.0)
    network = replace(result.networks[0], routes=(route,))
    with pytest.raises(ValueError, match="length"):
        build_routed_duct_geometry(ProjectRoutingResult((network,)))


def test_routed_geometry_merges_without_mutating_verified_base():
    base = ProjectCadGeometry("project-1", "meters", (), (), ())
    merged = merge_routed_duct_geometry(base, build_routed_duct_geometry(_routing_result()))
    assert base.entities == ()
    assert len(merged.entities) == 2
    assert merged.project_key == "project-1"


def test_routed_geometry_merge_rejects_duplicate_route_keys():
    base = build_routed_duct_geometry(_routing_result())
    with pytest.raises(ValueError, match="already exist"):
        merge_routed_duct_geometry(base, base)


@pytest.mark.parametrize(("field", "value"), [
    ("centerline_length_m", "2.0"),
    ("centerline_length_m", None),
    ("centerline_length_m", True),
    ("centerline_length_m", 10**400),
    ("required_width_m", "0.3"),
    ("required_width_m", None),
    ("required_width_m", True),
    ("required_width_m", 10**400),
])
def test_malformed_numeric_route_fields_block_export(field, value):
    result = _routing_result()
    route = replace(result.networks[0].routes[0], **{field: value})
    network = replace(result.networks[0], routes=(route,))
    with pytest.raises(ValueError):
        build_routed_duct_geometry(ProjectRoutingResult((network,)))


@pytest.mark.parametrize("bend_count", ["0", 0.5, True])
def test_malformed_bend_count_blocks_export(bend_count):
    result = _routing_result()
    route = replace(result.networks[0].routes[0], bend_count=bend_count)
    network = replace(result.networks[0], routes=(route,))
    with pytest.raises(ValueError, match="bend count"):
        build_routed_duct_geometry(ProjectRoutingResult((network,)))


def test_clean_partial_result_cannot_claim_independent_source_coverage():
    # S-2 is a source segment expected by the hypothetical source snapshot,
    # but the legacy routing result contains no manifest against which to
    # compare its one supplied route.
    expected_source_segment_ids = {"S-1", "S-2"}
    partial = ProjectRoutingResult((RoutedNetwork(
        "SUP-1", "SUPPLY",
        (RoutedSegment("S-1", ((0.0, 0.0), (2.0, 0.0)), 2.0, 0, 0.3),),
        (),
    ),))

    # The legacy flag describes only the supplied routes/diagnostics. It is
    # not an independent source-coverage assertion.
    assert partial.is_complete is True
    assert not hasattr(partial, "source_segment_manifest")

    geometry = build_routed_duct_geometry(partial)
    exported_segment_ids = {
        source.entity_id
        for entity in geometry.entities
        for source in entity.sources
        if source.entity_type == "duct_segment"
    }
    assert exported_segment_ids == {"S-1"}
    assert expected_source_segment_ids - exported_segment_ids == {"S-2"}
    assert not hasattr(geometry, "source_coverage_verified")
