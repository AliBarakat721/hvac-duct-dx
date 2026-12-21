from __future__ import annotations

import csv
from types import SimpleNamespace

import ezdxf
import pytest

from duct_design.routing.cad_package import (
    write_fitting_schedule_csv,
    RoutedCadPackage,
    SUPPLY_OUTLINE_LAYER,
    build_routed_cad_package,
)
from duct_design.routing.obstacles import route_obstacles_from_snapshot
from duct_design.routing.project_adapter import ProjectRoutingResult, RoutedNetwork
from duct_design.routing.spatial_router import RoutedSegment
from integration.project_cad_dxf import write_project_cad_dxf
from integration.project_cad_export import (
    DuctNetworkExportSnapshot,
    DuctNodeSnapshot,
    DuctSegmentSnapshot,
    DataAvailability,
    SpatialPlacement,
    ProjectCadExportRequest,
    ProjectCadExportSnapshot,
)


def _network():
    return DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="SRC",
        system_id="SYS-1",
        nodes=(
            DuctNodeSnapshot("SRC", "SOURCE"),
            DuctNodeSnapshot("J", "JUNCTION"),
            DuctNodeSnapshot("T1", "TERMINAL"),
            DuctNodeSnapshot("T2", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot("MAIN", "SRC", "J", 10.0, 900.0, 18.0, 10.0),
            DuctSegmentSnapshot("B1", "J", "T1", 8.0, 400.0, 12.0, 8.0),
            DuctSegmentSnapshot("B2", "J", "T2", 8.0, 500.0, 14.0, 8.0),
        ),
    )


def _result():
    return ProjectRoutingResult((
        RoutedNetwork("SUP-1", "SUPPLY", (
            RoutedSegment("MAIN", ((0.0, 5.0), (4.0, 5.0)), 4.0, 0, 18.0 * 0.0254),
            RoutedSegment("B1", ((4.0, 5.0), (4.0, 0.0), (10.0, 0.0)), 11.0, 1, 12.0 * 0.0254),
            RoutedSegment("B2", ((4.0, 5.0), (4.0, 10.0), (10.0, 10.0)), 11.0, 1, 14.0 * 0.0254),
        ), ()),
    ))


def test_width_outlines_and_fitting_schedule_are_generated():
    package = build_routed_cad_package(_result(), (_network(),))
    assert package.is_complete
    assert len(package.geometry.entities) == 14
    notes = [item for item in package.geometry.entities if item.geometry_kind == "TEXT"]
    assert len(notes) == 5
    assert sum(item.text == "PRELIMINARY - NOT FOR CONSTRUCTION" for item in notes) == 1
    assert sum(item.text == "ROUTE CLEARANCE: 50 mm" for item in notes) == 1
    assert sum(item.text == "18 x 10 in" for item in notes) == 1
    assert sum(item.text == "12 x 8 in" for item in notes) == 1
    assert sum(item.text == "14 x 8 in" for item in notes) == 1
    outlines = [item for item in package.geometry.entities if item.layer == SUPPLY_OUTLINE_LAYER]
    assert len(outlines) == 3
    assert all(item.closed and len(item.points_m) >= 4 for item in outlines)
    assert sum(item.fitting_type == "ELBOW_90_RECTANGULAR" for item in package.fitting_schedule) == 2
    tees = [item for item in package.fitting_schedule if item.fitting_type == "RECTANGULAR_TEE"]
    assert len(tees) == 1
    assert tees[0].connected_segment_ids == ("B1", "B2", "MAIN")
    assert tees[0].inlet_width_in is None
    assert tees[0].inlet_height_in is None
    assert tees[0].outlet_width_in is None
    assert tees[0].outlet_height_in is None
    assert tees[0].status == (
        "PRELIMINARY_REQUIRES_EXPLICIT_RUN_BRANCH_IDENTIFICATION_AND_LOSS_SELECTION"
    )
    assert sum(item.fitting_type == "RECTANGULAR_TRANSITION" for item in package.fitting_schedule) == 0


def test_package_rejects_route_width_that_disagrees_with_p4():
    result = _result()
    network = _network()
    routed = result.networks[0]
    bad_route = RoutedSegment(
        "MAIN", ((0.0, 5.0), (4.0, 5.0)), 4.0, 0, 0.30,
    )
    bad = ProjectRoutingResult((
        RoutedNetwork("SUP-1", "SUPPLY", (bad_route, *routed.routes[1:]), ()),
    ))
    with pytest.raises(ValueError, match="width does not match"):
        build_routed_cad_package(bad, (network,))


