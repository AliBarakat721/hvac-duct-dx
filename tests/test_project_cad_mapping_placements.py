from types import SimpleNamespace

import pytest

from integration.project_cad_mapping_placements import build_explicit_cad_mapping_placements


def _relationship(**values):
    defaults = {
        "relationship_type": "room_indoor_unit",
        "status": "resolved",
        "system_id": "SYS-1",
        "room_id": "ROOM-1",
        "indoor_unit_id": "IDU-1",
        "terminal_id": None,
        "air_terminal_id": None,
    }
    defaults.update(values)
    return SimpleNamespace(**defaults)


def test_explicit_cad_mapping_coordinates_convert_to_metres_and_resolve_ids():
    placements = build_explicit_cad_mapping_placements(
        mapping={
            "source_or_sink_coordinate": [1000, 500],
            "terminal_mappings": [{
                "terminal_id": "T-1",
                "room_id": "ROOM-1",
                "node_coordinate": [2000, 500],
            }],
        },
        target_to_m_scale=0.001,
        system_id="SYS-1",
        mapped_room_ids=("ROOM-1",),
        relationships=(
            _relationship(),
            _relationship(
                relationship_type="room_terminal",
                terminal_id="T-1",
                air_terminal_id="DIFF-1",
            ),
        ),
    )
    assert len(placements) == 2
    source, terminal = placements
    assert (source.entity_type, source.entity_id, source.x_m, source.y_m) == (
        "indoor_unit", "IDU-1", 1.0, 0.5
    )
    assert source.anchor == "duct_connection"
    assert (terminal.entity_type, terminal.entity_id, terminal.x_m, terminal.y_m) == (
        "air_terminal", "DIFF-1", 2.0, 0.5
    )


def test_explicit_cad_mapping_rejects_missing_or_ambiguous_relationships():
    with pytest.raises(ValueError, match="uniquely resolved indoor-unit"):
        build_explicit_cad_mapping_placements(
            mapping={
                "source_or_sink_coordinate": [0, 0],
                "terminal_mappings": [{
                    "terminal_id": "T-1", "room_id": "ROOM-1",
                    "node_coordinate": [1, 0],
                }],
            },
            target_to_m_scale=1.0,
            system_id="SYS-1",
            mapped_room_ids=("ROOM-1",),
            relationships=(),
        )


def test_explicit_cad_mapping_rejects_duplicate_terminal_rows_and_bad_units():
    relation_rows = (
        _relationship(),
        _relationship(
            relationship_type="room_terminal",
            terminal_id="T-1",
            air_terminal_id="DIFF-1",
        ),
    )
    mapping = {
        "source_or_sink_coordinate": [0, 0],
        "terminal_mappings": [
            {"terminal_id": "T-1", "room_id": "ROOM-1", "node_coordinate": [1, 0]},
            {"terminal_id": "T-1", "room_id": "ROOM-1", "node_coordinate": [2, 0]},
        ],
    }
    with pytest.raises(ValueError, match="mapped more than once"):
        build_explicit_cad_mapping_placements(
            mapping=mapping, target_to_m_scale=1.0, system_id="SYS-1",
            mapped_room_ids=("ROOM-1",), relationships=relation_rows,
        )
    with pytest.raises(ValueError, match="target_to_m_scale"):
        build_explicit_cad_mapping_placements(
            mapping=mapping, target_to_m_scale=0.0, system_id="SYS-1",
            mapped_room_ids=("ROOM-1",), relationships=relation_rows,
        )
