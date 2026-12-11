"""3D geometric jet-envelope coverage with optional polygon rooms and obstacles.

This is a geometric visibility/coverage screen. It does not calculate airflow
deflection, boundary-layer attachment, recirculation, or velocity fields.
"""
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
    footprint_polygon_xy: tuple[tuple[float, float], ...] = ()


@dataclass(frozen=True)
class Obstacle3D:
    """Axis-aligned obstacle bounding box in world coordinates (metres)."""

    min_x_m: float
    min_y_m: float
    min_z_m: float
    max_x_m: float
    max_y_m: float
    max_z_m: float
    obstacle_id: str = ""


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


def _point_in_polygon(x: float, y: float, polygon: tuple[tuple[float, float], ...]) -> bool:
    inside = False
    count = len(polygon)
    for index, (x1, y1) in enumerate(polygon):
        x2, y2 = polygon[(index + 1) % count]
        cross = (x - x1) * (y2 - y1) - (y - y1) * (x2 - x1)
        if abs(cross) <= 1e-10 and min(x1, x2) - 1e-10 <= x <= max(x1, x2) + 1e-10 and min(y1, y2) - 1e-10 <= y <= max(y1, y2) + 1e-10:
            return True
        if (y1 > y) != (y2 > y):
            x_intersection = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < x_intersection:
                inside = not inside
    return inside


def _validate_obstacle(obstacle: Obstacle3D) -> tuple[float, ...]:
    values = tuple(_finite(name, value) for name, value in (
        ("obstacle.min_x_m", obstacle.min_x_m),
        ("obstacle.min_y_m", obstacle.min_y_m),
        ("obstacle.min_z_m", obstacle.min_z_m),
        ("obstacle.max_x_m", obstacle.max_x_m),
        ("obstacle.max_y_m", obstacle.max_y_m),
        ("obstacle.max_z_m", obstacle.max_z_m),
    ))
    if any(values[index] >= values[index + 3] for index in range(3)):
        raise ValueError("obstacle minimum coordinates must be below maximum coordinates")
    return values


def _inside_obstacle(point: tuple[float, float, float], bounds: tuple[float, ...]) -> bool:
    x, y, z = point
    return (
        bounds[0] <= x <= bounds[3]
        and bounds[1] <= y <= bounds[4]
        and bounds[2] <= z <= bounds[5]
    )


def _segment_intersects_aabb(
    start: tuple[float, float, float],
    end: tuple[float, float, float],
    bounds: tuple[float, ...],
) -> bool:
    """Return whether the finite segment intersects an obstacle AABB."""
    t_min, t_max = 0.0, 1.0
    for axis in range(3):
        delta = end[axis] - start[axis]
        low, high = bounds[axis], bounds[axis + 3]
        if abs(delta) <= 1e-12:
            if start[axis] < low or start[axis] > high:
                return False
            continue
        first = (low - start[axis]) / delta
        second = (high - start[axis]) / delta
        entry, leave = min(first, second), max(first, second)
        t_min = max(t_min, entry)
        t_max = min(t_max, leave)
        if t_min > t_max:
            return False
    return t_max >= 0.0 and t_min <= 1.0


def calculate_3d_geometric_coverage(
    room: Room3D,
    jets: tuple[JetCone3D, ...],
    *,
    cells_per_axis: tuple[int, int, int] = (24, 16, 8),
    obstacles: tuple[Obstacle3D, ...] = (),
    interior_holes_xy: tuple[tuple[tuple[float, float], ...], ...] = (),
) -> GeometricCoverageResult:
    """Sample valid room-air voxel centers inside unobstructed ideal jet cones.

    Polygon footprints and holes clip the sampled room. Obstacles are removed
    from the room-air denominator and block straight geometric line of sight.
    Obstacle blocking is not a fluid-flow or jet-deflection calculation.
    """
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
    if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0
           for value in cells_per_axis):
        raise ValueError("cells_per_axis must contain three positive integers")
    if not jets:
        raise ValueError("at least one jet cone is required")

    polygon = tuple(
        (_finite("room polygon x", point[0]), _finite("room polygon y", point[1]))
        for point in room.footprint_polygon_xy
    )
    if polygon and len(polygon) < 3:
        raise ValueError("room footprint polygon must contain at least three points")
    holes = tuple(tuple(
        (_finite("room hole x", point[0]), _finite("room hole y", point[1]))
        for point in ring
    ) for ring in interior_holes_xy)
    if any(len(ring) < 3 for ring in holes):
        raise ValueError("each room interior hole must contain at least three points")

    prepared_obstacles = tuple(_validate_obstacle(item) for item in obstacles)
    prepared_jets = []
    for jet in jets:
        origin = tuple(_finite(name, value) for name, value in (
            ("jet.origin_x_m", jet.origin_x_m),
            ("jet.origin_y_m", jet.origin_y_m),
            ("jet.origin_z_m", jet.origin_z_m),
        ))
        half_angle = _finite("jet.half_angle_deg", jet.half_angle_deg)
        max_distance = _finite("jet.max_distance_m", jet.max_distance_m)
        if not 0 < half_angle < 90 or max_distance <= 0:
            raise ValueError("jet half-angle must be between 0 and 90 and range positive")
        prepared_jets.append((
            origin, _unit_direction(jet), math.tan(math.radians(half_angle)),
            max_distance,
        ))

    nx, ny, nz = cells_per_axis
    length, width, height = dimensions
    ox, oy, oz = origins
    dx, dy, dz = length / nx, width / ny, height / nz
    covered, total = 0, 0
    for ix in range(nx):
        x = ox + (ix + 0.5) * dx
        for iy in range(ny):
            y = oy + (iy + 0.5) * dy
            if polygon and not _point_in_polygon(x, y, polygon):
                continue
            if any(_point_in_polygon(x, y, hole) for hole in holes):
                continue
            for iz in range(nz):
                z = oz + (iz + 0.5) * dz
                point = (x, y, z)
                if any(_inside_obstacle(point, bounds) for bounds in prepared_obstacles):
                    continue
                total += 1
                for origin, direction, slope, max_distance in prepared_jets:
                    rx, ry, rz = x - origin[0], y - origin[1], z - origin[2]
                    axial = rx * direction[0] + ry * direction[1] + rz * direction[2]
                    if axial < 0 or axial > max_distance:
                        continue
                    radial_sq = max(0.0, rx * rx + ry * ry + rz * rz - axial * axial)
                    if radial_sq > (axial * slope) ** 2:
                        continue
                    if any(_segment_intersects_aabb(origin, point, bounds)
                           for bounds in prepared_obstacles):
                        continue
                    covered += 1
                    break
    if total <= 0:
        raise ValueError("room geometry contains no valid air voxels at the selected grid resolution")
    fraction = covered / total
    return GeometricCoverageResult(
        total, covered, fraction, fraction * 100.0, (dx, dy, dz)
    )