def test_package_rejects_route_length_that_disagrees_with_centerline():
    result = _result()
    routed = result.networks[0]
    bad_route = RoutedSegment(
        "MAIN", ((0.0, 5.0), (4.0, 5.0)), 99.0, 0, 18.0 * 0.0254,
    )
    bad = ProjectRoutingResult((
        RoutedNetwork("SUP-1", "SUPPLY", (bad_route, *routed.routes[1:]), ()),
    ))
    with pytest.raises(ValueError, match="stored length"):
        build_routed_cad_package(bad, (_network(),))


def test_package_rejects_incident_segments_with_disconnected_junction_coordinates():
    result = _result()
    routed = result.networks[0]
    disconnected_branch = RoutedSegment(
        "B1", ((4.25, 5.0), (4.25, 0.0), (10.0, 0.0)),
        10.75, 1, 12.0 * 0.0254,
    )
    bad = ProjectRoutingResult((
        RoutedNetwork("SUP-1", "SUPPLY", (routed.routes[0], disconnected_branch, routed.routes[2]), ()),
    ))
    with pytest.raises(ValueError, match="geometric junction"):
        build_routed_cad_package(bad, (_network(),))


def test_package_rejects_non_orthogonal_route_geometry():
    result = _result()
    routed = result.networks[0]
    diagonal = RoutedSegment(
        "MAIN", ((0.0, 5.0), (4.0, 6.0)), (17.0 ** 0.5), 0, 18.0 * 0.0254,
    )
    bad = ProjectRoutingResult((
        RoutedNetwork("SUP-1", "SUPPLY", (diagonal, *routed.routes[1:]), ()),
    ))
    with pytest.raises(ValueError, match="non-orthogonal"):
        build_routed_cad_package(bad, (_network(),))




def test_package_rejects_route_endpoint_that_disagrees_with_explicit_p4_node_placement():
    network = _network()
    nodes = tuple(
        type(node)(
            node.node_id,
            node.node_type,
            node.name,
            SpatialPlacement(
                DataAvailability.AVAILABLE, x_m=0.0, y_m=5.0
            ) if node.node_id == "SRC" else node.placement,
            node.cad_ref,
        )
        for node in network.nodes
    )
    anchored_network = type(network)(
        network_id=network.network_id,
        network_type=network.network_type,
        source_node_id=network.source_node_id,
        system_id=network.system_id,
        nodes=nodes,
        segments=network.segments,
    )
    result = _result()
    routed = result.networks[0]
    shifted_source = RoutedSegment(
        "MAIN", ((0.1, 5.0), (4.0, 5.0)), 3.9, 0, 18.0 * 0.0254,
    )
    bad = ProjectRoutingResult((
        RoutedNetwork("SUP-1", "SUPPLY", (shifted_source, *routed.routes[1:]), ()),
    ))
    with pytest.raises(ValueError, match="explicit spatial placement"):
        build_routed_cad_package(bad, (anchored_network,))


def test_package_exports_through_real_dxf_writer_with_traceable_geometry(tmp_path):
    package = build_routed_cad_package(_result(), (_network(),))
    destination = tmp_path / "routed_ducts.dxf"
    written = write_project_cad_dxf(
        package.geometry,
        ProjectCadExportRequest(destination, project_key="PROJECT-1"),
    )
    document = ezdxf.readfile(written.path)
    modelspace = document.modelspace()
    assert document.header["$INSUNITS"] == 6
    assert len(modelspace.query("LWPOLYLINE")) == 9
    assert len(modelspace.query(f'LWPOLYLINE[layer=="{SUPPLY_OUTLINE_LAYER}"]')) == 3
    assert len(written.entities) == 14
    assert len(modelspace.query("LWPOLYLINE")) == 9
    text_entities = modelspace.query("TEXT")
    assert len(text_entities) == 5
    warning = next(item for item in text_entities if item.dxf.text == "PRELIMINARY - NOT FOR CONSTRUCTION")
    assert warning.dxf.layer == "P6_PRELIMINARY_NOTE"
    clearance_note = next(item for item in text_entities if item.dxf.text == "ROUTE CLEARANCE: 50 mm")
    assert clearance_note.dxf.layer == "P6_CLEARANCE_NOTE"
    size_labels = [item.dxf.text for item in text_entities if item.dxf.layer == "P6_DUCT_SIZE_LABEL"]
    assert set(size_labels) == {"18 x 10 in", "12 x 8 in", "14 x 8 in"}
    assert all(trace.sources for trace in written.entities)
    warning_trace = next(
        trace for trace in written.entities
        if trace.geometry_key == ("preliminary_note", "P6", "NOT_FOR_CONSTRUCTION")
    )
    assert warning_trace.sources


