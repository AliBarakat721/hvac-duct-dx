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

def _unit_direction(jet: JetCone3D) -> tuple[float, float, float]:
    vector = (jet.direction_x, jet.direction_y, jet.direction_z)
    if any(not math.isfinite(float(v)) for v in vector):
        raise ValueError("jet direction must be finite")
    norm = math.sqrt(sum(float(v) ** 2 for v in vector))
    if norm <= 0:
        raise ValueError("jet direction must be non-zero")
    return tuple(float(v) / norm for v in vector)

def calculate_3d_geometric_coverage(room: Room3D, jets: tuple[JetCone3D, ...],
    *, cells_per_axis: tuple[int, int, int] = (24, 16, 8)) -> GeometricCoverageResult:
    """Voxel-center coverage by ideal cones; walls, buoyancy and velocity are excluded."""
    dimensions = (room.length_m, room.width_m, room.height_m)
    if any(not math.isfinite(float(v)) or float(v) <= 0 for v in dimensions):
        raise ValueError("room dimensions must be finite and positive")
    if len(cells_per_axis) != 3 or any(isinstance(n, bool) or int(n) <= 0 for n in cells_per_axis):
        raise ValueError("cells_per_axis must contain three positive integers")
    if not jets:
        raise ValueError("at least one jet cone is required")
    prepared = []
    for jet in jets:
        vals = (jet.origin_x_m, jet.origin_y_m, jet.origin_z_m, jet.half_angle_deg, jet.max_distance_m)
        if any(not math.isfinite(float(v)) for v in vals):
            raise ValueError("jet geometry must be finite")
        if not 0 < jet.half_angle_deg < 90 or jet.max_distance_m <= 0:
            raise ValueError("jet half-angle must be between 0 and 90 and range positive")
        prepared.append((jet, _unit_direction(jet), math.tan(math.radians(jet.half_angle_deg))))
    nx, ny, nz = map(int, cells_per_axis)
    dx, dy, dz = room.length_m / nx, room.width_m / ny, room.height_m / nz
    covered, total = 0, nx * ny * nz
    for ix in range(nx):
        x = room.origin_x_m + (ix + 0.5) * dx
        for iy in range(ny):
            y = room.origin_y_m + (iy + 0.5) * dy
            for iz in range(nz):
                z = room.origin_z_m + (iz + 0.5) * dz
                for jet, direction, slope in prepared:
                    rx, ry, rz = x - jet.origin_x_m, y - jet.origin_y_m, z - jet.origin_z_m
                    axial = rx * direction[0] + ry * direction[1] + rz * direction[2]
                    if axial < 0 or axial > jet.max_distance_m:
                        continue
                    radial_sq = max(0.0, rx * rx + ry * ry + rz * rz - axial * axial)
                    if radial_sq <= (axial * slope) ** 2:
                        covered += 1
                        break
    fraction = covered / total
    return GeometricCoverageResult(total, covered, fraction, fraction * 100.0, (dx, dy, dz))
