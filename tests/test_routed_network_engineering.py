import pytest

from dataclasses import replace

from duct_design.engine import DuctDesignOptions
from duct_design.routing.engineering import assess_routed_network_engineering
from duct_design.routing.project_adapter import RoutedNetwork
from duct_design.routing.spatial_router import RoutedSegment
from integration.project_cad_export import (
    ConfirmedSelectionSummary,
    DataAvailability,
    DuctNetworkExportSnapshot,
    DuctNodeSnapshot,
    DuctSegmentSnapshot,
    EquipmentPlacementSnapshot,
    ProjectCadExportSnapshot,
    RelationshipExportSnapshot,
    TerminalPlacementSnapshot,
    SpatialPlacement,
)


def test_route_dependent_sizing_uses_generated_centerline_lengths():
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="SRC",
        system_id="SYS-1",
        mapped_room_ids=("ROOM-1",),
        source_airflow_cfm=500.0,
        dependency_status="CURRENT",
        nodes=(
            DuctNodeSnapshot("SRC", "SOURCE"),
            DuctNodeSnapshot("TERM", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot("SEG-1", "SRC", "TERM", 10.0, 500.0, 18.0, 10.0, 0.0),
        ),
    )
    terminal = TerminalPlacementSnapshot(
        air_terminal_id="DIFF-1",
        identity_availability=DataAvailability.AVAILABLE,
        air_terminal_kind="diffuser",
        project_room_id="ROOM-1",
        system_id="SYS-1",
        terminal_id="T-1",
        network_id="SUP-1",
        node_id="TERM",
        airflow_cfm=500.0,
        pressure_loss_inwg=0.05,
        pressure_loss_provenance={
            "source": "manufacturer_submittal", "reference": "DIFF-1",
        },
        placement=SpatialPlacement(DataAvailability.AVAILABLE, x_m=10.0, y_m=0.0),
        dependency_status="CURRENT",
    )
    equipment = EquipmentPlacementSnapshot(
        equipment_role="indoor_unit",
        persistent_id="IDU-1",
        identity_availability=DataAvailability.AVAILABLE,
        system_id="SYS-1",
        confirmed_selection=ConfirmedSelectionSummary(
            selection_id="SEL-1", equipment_id="IDU-1", system_id="SYS-1",
            room_id="ROOM-1", available_esp_inwg=1.0,
            available_esp_provenance={
                    "status": "VERIFIED_CATALOG_OPERATING_POINT",
                    "value_inwg": 1.0,
                    "source": "selected catalog airflow operating point",
                    "catalog_id": "CAT-1",
                    "catalog_version": "v1",
                    "catalog_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                },
            selection_confirmed=True, confirmation_status="confirmed",
            dependency_status="CURRENT",
        ),
    )
    snapshot = ProjectCadExportSnapshot(
        dependency_status="CURRENT",
        equipment=(equipment,),
        terminals=(terminal,),
        relationships=(
            RelationshipExportSnapshot(
                relationship_id="ROOM-IDU",
                relationship_type="room_indoor_unit",
                status="resolved",
                source="manual",
                room_id="ROOM-1",
                indoor_unit_id="IDU-1",
                system_id="SYS-1",
            ),
            RelationshipExportSnapshot(
                relationship_id="ROOM-TERM",
                relationship_type="room_terminal",
                status="resolved",
                source="manual",
                room_id="ROOM-1",
                system_id="SYS-1",
                terminal_id="T-1",
                air_terminal_id="DIFF-1",
                air_terminal_kind="diffuser",
            ),
            RelationshipExportSnapshot(
                relationship_id="TERM-NET",
                relationship_type="terminal_network",
                status="resolved",
                source="manual",
                system_id="SYS-1",
                terminal_id="T-1",
                network_id="SUP-1",
                node_id="TERM",
            ),
        ),
        networks=(network,),
    )
    routed = RoutedNetwork(
        "SUP-1",
        "SUPPLY",
        (RoutedSegment("SEG-1", ((0.0, 0.0), (10.0, 0.0)), 10.0, 0, 0.4572),),
        (),
        expected_source_segment_ids=("SEG-1",),
    )
    assessment = assess_routed_network_engineering(
        snapshot=snapshot,
        network=network,
        routed=routed,
        options=DuctDesignOptions(),
        fitting_loss_selections={
            "SEG-1": (2.0, "manufacturer_submittal", "AHU-1 straight duct fitting schedule"),
        },
    )
    assert assessment.network_result is not None
    assert assessment.route_lengths_ft == (("SEG-1", 10.0 / 0.3048),)
    segment_result = assessment.network_result.segments[0]
    assert segment_result.sizing_result.length_ft == 10.0 / 0.3048
    assert assessment.critical_path is not None
    # Free-text aggregate K evidence does not identify each fitting's typed
    # ReferenceVelocity and therefore cannot pass the P6 pressure gate.
    assert not assessment.pressure_budget_complete
    assert not assessment.fitting_losses_fully_selected
    assert not assessment.fan_static_adequate
    assert assessment.fan_available_esp_inwg == 1.0
    assert assessment.fan_static_margin_inwg is None
    assert segment_result.sizing_result.fitting_loss_inwg == pytest.approx(0.0)
    assert any("typed per-fitting ReferenceVelocity" in item for item in assessment.diagnostics)
    assert assessment.duct_dimensions_reselected
    assert assessment.selected_dimensions_in
    assert not assessment.route_clearance_revalidated
    assert not assessment.is_final_design
    assert len(assessment.diagnostics) == 2

    unverified_selection = replace(
        equipment.confirmed_selection,
        available_esp_provenance={
            "status": "VERIFIED_CATALOG_OPERATING_POINT",
            "value_inwg": 1.0,
        },
    )
    unverified_equipment = replace(equipment, confirmed_selection=unverified_selection)
    unverified_fan_snapshot = replace(snapshot, equipment=(unverified_equipment,))
    unverified_fan = assess_routed_network_engineering(
        snapshot=unverified_fan_snapshot,
        network=network,
        routed=routed,
        options=DuctDesignOptions(),
        fitting_loss_selections={
            "SEG-1": (0.0, "manufacturer_submittal", "AHU-1 straight duct fitting schedule"),
        },
    )
    assert unverified_fan.network_result is not None
    assert unverified_fan.fan_available_esp_inwg is None
    assert not unverified_fan.pressure_budget_complete
    assert not unverified_fan.fan_static_adequate

    invalid_fitting_evidence = assess_routed_network_engineering(
        snapshot=snapshot,
        network=network,
        routed=routed,
        options=DuctDesignOptions(),
        fitting_loss_selections={
            "SEG-1": (-0.1, "manufacturer_submittal", "invalid negative coefficient"),
        },
    )
    assert invalid_fitting_evidence.network_result is not None
    assert invalid_fitting_evidence.duct_dimensions_reselected
    assert not invalid_fitting_evidence.pressure_budget_complete
    assert invalid_fitting_evidence.fan_static_margin_inwg is None
    assert not invalid_fitting_evidence.fan_static_adequate
    assert any("non-negative finite K" in item for item in invalid_fitting_evidence.diagnostics)

    unproven_terminal = replace(
        terminal,
        pressure_loss_inwg=None,
        pressure_loss_provenance={},
        metadata={
            "pressure_loss_inwg": 0.05,
            "pressure_loss_provenance": {"source": "manufacturer_submittal"},
        },
    )
    unproven_snapshot = replace(snapshot, terminals=(unproven_terminal,))
    unproven_assessment = assess_routed_network_engineering(
        snapshot=unproven_snapshot,
        network=network,
        routed=routed,
        options=DuctDesignOptions(),
        fitting_loss_selections={
            "SEG-1": (0.0, "manufacturer_submittal", "AHU-1 straight duct fitting schedule"),
        },
    )
    assert unproven_assessment.network_result is not None
    assert not unproven_assessment.pressure_budget_complete
    assert unproven_assessment.fan_static_margin_inwg is None
    assert not unproven_assessment.fan_static_adequate
    assert any(
        "provenance" in item.casefold()
        for item in unproven_assessment.diagnostics
    )


def test_route_dependent_sizing_rejects_missing_terminal_airflow():
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="SRC",
        system_id="SYS-1",
        dependency_status="CURRENT",
        nodes=(DuctNodeSnapshot("SRC", "SOURCE"), DuctNodeSnapshot("TERM", "TERMINAL")),
        segments=(DuctSegmentSnapshot("SEG-1", "SRC", "TERM", 10.0, 500.0, 18.0, 10.0),),
    )
    terminal = TerminalPlacementSnapshot(
        air_terminal_id="DIFF-1",
        identity_availability=DataAvailability.AVAILABLE,
        air_terminal_kind="diffuser",
        project_room_id="ROOM-1",
        system_id="SYS-1",
        terminal_id="T-1",
        network_id="SUP-1",
        node_id="TERM",
        placement=SpatialPlacement(DataAvailability.AVAILABLE, x_m=1.0, y_m=0.0),
        dependency_status="CURRENT",
    )
    snapshot = ProjectCadExportSnapshot(
        dependency_status="CURRENT",
        terminals=(terminal,),
        networks=(network,),
    )
    routed = RoutedNetwork(
        "SUP-1", "SUPPLY",
        (RoutedSegment("SEG-1", ((0.0, 0.0), (1.0, 0.0)), 1.0, 0, 0.4572),),
        (),
        expected_source_segment_ids=("SEG-1",),
    )
    assessment = assess_routed_network_engineering(
        snapshot=snapshot, network=network, routed=routed, options=DuctDesignOptions()
    )
    assert assessment.network_result is None
    assert any("no CFM airflow" in item for item in assessment.diagnostics)