def test_obstacle_conversion_requires_explicit_layer_and_verified_scale():
    polygon = {
        "handle": "WALL-1",
        "kind": "LWPOLYLINE",
        "layer": "A-WALL",
        "geometry": ((0, 0), (1000, 0), (1000, 200), (0, 200), (0, 0)),
        "bulges": (0, 0, 0, 0, 0),
        "closed": True,
    }
    snapshot = ProjectCadExportSnapshot(
        metadata={
            "cad_source_entities": {
                "DRAW-1": {
                    "source_to_m_scale": 0.0254,
                    "target_to_m_scale": 0.001,
                    "entities": (polygon,),
                },
            },
        },
    )
    obstacles = route_obstacles_from_snapshot(snapshot, obstacle_layers=("A-WALL",))
    assert len(obstacles) == 1
    assert obstacles[0].exterior[1] == (1.0, 0.0)


def test_obstacle_conversion_rejects_curved_or_unclosed_geometry():
    polygon = {
        "handle": "WALL-1",
        "kind": "LWPOLYLINE",
        "layer": "A-WALL",
        "geometry": ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0)),
        "bulges": (0.5, 0, 0, 0, 0),
        "closed": True,
    }
    snapshot = ProjectCadExportSnapshot(
        metadata={"cad_source_entities": {"D": {"target_to_m_scale": 1.0, "entities": (polygon,)}}},
    )
    with pytest.raises(ValueError, match="bulges"):
        route_obstacles_from_snapshot(snapshot, obstacle_layers=("A-WALL",))



