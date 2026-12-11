"""3D geometric jet-envelope coverage; not a room-airflow or comfort solver."""
from __future__ import annotations
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Room3D:
    length_m: float
    width_m: float
    height_m: float
    origin_x_m: float = 0.0
    origin_y_m: float = 0.0
    origin_z_m: float = 0.0


@dataclass(frozen=True)
class JetCone3D:
    origin_x_m: float
    origin_y_m: float
    origin_z_m: float
    direction_x: float
    direction_y: float
    direction_z: float
    half_angle_deg: float
    max_distance_m: float


@dataclass(frozen=True)
class GeometricCoverageResult:
    total_voxels: int
    covered_voxels: int
    coverage_fraction: float
    coverage_percent: float
    grid_spacing_m: tuple[float, float, float]
    verification_status: str = "3d_geometric_envelope_approximation"


def _finite(name: str, value: float) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be finite numeric")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be finite numeric") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite numeric")
    return number


def _unit_direction(jet: JetCone3D) -> tuple[float, float, float]:
    vector = tuple(_finite(f"direction_{axis}", value) for axis, value in zip(
        ("x", "y", "z"),
        (jet.direction_x, jet.direction_y, jet.direction_z),
    ))
    norm = math.sqrt(sum(value ** 2 for value in vector))
    if norm <= 0:
        raise ValueError("jet direction must be non-zero")
    return tuple(value / norm for value in vector)


def calculate_3d_geometric_coverage(
    room: Room3D,
    jets: tuple[JetCone3D, ...],
    *,
    cells_per_axis: tuple[int, int, int] = (24, 16, 8),
) -> GeometricCoverageResult:
    """Sample voxel centers inside ideal cones; walls and airflow physics are excluded."""
    dimensions = tuple(_finite(name, value) for name, value in (
        ("room.length_m", room.length_m),
        ("room.width_m", room.width_m),
        ("room.height_m", room.height_m),
    ))
    if any(value <= 0 for value in dimensions):
        raise ValueError("room dimensions must be positive")
    origins = tuple(_finite(name, value) for name, value in (
        ("room.origin_x_m", room.origin_x_m),
        ("room.origin_y_m", room.origin_y_m),
        ("room.origin_z_m", room.origin_z_m),
    ))
    if not isinstance(cells_per_axis, (tuple, list)) or len(cells_per_axis) != 3:
        raise ValueError("cells_per_axis must contain three positive integers")
    if any(
        isinstance(value, bool)
        or not isinstance(value, int)
        or value <= 0
        for value in cells_per_axis
    ):
        raise ValueError("cells_per_axis must contain three positive integers")
    if not jets:
        raise ValueError("at least one jet cone is required")

    prepared = []
    for jet in jets:
        jet_origin = tuple(_finite(name, value) for name, value in (
            ("jet.origin_x_m", jet.origin_x_m),
            ("jet.origin_y_m", jet.origin_y_m),
            ("jet.origin_z_m", jet.origin_z_m),
        ))
        half_angle = _finite("jet.half_angle_deg", jet.half_angle_deg)
        max_distance = _finite("jet.max_distance_m", jet.max_distance_m)
        if not 0 < half_angle < 90 or max_distance <= 0:
            raise ValueError("jet half-angle must be between 0 and 90 and range positive")
        prepared.append((
            jet_origin,
            _unit_direction(jet),
            math.tan(math.radians(half_angle)),
            max_distance,
        ))

    nx, ny, nz = cells_per_axis
    length, width, height = dimensions
    ox, oy, oz = origins
    dx, dy, dz = length / nx, width / ny, height / nz
    covered, total = 0, nx * ny * nz
    for ix in range(nx):
        x = ox + (ix + 0.5) * dx
        for iy in range(ny):
            y = oy + (iy + 0.5) * dy
            for iz in range(nz):
                z = oz + (iz + 0.5) * dz
                for origin, direction, slope, max_distance in prepared:
                    rx, ry, rz = x - origin[0], y - origin[1], z - origin[2]
                    axial = rx * direction[0] + ry * direction[1] + rz * direction[2]
                    if axial < 0 or axial > max_distance:
                        continue
                    radial_sq = max(0.0, rx * rx + ry * ry + rz * rz - axial * axial)
                    if radial_sq <= (axial * slope) ** 2:
                        covered += 1
                        break
    fraction = covered / total
    return GeometricCoverageResult(
        total, covered, fraction, fraction * 100.0, (dx, dy, dz)
    )