def test_route_engineering_rejects_missing_independent_source_manifest():
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="SRC",
        system_id="SYS-1",
        dependency_status="CURRENT",
        nodes=(DuctNodeSnapshot("SRC", "SOURCE"), DuctNodeSnapshot("TERM", "TERMINAL")),
        segments=(DuctSegmentSnapshot("SEG-1", "SRC", "TERM", 10.0, 500.0, 18.0, 10.0),),
    )
    snapshot = ProjectCadExportSnapshot(dependency_status="CURRENT", networks=(network,))
    routed = RoutedNetwork(
        "SUP-1", "SUPPLY",
        (RoutedSegment("SEG-1", ((0.0, 0.0), (1.0, 0.0)), 1.0, 0, 0.4572),),
        (),
    )
    assessment = assess_routed_network_engineering(
        snapshot=snapshot, network=network, routed=routed, options=DuctDesignOptions()
    )
    assert assessment.network_result is None
    assert any("Independent P4 source-segment manifest" in item for item in assessment.diagnostics)



def test_route_dependent_assessment_reselects_round_diameter_from_routed_length():
    from duct_design.round import RoundDuctResult

    network = DuctNetworkExportSnapshot(
        network_id="SUP-ROUND",
        network_type="SUPPLY",
        source_node_id="SRC",
        system_id="SYS-1",
        mapped_room_ids=("ROOM-1",),
        source_airflow_cfm=500.0,
        dependency_status="CURRENT",
        nodes=(
            DuctNodeSnapshot("SRC", "SOURCE"),
            DuctNodeSnapshot("TERM", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot(
                segment_id="ROUND-1",
                start_node_id="SRC",
                end_node_id="TERM",
                length_ft=10.0,
                airflow_cfm=500.0,
                duct_shape="ROUND",
                diameter_in=14.0,
            ),
        ),
    )
    terminal = TerminalPlacementSnapshot(
        air_terminal_id="DIFF-ROUND",
        identity_availability=DataAvailability.AVAILABLE,
        air_terminal_kind="diffuser",
        project_room_id="ROOM-1",
        system_id="SYS-1",
        terminal_id="T-ROUND",
        network_id="SUP-ROUND",
        node_id="TERM",
        airflow_cfm=500.0,
        placement=SpatialPlacement(DataAvailability.AVAILABLE, x_m=10.0, y_m=0.0),
        dependency_status="CURRENT",
    )
    snapshot = ProjectCadExportSnapshot(
        dependency_status="CURRENT",
        terminals=(terminal,),
        relationships=(
            RelationshipExportSnapshot(
                relationship_id="ROOM-TERM-ROUND",
                relationship_type="room_terminal",
                status="resolved",
                source="manual",
                room_id="ROOM-1",
                system_id="SYS-1",
                terminal_id="T-ROUND",
                air_terminal_id="DIFF-ROUND",
                air_terminal_kind="diffuser",
            ),
            RelationshipExportSnapshot(
                relationship_id="TERM-NET-ROUND",
                relationship_type="terminal_network",
                status="resolved",
                source="manual",
                system_id="SYS-1",
                terminal_id="T-ROUND",
                network_id="SUP-ROUND",
                node_id="TERM",
            ),
        ),
        networks=(network,),
    )
    routed = RoutedNetwork(
        "SUP-ROUND",
        "SUPPLY",
        (
            RoutedSegment(
                "ROUND-1",
                ((0.0, 0.0), (10.0, 0.0)),
                10.0,
                0,
                14.0 * 0.0254,
            ),
        ),
        (),
        expected_source_segment_ids=("ROUND-1",),
    )

    assessment = assess_routed_network_engineering(
        snapshot=snapshot,
        network=network,
        routed=routed,
        options=DuctDesignOptions(),
        fitting_loss_selections={
            "ROUND-1": (0.0, "manufacturer_submittal", "verified straight run"),
        },
    )

    assert assessment.network_result is not None
    sizing = assessment.network_result.segments[0].sizing_result
    assert isinstance(sizing, RoundDuctResult)
    assert sizing.diameter_in > 0
    assert assessment.selected_dimensions_in == (
        ("ROUND-1", sizing.diameter_in, sizing.diameter_in),
    )
    assert assessment.duct_dimensions_reselected


def test_esp_provenance_requires_a_well_formed_sha256_digest():
    from duct_design.routing.engineering import _has_verified_esp_provenance

    provenance = {
        "status": "VERIFIED_CATALOG_OPERATING_POINT",
        "value_inwg": 1.0,
        "source": "manufacturer catalog",
        "catalog_id": "CAT-1",
        "catalog_version": "v2",
        "catalog_sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    }
    assert _has_verified_esp_provenance(1.0, provenance)
    for invalid_digest in ("abc123", "g" * 64, "b" * 63, "b" * 65, ""):
        invalid = {**provenance, "catalog_sha256": invalid_digest}
        assert not _has_verified_esp_provenance(1.0, invalid)
