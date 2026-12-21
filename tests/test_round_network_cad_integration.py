import pytest

from integration.project_cad_export import DuctSegmentSnapshot
from duct_design.routing.cad_package import _segment_dimensions
from duct_design.orchestrator import network_from_mapping


def test_round_segment_snapshot_preserves_diameter_for_cad_envelope():
    segment = DuctSegmentSnapshot(
        segment_id="R1",
        start_node_id="N1",
        end_node_id="N2",
        length_ft=25.0,
        duct_shape="ROUND",
        diameter_in=14.0,
    )

    assert segment.duct_shape == "ROUND"
    assert segment.diameter_in == pytest.approx(14.0)
    assert segment.width_in is None
    assert segment.height_in is None
    assert _segment_dimensions(segment) == (14.0, 14.0)


def test_rectangular_segment_snapshot_keeps_existing_dimension_contract():
    segment = DuctSegmentSnapshot(
        segment_id="D1",
        start_node_id="N1",
        end_node_id="N2",
        length_ft=25.0,
        width_in=18.0,
        height_in=10.0,
    )

    assert segment.duct_shape == "RECTANGULAR"
    assert _segment_dimensions(segment) == (18.0, 10.0)


def test_round_snapshot_rejects_rectangular_dimensions():
    with pytest.raises(ValueError, match="cannot define rectangular"):
        DuctSegmentSnapshot(
            segment_id="R1",
            start_node_id="N1",
            end_node_id="N2",
            length_ft=25.0,
            width_in=14.0,
            height_in=14.0,
            duct_shape="ROUND",
            diameter_in=14.0,
        )


def test_rectangular_snapshot_rejects_round_diameter():
    with pytest.raises(ValueError, match="cannot define a round diameter"):
        DuctSegmentSnapshot(
            segment_id="D1",
            start_node_id="N1",
            end_node_id="N2",
            length_ft=25.0,
            width_in=14.0,
            height_in=10.0,
            diameter_in=14.0,
        )



def test_connected_network_json_maps_round_shape_and_diameter():
    network = network_from_mapping({
        "network_id": "JSON-ROUND",
        "network_type": "SUPPLY",
        "source_node_id": "SRC",
        "nodes": [
            {"node_id": "SRC", "node_type": "SOURCE"},
            {"node_id": "T1", "node_type": "TERMINAL"},
        ],
        "segments": [{
            "segment_id": "R1",
            "start_node_id": "SRC",
            "end_node_id": "T1",
            "length_ft": 20.0,
            "duct_shape": "ROUND",
            "diameter_in": 12.0,
        }],
        "terminals": [{
            "terminal_id": "TERM-1",
            "node_id": "T1",
            "required_airflow_cfm": 600.0,
        }],
    })

    assert network.segments[0].duct_shape == "ROUND"
    assert network.segments[0].diameter_in == pytest.approx(12.0)
