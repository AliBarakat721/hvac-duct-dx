import pytest

from air_distribution.geometry import JetCone3D, Room3D, calculate_3d_geometric_coverage


@pytest.mark.parametrize(
    ("room", "jet"),
    [
        (
            Room3D(8.0, 6.0, 3.0),
            JetCone3D(4.0, 3.0, 2.9, 0.0, 0.0, -1.0, 30.0, 2.5),
        ),
        (
            Room3D(12.0, 8.0, 3.2),
            JetCone3D(2.0, 4.0, 3.1, 1.0, 0.0, 0.0, 18.0, 9.0),
        ),
        (
            Room3D(18.0, 2.4, 3.0),
            JetCone3D(0.5, 1.2, 2.9, 1.0, 0.0, 0.0, 8.0, 17.0),
        ),
    ],
    ids=("office-ceiling-downward", "classroom-horizontal-four-way-sector", "corridor-slot-axis"),
)
def test_room_scenario_geometric_coverage_is_finite_and_bounded(room, jet):
    result = calculate_3d_geometric_coverage(
        room, (jet,), cells_per_axis=(18, 12, 8),
    )
    assert result.total_voxels == 18 * 12 * 8
    assert 0.0 < result.coverage_fraction <= 1.0
    assert result.coverage_percent == pytest.approx(result.coverage_fraction * 100.0)


def test_same_jet_envelope_covers_smaller_fraction_of_larger_room():
    jet = JetCone3D(0.5, 3.0, 2.9, 1.0, 0.0, 0.0, 15.0, 7.0)
    small = calculate_3d_geometric_coverage(
        Room3D(8.0, 6.0, 3.0), (jet,), cells_per_axis=(20, 12, 8),
    )
    large = calculate_3d_geometric_coverage(
        Room3D(12.0, 8.0, 3.0), (jet,), cells_per_axis=(20, 12, 8),
    )
    assert large.coverage_fraction < small.coverage_fraction


@pytest.mark.parametrize(
    ("room_name", "room", "total_cfm", "quantity", "ao_m2", "family", "expected_throw_m"),
    [
        ("office-four-way", Room3D(8.0, 6.0, 3.0), 600.0, 4, 0.09290304,
         "four_way_ceiling", 1.7651577602),
        ("classroom-four-way", Room3D(12.0, 8.0, 3.2), 1200.0, 4, 0.09290304,
         "four_way_ceiling", 3.5303155205),
        ("corridor-continuous-slot", Room3D(18.0, 2.4, 3.0), 500.0, 1, 0.15,
         "ceiling_linear_slot_surface", 6.7020968228),
        ("high-sidewall-grille", Room3D(10.0, 8.0, 3.0), 500.0, 1, 0.05,
         "high_sidewall_zero_deflection", 12.0304948404),
    ],
    ids=("office-4way", "classroom-4way", "corridor-slot", "high-sidewall"),
)
def test_room_airflow_cases_match_independent_hand_throw_calculations(
    room_name, room, total_cfm, quantity, ao_m2, family, expected_throw_m,
):
    from air_distribution.engine import calculate_throw

    airflow_per_diffuser = total_cfm / quantity
    result = calculate_throw(
        airflow_cfm=airflow_per_diffuser,
        effective_outlet_area_m2=ao_m2,
        target_velocity_m_s=0.5,
        family=family,
    )
    assert airflow_per_diffuser * quantity == pytest.approx(total_cfm)
    assert result.throw_m == pytest.approx(expected_throw_m, rel=1e-9)
    assert result.verification_status == "engineering_estimate_not_product_verified"
    assert room.length_m > 0 and room.width_m > 0 and room.height_m > 0


def test_four_way_ceiling_orientation_has_four_distinct_horizontal_jets():
    room = Room3D(8.0, 6.0, 3.0)
    origin = (4.0, 3.0, 2.9)
    jets = (
        JetCone3D(*origin, 1.0, 0.0, 0.0, 20.0, 4.0),
        JetCone3D(*origin, -1.0, 0.0, 0.0, 20.0, 4.0),
        JetCone3D(*origin, 0.0, 1.0, 0.0, 20.0, 4.0),
        JetCone3D(*origin, 0.0, -1.0, 0.0, 20.0, 4.0),
    )
    result = calculate_3d_geometric_coverage(
        room, jets, cells_per_axis=(24, 18, 9),
    )
    assert result.total_voxels == 24 * 18 * 9
    assert 0.0 < result.coverage_fraction <= 1.0


def test_polygon_room_and_interior_hole_clip_geometric_coverage():
    room = Room3D(
        4.0, 4.0, 3.0,
        footprint_polygon_xy=(
            (0.0, 0.0), (4.0, 0.0), (4.0, 2.0),
            (2.0, 2.0), (2.0, 4.0), (0.0, 4.0),
        ),
    )
    jet = JetCone3D(0.5, 0.5, 1.5, 1.0, 0.0, 0.0, 35.0, 4.0)
    result = calculate_3d_geometric_coverage(
        room, (jet,), cells_per_axis=(4, 4, 2),
        interior_holes_xy=(((0.4, 0.4), (1.6, 0.4), (1.6, 1.6), (0.4, 1.6)),),
    )
    assert result.total_voxels < 4 * 4 * 2
    assert result.covered_voxels <= result.total_voxels


def test_obstacle_blocks_geometric_jet_line_of_sight():
    from air_distribution.geometry import Obstacle3D

    room = Room3D(4.0, 4.0, 3.0)
    jet = JetCone3D(0.1, 2.0, 1.5, 1.0, 0.0, 0.0, 10.0, 3.8)
    clear = calculate_3d_geometric_coverage(
        room, (jet,), cells_per_axis=(40, 40, 30),
    )
    blocked = calculate_3d_geometric_coverage(
        room, (jet,), cells_per_axis=(40, 40, 30),
        obstacles=(Obstacle3D(1.5, 1.7, 1.2, 1.8, 2.3, 1.8, "cabinet"),),
    )
    assert blocked.covered_voxels < clear.covered_voxels
    assert blocked.total_voxels < clear.total_voxels
