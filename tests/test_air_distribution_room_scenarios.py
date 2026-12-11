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
