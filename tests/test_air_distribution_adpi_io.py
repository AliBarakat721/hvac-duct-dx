import pytest

from air_distribution.adpi import ADPIError
from air_distribution.adpi_io import read_adpi_samples_csv
from room_geometry import RoomGeometry


def _geometry():
    return RoomGeometry.from_vertices(
        ((0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)),
        height_m=3.0,
    )


def _write_csv(path, body, header=(
    "point_id,x_m,y_m,z_m,local_temperature_c,local_velocity_m_s,occupied_zone"
)):
    path.write_text(header + "\n" + body, encoding="utf-8")


def test_imports_only_engineer_flagged_occupied_zone_points(tmp_path):
    path = tmp_path / "field.csv"
    _write_csv(
        path,
        "P1,1,1,1.1,24,0.20,true\n"
        "P2,2,2,1.1,25,0.25,yes\n"
        "P3,3,3,1.1,26,0.40,false\n",
    )
    points = read_adpi_samples_csv(path, room_geometry=_geometry())
    assert [point.point_id for point in points] == ["P1", "P2"]
    assert points[0].x_m == pytest.approx(1.0)


def test_rejects_missing_required_csv_columns(tmp_path):
    path = tmp_path / "field.csv"
    _write_csv(path, "P1,1,1,1.1,24,0.2,true\n", header="point_id,x_m,y_m")
    with pytest.raises(ADPIError, match="missing required columns"):
        read_adpi_samples_csv(path, room_geometry=_geometry())


@pytest.mark.parametrize(
    "row",
    [
        "P1,8,1,1.1,24,0.2,true\n",
        "P1,1,1,3.1,24,0.2,true\n",
        "P1,1,1,1.1,24,-0.1,true\n",
        "P1,1,1,1.1,24,nan,true\n",
        "P1,1,1,1.1,24,0.2,unknown\n",
    ],
)
def test_rejects_invalid_occupied_zone_rows(tmp_path, row):
    path = tmp_path / "field.csv"
    _write_csv(path, row)
    with pytest.raises(ADPIError):
        read_adpi_samples_csv(path, room_geometry=_geometry())


def test_rejects_duplicate_ids_and_empty_occupied_zone(tmp_path):
    path = tmp_path / "duplicates.csv"
    _write_csv(
        path,
        "P1,1,1,1.1,24,0.2,true\n"
        "P1,2,2,1.1,24,0.2,true\n",
    )
    with pytest.raises(ADPIError, match="duplicate"):
        read_adpi_samples_csv(path, room_geometry=_geometry())

    _write_csv(path, "P2,2,2,1.1,24,0.2,false\n")
    with pytest.raises(ADPIError, match="no rows"):
        read_adpi_samples_csv(path, room_geometry=_geometry())


def test_requires_valid_room_geometry(tmp_path):
    path = tmp_path / "field.csv"
    _write_csv(path, "P1,1,1,1.1,24,0.2,true\n")
    invalid = RoomGeometry.from_vertices(((0, 0), (1, 0)), height_m=3.0)
    with pytest.raises(ADPIError, match="valid closed room"):
        read_adpi_samples_csv(path, room_geometry=invalid)
