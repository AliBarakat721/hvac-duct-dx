from dataclasses import replace

import pytest

from duct_design.routing.obstacles import route_obstacles_from_snapshot
from integration.project_cad_export import ProjectCadExportSnapshot


def _snapshot():
    entity = {
        "handle": "A1",
        "layer": "A-WALL",
        "kind": "LWPOLYLINE",
        "closed": True,
        "bulges": [0, 0, 0, 0, 0],
        "geometry": [[0, 0], [2, 0], [2, 1], [0, 1], [0, 0]],
    }
    second = {
        **entity,
        "handle": "B1",
        "geometry": [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]],
    }
    return ProjectCadExportSnapshot(
        dependency_status="CURRENT",
        metadata={
            "cad_source_entities": {
                "drawing-A": {"target_to_m_scale": 1.0, "entities": [entity]},
                "drawing-B": {"target_to_m_scale": 0.001, "entities": [second]},
            }
        },
    )


def test_multiple_drawings_require_explicit_registration():
    with pytest.raises(ValueError, match="explicit registration transforms"):
        route_obstacles_from_snapshot(_snapshot(), obstacle_layers=("A-WALL",))


def test_registered_drawings_are_scaled_then_transformed_into_common_metres():
    obstacles = route_obstacles_from_snapshot(
        _snapshot(),
        obstacle_layers=("A-WALL",),
        drawing_transforms={
            "drawing-A": (1, 0, 0, 1, 0, 0),
            "drawing-B": (0, 1, -1, 0, 10, 20),
        },
    )
    assert len(obstacles) == 2
    assert obstacles[0].obstacle_id == "drawing-A:A1"
    assert obstacles[0].exterior[1] == (2.0, 0.0)
    assert obstacles[1].obstacle_id == "drawing-B:B1"
    assert obstacles[1].exterior[0] == (10.0, 20.0)
    assert obstacles[1].exterior[1] == (10.0, 20.001)


def test_registration_requires_exact_drawing_coverage_and_invertible_transform():
    with pytest.raises(ValueError, match="coverage mismatch"):
        route_obstacles_from_snapshot(
            _snapshot(),
            obstacle_layers=("A-WALL",),
            drawing_transforms={"drawing-A": (1, 0, 0, 1, 0, 0)},
        )
    with pytest.raises(ValueError, match="singular"):
        route_obstacles_from_snapshot(
            _snapshot(),
            obstacle_layers=("A-WALL",),
            drawing_transforms={
                "drawing-A": (1, 0, 0, 0, 0, 0),
                "drawing-B": (1, 0, 0, 1, 0, 0),
            },
        )



def test_registration_transforms_can_be_carried_by_immutable_snapshot_metadata():
    snapshot = _snapshot()
    registered = replace(
        snapshot,
        metadata={
            **snapshot.metadata,
            "cad_drawing_transforms": {
                "drawing-A": (1, 0, 0, 1, 0, 0),
                "drawing-B": (1, 0, 0, 1, 5, 0),
            },
        },
    )
    obstacles = route_obstacles_from_snapshot(
        registered,
        obstacle_layers=("A-WALL",),
    )
    assert len(obstacles) == 2
    assert obstacles[1].exterior[0] == (5.0, 0.0)