def test_two_port_dimension_change_generates_transition_schedule():
    network = DuctNetworkExportSnapshot(
        network_id="SUP-TRANS",
        network_type="SUPPLY",
        source_node_id="A",
        nodes=(
            DuctNodeSnapshot("A", "SOURCE"),
            DuctNodeSnapshot("B", "JUNCTION"),
            DuctNodeSnapshot("C", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot("Z-IN", "A", "B", 5.0, 600.0, 18.0, 10.0),
            DuctSegmentSnapshot("A-OUT", "B", "C", 5.0, 600.0, 12.0, 8.0),
        ),
    )
    result = ProjectRoutingResult((
        RoutedNetwork("SUP-TRANS", "SUPPLY", (
            RoutedSegment("Z-IN", ((0.0, 0.0), (2.0, 0.0)), 2.0, 0, 0.4572),
            RoutedSegment("A-OUT", ((2.0, 0.0), (4.0, 0.0)), 2.0, 0, 0.3048),
        ), ()),
    ))
    package = build_routed_cad_package(result, (network,))
    transitions = [
        item for item in package.fitting_schedule
        if item.fitting_type == "RECTANGULAR_TRANSITION"
    ]
    assert len(transitions) == 1
    assert transitions[0].status.startswith("PRELIMINARY")
    assert transitions[0].inlet_width_in == 18.0
    assert transitions[0].outlet_width_in == 12.0




def test_two_port_right_angle_junction_adds_a_preliminary_elbow_schedule_entry():
    network = DuctNetworkExportSnapshot(
        network_id="SUP-ELBOW-NODE",
        network_type="SUPPLY",
        source_node_id="A",
        nodes=(
            DuctNodeSnapshot("A", "SOURCE"),
            DuctNodeSnapshot("B", "JUNCTION"),
            DuctNodeSnapshot("C", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot("IN", "A", "B", 5.0, 600.0, 12.0, 8.0),
            DuctSegmentSnapshot("OUT", "B", "C", 5.0, 600.0, 12.0, 8.0),
        ),
    )
    routing = ProjectRoutingResult((
        RoutedNetwork("SUP-ELBOW-NODE", "SUPPLY", (
            RoutedSegment("IN", ((0.0, 0.0), (2.0, 0.0)), 2.0, 0, 0.3048),
            RoutedSegment("OUT", ((2.0, 0.0), (2.0, 2.0)), 2.0, 0, 0.3048),
        ), ()),
    ))

    package = build_routed_cad_package(routing, (network,))
    elbows = [
        item for item in package.fitting_schedule
        if item.fitting_type == "ELBOW_90_RECTANGULAR"
    ]

    assert len(elbows) == 1
    assert elbows[0].node_id == "B"
    assert elbows[0].connected_segment_ids == ("IN", "OUT")
    assert elbows[0].inlet_segment_id == "IN"
    assert elbows[0].outlet_segment_id == "OUT"
    assert elbows[0].status == "PRELIMINARY_REQUIRES_RADIUS_AND_LOSS_SELECTION"
    assert elbows[0].inlet_width_in == pytest.approx(12.0)
    assert elbows[0].inlet_height_in == pytest.approx(8.0)



@pytest.mark.parametrize(
    ("out_points", "expected_type", "expected_status"),
    [
        (
            ((2.0, 0.0), (4.0, 0.0)),
            "ROUND_TO_RECTANGULAR_TRANSITION",
            "PRELIMINARY_REQUIRES_MIXED_SHAPE_TRANSITION_GEOMETRY_AND_LOSS_REVIEW",
        ),
        (
            ((2.0, 0.0), (2.0, 2.0)),
            "ELBOW_WITH_TRANSITION",
            "COMBINED_ELBOW_TRANSITION_REQUIRES_MANUAL_GEOMETRY_AND_LOSS_REVIEW",
        ),
    ],
)
def test_equal_numeric_dimensions_do_not_hide_round_rectangular_shape_change(
    out_points, expected_type, expected_status
):
    network = DuctNetworkExportSnapshot(
        network_id="SUP-MIXED-SHAPE",
        network_type="SUPPLY",
        source_node_id="A",
        nodes=(
            DuctNodeSnapshot("A", "SOURCE"),
            DuctNodeSnapshot("B", "JUNCTION"),
            DuctNodeSnapshot("C", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot(
                "IN", "A", "B", 5.0, 600.0, None, None,
                duct_shape="ROUND", diameter_in=12.0,
            ),
            DuctSegmentSnapshot(
                "OUT", "B", "C", 5.0, 600.0, 12.0, 12.0,
                duct_shape="RECTANGULAR",
            ),
        ),
    )
    routing = ProjectRoutingResult((
        RoutedNetwork("SUP-MIXED-SHAPE", "SUPPLY", (
            RoutedSegment("IN", ((0.0, 0.0), (2.0, 0.0)), 2.0, 0, 0.3048),
            RoutedSegment("OUT", out_points, 2.0, 0, 0.3048),
        ), ()),
    ))

    package = build_routed_cad_package(routing, (network,))
    junction_items = [
        item for item in package.fitting_schedule if item.node_id == "B"
    ]

    assert len(junction_items) == 1
    assert junction_items[0].fitting_type == expected_type
    assert junction_items[0].status == expected_status
    assert junction_items[0].inlet_shape == "ROUND"
    assert junction_items[0].outlet_shape == "RECTANGULAR"



def test_routed_cad_package_exports_registered_obstacle_exteriors_and_holes():
    from duct_design.routing.spatial_router import RouteObstacle

    package = build_routed_cad_package(
        _result(),
        (_network(),),
        obstacles=(
            RouteObstacle(
                "WALL-OPENING",
                ((30.0, 30.0), (35.0, 30.0), (35.0, 35.0), (30.0, 35.0)),
                holes=(((31.0, 31.0), (32.0, 31.0), (32.0, 32.0), (31.0, 32.0)),),
            ),
        ),
        clearance_m=0.075,
    )

    exterior = [
        item for item in package.geometry.entities
        if item.layer == "P6_CLEARANCE_OBSTACLE"
    ]
    holes = [
        item for item in package.geometry.entities
        if item.layer == "P6_CLEARANCE_OBSTACLE_HOLE"
    ]
    envelopes = [
        item for item in package.geometry.entities
        if item.layer == "P6_CLEARANCE_ENVELOPE"
    ]
    clearance_notes = [
        item for item in package.geometry.entities
        if item.geometry_kind == "TEXT" and item.text.startswith("ROUTE CLEARANCE:")
    ]

    assert len(exterior) == 1
    assert exterior[0].sources[0].entity_id == "WALL-OPENING"
    assert len(holes) == 1
    assert holes[0].sources[0].entity_id == "WALL-OPENING"
    assert len(envelopes) == 3
    assert len(clearance_notes) == 1
    assert clearance_notes[0].text == "ROUTE CLEARANCE: 75 mm"


def test_obstacle_conversion_refuses_empty_approved_layer_set():
    snapshot = ProjectCadExportSnapshot(
        metadata={
            "cad_source_entities": {
                "DRAW-1": {
                    "target_to_m_scale": 1.0,
                    "entities": (),
                },
            },
        },
    )
    with pytest.raises(ValueError, match="No obstacle geometry"):
        route_obstacles_from_snapshot(snapshot, obstacle_layers=("A-WALL",))



def test_fitting_schedule_csv_is_traceable_and_refuses_overwrite(tmp_path):
    package = build_routed_cad_package(_result(), (_network(),))
    destination = tmp_path / "fittings.csv"
    written = write_fitting_schedule_csv(package, destination)
    content = written.read_text(encoding="utf-8-sig")
    assert "project_status,fitting_id,network_id,fitting_type" in content
    assert "project_status" in content.splitlines()[0]
    assert "PRELIMINARY - NOT FOR CONSTRUCTION" in content
    assert "inlet_segment_id" in content.splitlines()[0]
    assert "outlet_segment_id" in content.splitlines()[0]
    assert "ELBOW_90_RECTANGULAR" in content
    assert "RECTANGULAR_TEE" in content
    with pytest.raises(FileExistsError):
        write_fitting_schedule_csv(package, destination)



def test_obstacle_conversion_rejects_multiple_unregistered_drawing_frames():
    snapshot = ProjectCadExportSnapshot(
        metadata={
            "cad_source_entities": {
                "ARCH": {"target_to_m_scale": 1.0, "entities": ()},
                "STRUCT": {"target_to_m_scale": 1.0, "entities": ()},
            },
        },
    )
    with pytest.raises(
        ValueError,
        match="Multiple CAD drawings require explicit registration transforms",
    ):
        route_obstacles_from_snapshot(snapshot, obstacle_layers=("A-WALL",))


def test_fitting_schedule_csv_exposes_resolved_and_unresolved_engineering_status(tmp_path):
    preliminary = build_routed_cad_package(_result(), (_network(),))
    resolutions = tuple(
        SimpleNamespace(
            fitting_id=item.fitting_id,
            status=(
                "RESOLVED_PROVISIONAL"
                if item.fitting_type == "ELBOW_90_RECTANGULAR"
                else "INSUFFICIENT_DATA"
            ),
            message=(
                "ASHRAE coefficient evaluated; provisional."
                if item.fitting_type == "ELBOW_90_RECTANGULAR"
                else "Tee needs separate main-path and branch-path losses."
            ),
            ashrae_key="CR3-1" if item.fitting_type == "ELBOW_90_RECTANGULAR" else None,
            coefficient_k=0.5 if item.fitting_type == "ELBOW_90_RECTANGULAR" else None,
            pressure_loss_pa=12.0 if item.fitting_type == "ELBOW_90_RECTANGULAR" else None,
            pressure_loss_inwg=0.048 if item.fitting_type == "ELBOW_90_RECTANGULAR" else None,
            applicability_status="PROVISIONAL" if item.fitting_type == "ELBOW_90_RECTANGULAR" else None,
            fitting_input=(
                SimpleNamespace(
                    coefficient=SimpleNamespace(
                        source_version="4.0.0",
                        source_database_sha256="b27461a5757f9a8ef72dbf6c69ccb6399fa7e7bddb6fdd810d77080c9ad3879d",
                        evaluation_inputs=(("Q", 1500.0), ("RR", 1.5)),
                        evaluation_input_units=(("Q", "cfm"), ("RR", "(r/W)")),
                        evaluation_outputs=(("Co", 0.5),),
                        evaluation_output_units=(("Co", "(Co)"),),
                    ),
                    geometry=SimpleNamespace(radius_in=18.0, turning_vane_count=0),
                    air_density_kg_m3=1.2,
                    air_density_unit="kg/m3",
                    reference_velocity=SimpleNamespace(value="INLET"),
                    reference_velocity_fpm=1000.0,
                )
                if item.fitting_type == "ELBOW_90_RECTANGULAR" else None
            ),
        )
        for item in preliminary.fitting_schedule
    )
    package = RoutedCadPackage(
        geometry=preliminary.geometry,
        fitting_schedule=preliminary.fitting_schedule,
        fitting_resolutions=resolutions,
    )
    destination = write_fitting_schedule_csv(package, tmp_path / "resolved.csv")
    with destination.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))

    elbow = next(row for row in rows if row["fitting_type"] == "ELBOW_90_RECTANGULAR")
    tee = next(row for row in rows if row["fitting_type"] == "RECTANGULAR_TEE")
    assert elbow["resolution_status"] == "RESOLVED_PROVISIONAL"
    assert elbow["ashrae_key"] == "CR3-1"
    assert float(elbow["coefficient_k"]) == pytest.approx(0.5)
    assert elbow["source_version"] == "4.0.0"
    assert elbow["source_database_sha256"] == "b27461a5757f9a8ef72dbf6c69ccb6399fa7e7bddb6fdd810d77080c9ad3879d"
    assert "RR" in elbow["evaluation_inputs"]
    assert "radius_in=18.0" in elbow["fitting_geometry"]
    assert elbow["air_density_kg_m3"] == "1.2"
    assert elbow["reference_velocity"] == "INLET"
    assert tee["resolution_status"] == "INSUFFICIENT_DATA"
    assert "main-path and branch-path" in tee["resolution_message"]
    assert tee["coefficient_k"] == ""



def test_routed_schedule_typed_fitting_is_added_to_p4_segment_loss_exactly_once():
    from dataclasses import replace as dataclass_replace

    from duct_design import (
        CoefficientSource, CoefficientValidity, DuctDesignOptions, DuctNetwork,
        DuctNetworkSegment, DuctNode, DuctTerminal, EngineeringOrchestrator,
        FanBoundaryInput, FittingCoefficient, FittingGeometry, FittingInput,
        FittingType, NetworkType, NodeType, ReferenceVelocity,
    )
    from duct_design.fitting.ashrae_database.auto_resolver import AutomaticFittingResolution
    from duct_design.fan.boundary import (
        EQUIPMENT_BOUNDARY_COMPONENT_TYPES,
        FanBoundaryInventory,
        FanBoundaryInventoryItem,
        FanEquipmentArrangement,
        InventoryDisposition,
    )

    network_snapshot = DuctNetworkExportSnapshot(
        network_id="SUP-TYPED-FITTING",
        network_type="SUPPLY",
        source_node_id="A",
        nodes=(
            DuctNodeSnapshot("A", "SOURCE"),
            DuctNodeSnapshot("B", "JUNCTION"),
            DuctNodeSnapshot("C", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot("IN", "A", "B", 2.0 / 0.3048, 1000.0, 12.0, 8.0),
            DuctSegmentSnapshot("OUT", "B", "C", 2.0 / 0.3048, 1000.0, 12.0, 8.0),
        ),
    )
    routing = ProjectRoutingResult((
        RoutedNetwork("SUP-TYPED-FITTING", "SUPPLY", (
            RoutedSegment("IN", ((0.0, 0.0), (2.0, 0.0)), 2.0, 0, 12.0 * 0.0254),
            RoutedSegment("OUT", ((2.0, 0.0), (2.0, 2.0)), 2.0, 0, 12.0 * 0.0254),
        ), ()),
    ))
    preliminary = build_routed_cad_package(routing, (network_snapshot,))
    entry = next(
        item for item in preliminary.fitting_schedule
        if item.fitting_type == "ELBOW_90_RECTANGULAR"
    )
    assert entry.segment_id is None
    assert entry.inlet_segment_id == "IN"
    assert entry.outlet_segment_id == "OUT"

    coefficient = FittingCoefficient(
        coefficient_id="ASHRAE-CR3-1",
        fitting_type=FittingType.ELBOW_90_RECTANGULAR,
        k=0.5,
        reference_velocity=ReferenceVelocity.INLET,
        source=CoefficientSource.VERIFIED_REFERENCE,
        source_reference="ASHRAE Duct Fitting Database CR3-1",
        validity=CoefficientValidity.PROVISIONAL,
        source_version="4.0.0",
        source_database_sha256="b27461a5757f9a8ef72dbf6c69ccb6399fa7e7bddb6fdd810d77080c9ad3879d",
    )
    fitting_input = FittingInput(
        fitting_id=entry.fitting_id,
        segment_id="IN",
        fitting_type=FittingType.ELBOW_90_RECTANGULAR,
        airflow_cfm=1000.0,
        air_density_kg_m3=1.2,
        coefficient=coefficient,
        geometry=FittingGeometry(
            inlet_width_in=12.0, inlet_height_in=8.0,
            outlet_width_in=12.0, outlet_height_in=8.0,
            angle_deg=90.0, radius_in=18.0,
        ),
    )
    resolution = AutomaticFittingResolution(
        fitting_id=entry.fitting_id,
        status="RESOLVED_PROVISIONAL",
        message="Typed coefficient and inlet reference velocity supplied.",
        ashrae_key="CR3-1",
        coefficient_k=0.5,
        fitting_input=fitting_input,
    )
    package = RoutedCadPackage(
        geometry=preliminary.geometry,
        fitting_schedule=preliminary.fitting_schedule,
        fitting_resolutions=(resolution,),
    )
    resolved_fittings = package.fitting_inputs_for_network("SUP-TYPED-FITTING")
    assert len(resolved_fittings) == 1
    assert resolved_fittings[0].coefficient.reference_velocity is ReferenceVelocity.INLET
    assert resolved_fittings[0].segment_id == "IN"

    wrong_segment = dataclass_replace(fitting_input, segment_id="OUT")
    wrong_resolution = dataclass_replace(resolution, fitting_input=wrong_segment)
    wrong_package = RoutedCadPackage(
        geometry=preliminary.geometry,
        fitting_schedule=preliminary.fitting_schedule,
        fitting_resolutions=(wrong_resolution,),
    )
    with pytest.raises(ValueError, match="requires segment 'IN'"):
        wrong_package.fitting_inputs_for_network("SUP-TYPED-FITTING")

    wrong_geometry = dataclass_replace(
        fitting_input,
        geometry=dataclass_replace(fitting_input.geometry, inlet_width_in=10.0),
    )
    geometry_resolution = dataclass_replace(resolution, fitting_input=wrong_geometry)
    geometry_package = RoutedCadPackage(
        geometry=preliminary.geometry,
        fitting_schedule=preliminary.fitting_schedule,
        fitting_resolutions=(geometry_resolution,),
    )
    with pytest.raises(ValueError, match="inlet width does not match"):
        geometry_package.fitting_inputs_for_network("SUP-TYPED-FITTING")

    network = DuctNetwork(
        "SUP-TYPED-FITTING",
        NetworkType.SUPPLY,
        (
            DuctNode("A", NodeType.SOURCE),
            DuctNode("B", NodeType.JUNCTION),
            DuctNode("C", NodeType.TERMINAL),
        ),
        (
            DuctNetworkSegment("IN", "A", "B", 2.0 / 0.3048, width_in=12.0, height_in=8.0),
            DuctNetworkSegment("OUT", "B", "C", 2.0 / 0.3048, width_in=12.0, height_in=8.0),
        ),
        (DuctTerminal(
            "T1", "C", 1000.0, pressure_loss_inwg=0.0,
            pressure_loss_data_source="CALCULATED",
            pressure_loss_source_reference="Explicit zero-loss routed CAD fixture",
            pressure_loss_source_revision="test-v1",
        ),),
        "A",
    )
    fan_inventory = FanBoundaryInventory(
        fan_id="FAN-1",
        arrangement=FanEquipmentArrangement.DRAW_THROUGH,
        inlet_reference="fan inlet plane",
        outlet_reference="fan outlet plane",
        reviewed_component_types=tuple(EQUIPMENT_BOUNDARY_COMPONENT_TYPES),
        components=tuple(
            FanBoundaryInventoryItem(
                f"NOT-INSTALLED-{kind.value}",
                kind,
                InventoryDisposition.NOT_INSTALLED,
            )
            for kind in EQUIPMENT_BOUNDARY_COMPONENT_TYPES
        ),
    )
    result = EngineeringOrchestrator().calculate(
        network,
        DuctDesignOptions(
            max_velocity_fpm=100000, max_friction_inwg_100ft=10,
            min_width_in=8, max_width_in=48, min_height_in=8, max_height_in=24,
        ),
        fittings=resolved_fittings,
        fan_boundary=FanBoundaryInput(
            fan_id="FAN-1", air_density_kg_m3=1.2,
            inlet_reference="fan inlet plane", outlet_reference="fan outlet plane",
            inlet_velocity_fpm=1500.0, outlet_velocity_fpm=1500.0,
            boundaries_defined=True, known_components_complete=True,
            inventory=fan_inventory,
        ),
    )

    assert len(result.fitting_results) == 1
    fitting_loss = result.fitting_results[0].pressure_loss_inwg
    assert fitting_loss > 0
    segment_rows = {item.segment_id: item.sizing_result for item in result.network_result.segments}
    assert segment_rows["IN"].fitting_loss_inwg == pytest.approx(fitting_loss)
    assert segment_rows["OUT"].fitting_loss_inwg == pytest.approx(0.0)
    assert result.critical_path.critical_path_pressure_loss_inwg == pytest.approx(
        segment_rows["IN"].total_modeled_loss_inwg
        + segment_rows["OUT"].total_modeled_loss_inwg
    )
    assert result.fan_result.component_pressure_loss_inwg == pytest.approx(
        result.critical_path.critical_path_pressure_loss_inwg
    )



def test_package_validates_reselected_dimensions_without_inventing_tee_ports():
    base = _result().networks[0]
    resized_routes = (
        RoutedSegment("MAIN", ((0.0, 5.0), (4.0, 5.0)), 4.0, 0, 16.0 * 0.0254),
        *base.routes[1:],
    )
    resized = ProjectRoutingResult((
        RoutedNetwork("SUP-1", "SUPPLY", resized_routes, ()),
    ))
    package = build_routed_cad_package(
        resized,
        (_network(),),
        segment_dimension_overrides_in={
            ("SUP-1", "MAIN"): (16.0, 12.0),
        },
    )
    tee = next(item for item in package.fitting_schedule if item.fitting_type == "RECTANGULAR_TEE")
    assert tee.inlet_width_in is None
    assert tee.inlet_height_in is None
    assert tee.outlet_width_in is None
    assert tee.outlet_height_in is None
    assert tee.status == "PRELIMINARY_REQUIRES_EXPLICIT_RUN_BRANCH_IDENTIFICATION_AND_LOSS_SELECTION"

def test_round_duct_cad_envelope_and_fitting_schedule_preserve_round_shape(tmp_path):
    network = DuctNetworkExportSnapshot(
        network_id="ROUND-SUP",
        network_type="SUPPLY",
        source_node_id="SRC",
        nodes=(
            DuctNodeSnapshot("SRC", "SOURCE"),
            DuctNodeSnapshot("T1", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot(
                segment_id="R1",
                start_node_id="SRC",
                end_node_id="T1",
                length_ft=20.0,
                airflow_cfm=700.0,
                duct_shape="ROUND",
                diameter_in=12.0,
            ),
        ),
    )
    routing = ProjectRoutingResult((
        RoutedNetwork(
            "ROUND-SUP", "SUPPLY",
            (RoutedSegment("R1", ((0.0, 0.0), (3.0, 0.0), (3.0, 4.0)), 7.0, 1, 12.0 * 0.0254),),
            (),
        ),
    ))

    package = build_routed_cad_package(routing, (network,))
    elbow = next(item for item in package.fitting_schedule if item.fitting_type.startswith("ELBOW"))

    assert elbow.fitting_type == "ELBOW_90_ROUND"
    assert elbow.inlet_shape == "ROUND"
    assert elbow.outlet_shape == "ROUND"
    assert elbow.inlet_width_in == pytest.approx(12.0)
    assert elbow.inlet_height_in == pytest.approx(12.0)
    assert elbow.inlet_segment_id == "R1"
    size_labels = [
        item for item in package.geometry.entities
        if item.layer == "P6_DUCT_SIZE_LABEL"
    ]
    assert len(size_labels) == 1
    assert size_labels[0].text == "D=12 in"

    csv_path = write_fitting_schedule_csv(package, tmp_path / "round_schedule.csv")
    text = csv_path.read_text(encoding="utf-8-sig")
    assert "inlet_shape" in text.splitlines()[0]
    assert "ROUND" in text
