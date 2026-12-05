"""Indoor Unit placement: manual validation and automatic best-location search.

Pure geometry module (no GUI / DB dependencies). All lengths are in metres and
all positions are plan-view coordinates in the same frame as the room polygon.

Conventions
-----------
* ``x_m, y_m`` is the centre of the unit's plan footprint.
* ``rotation_deg`` is 0 (width along X) or 90 (width along Y).
* The footprint is inflated by ``clearance_m`` on every side before it is tested
  against the room, so a unit never touches a wall and keeps a service gap.

Automatic placement objective
-----------------------------
The best location is the feasible one that minimises an estimated duct cost:

* ``trunk-and-branch length``: a straight trunk through the unit (along X or Y,
  whichever is shorter) spanning every outlet, plus a perpendicular branch to
  each outlet.
* plus ``return_weight`` times the same estimate for return grilles;
* plus ``critical_path_weight`` times the Manhattan distance to the farthest
  outlet. Trunk-and-branch length is flat along the trunk, so this term pulls
  the unit toward the middle of the layout and shortens the critical (highest
  pressure drop) path that sizes the fan.

All terms are estimates used only to rank candidate positions. No duct router
exists yet, so none of them is a routed duct length or a pressure-loss result.
"""
from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

from placement_engine import Point, point_in_polygon, validate_polygon

DEFAULT_CLEARANCE_M = 0.10
DEFAULT_DIFFUSER_GAP_M = 0.30
DEFAULT_RETURN_GAP_M = 0.30
DEFAULT_SERVICE_ZONE_M = 0.60
DEFAULT_GRID_STEP_M = 0.20
DEFAULT_RETURN_WEIGHT = 0.5
DEFAULT_CRITICAL_PATH_WEIGHT = 0.5
DEFAULT_FOOTPRINT_M = (0.90, 0.70)
_EPS = 1e-9


class UnitPlacementStatus(Enum):
    SUCCESS = "SUCCESS"
    NO_FEASIBLE_LOCATION = "NO_FEASIBLE_LOCATION"
    INVALID_GEOMETRY = "INVALID_GEOMETRY"
    INVALID_INPUT = "INVALID_INPUT"


@dataclass(frozen=True)
class UnitFootprint:
    """Plan footprint of an indoor unit, metres (width along X at rotation 0)."""

    width_m: float
    depth_m: float
    assumed: bool = False


@dataclass(frozen=True)
class UnitCandidate:
    x_m: float
    y_m: float
    rotation_deg: int
    score: float
    est_supply_duct_m: float
    est_return_duct_m: float
    est_critical_path_m: float = 0.0


@dataclass(frozen=True)
class IndoorUnitPlacementResult:
    status: UnitPlacementStatus
    best: UnitCandidate | None = None
    footprint: UnitFootprint | None = None
    alternatives: tuple[UnitCandidate, ...] = ()
    messages: tuple[str, ...] = ()


def footprint_from_dims_mm(dims: object) -> UnitFootprint:
    """Parse a catalog string 'W x H x D' (mm) into a plan footprint (W x D).

    The catalog order is Width x Height x Depth. If the text cannot be parsed
    the default footprint is returned with ``assumed=True`` so callers can warn.
    """
    numbers = re.findall(r"\d+(?:\.\d+)?", str(dims or ""))
    if len(numbers) >= 3:
        width_mm, depth_mm = float(numbers[0]), float(numbers[2])
        if width_mm > 0 and depth_mm > 0:
            return UnitFootprint(width_mm / 1000.0, depth_mm / 1000.0, False)
    return UnitFootprint(DEFAULT_FOOTPRINT_M[0], DEFAULT_FOOTPRINT_M[1], True)


def footprint_rect(cx: float, cy: float, footprint: UnitFootprint,
                   rotation_deg: int, inflate_m: float = 0.0
                   ) -> tuple[float, float, float, float]:
    """Return (xmin, ymin, xmax, ymax) of the footprint, optionally inflated."""
    w, d = (footprint.width_m, footprint.depth_m)
    if int(rotation_deg) % 180 == 90:
        w, d = d, w
    hw, hd = w / 2.0 + inflate_m, d / 2.0 + inflate_m
    return (cx - hw, cy - hd, cx + hw, cy + hd)


def _orient(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _properly_cross(a: Point, b: Point, c: Point, d: Point) -> bool:
    """True only for a strict crossing (touching / collinear does not count)."""
    o1, o2 = _orient(a, b, c), _orient(a, b, d)
    o3, o4 = _orient(c, d, a), _orient(c, d, b)
    return ((o1 > _EPS and o2 < -_EPS) or (o1 < -_EPS and o2 > _EPS)) and \
           ((o3 > _EPS and o4 < -_EPS) or (o3 < -_EPS and o4 > _EPS))


def rect_inside_polygon(rect: tuple[float, float, float, float],
                        polygon: Sequence[Point]) -> bool:
    """True if the axis-aligned rectangle lies entirely inside the polygon.

    Works for concave polygons: all corners must be inside, no polygon vertex
    may lie strictly inside the rectangle, and no polygon edge may properly
    cross a rectangle edge.
    """
    x0, y0, x1, y1 = rect
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    if not all(point_in_polygon(c, polygon) for c in corners):
        return False
    for vx, vy in polygon:
        if x0 + _EPS < vx < x1 - _EPS and y0 + _EPS < vy < y1 - _EPS:
            return False
    n = len(polygon)
    for i in range(n):
        p, q = polygon[i], polygon[(i + 1) % n]
        for j in range(4):
            if _properly_cross(p, q, corners[j], corners[(j + 1) % 4]):
                return False
    return True


def _point_to_rect_distance(p: Point, rect: tuple[float, float, float, float]) -> float:
    x0, y0, x1, y1 = rect
    dx = max(x0 - p[0], 0.0, p[0] - x1)
    dy = max(y0 - p[1], 0.0, p[1] - y1)
    return math.hypot(dx, dy)


def _rects_overlap(a: tuple[float, float, float, float],
                   b: tuple[float, float, float, float]) -> bool:
    """Return whether two axis-aligned plan footprints have positive overlap."""
    return (a[0] < b[2] - _EPS and a[2] > b[0] + _EPS
            and a[1] < b[3] - _EPS and a[3] > b[1] + _EPS)


def _segment_intersects_rect(a: Point, b: Point,
                             rect: tuple[float, float, float, float]) -> bool:
    """Return whether a wall opening segment intersects an exclusion rectangle."""
    x0, y0, x1, y1 = rect
    def inside(point: Point) -> bool:
        return x0 - _EPS <= point[0] <= x1 + _EPS and y0 - _EPS <= point[1] <= y1 + _EPS

    if inside(a) or inside(b):
        return True
    corners = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    edges = tuple(zip(corners, corners[1:] + corners[:1]))
    def on_segment(p: Point, q: Point, r: Point) -> bool:
        return (min(p[0], r[0]) - _EPS <= q[0] <= max(p[0], r[0]) + _EPS
                and min(p[1], r[1]) - _EPS <= q[1] <= max(p[1], r[1]) + _EPS)
    def intersects(p: Point, q: Point, r: Point, s: Point) -> bool:
        o1, o2, o3, o4 = _orient(p, q, r), _orient(p, q, s), _orient(r, s, p), _orient(r, s, q)
        if ((o1 > _EPS and o2 < -_EPS) or (o1 < -_EPS and o2 > _EPS)) and \
                ((o3 > _EPS and o4 < -_EPS) or (o3 < -_EPS and o4 > _EPS)):
            return True
        return ((abs(o1) <= _EPS and on_segment(p, r, q))
                or (abs(o2) <= _EPS and on_segment(p, s, q))
                or (abs(o3) <= _EPS and on_segment(r, p, s))
                or (abs(o4) <= _EPS and on_segment(r, q, s)))
    return any(intersects(a, b, edge_a, edge_b) for edge_a, edge_b in edges)


def _clean_flow(value: object) -> float:
    """Return a finite positive airflow, or 0.0 when the value is unusable."""
    try:
        flow = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    return flow if math.isfinite(flow) and flow > 0 else 0.0


def _outlet_points_and_flows(outlets: Sequence[Point | Sequence[float]],
                             airflow_cfm: Sequence[float] | None = None
                             ) -> tuple[list[Point], list[float]]:
    points: list[Point] = []
    flows: list[float] = []
    for index, outlet in enumerate(outlets):
        points.append((float(outlet[0]), float(outlet[1])))
        value = (airflow_cfm[index] if airflow_cfm is not None and index < len(airflow_cfm)
                 else (outlet[2] if len(outlet) >= 3 else 1.0))
        flows.append(_clean_flow(value))
    positive = [flow for flow in flows if flow > 0]
    if not positive:
        flows = [1.0] * len(points)
    else:
        mean_flow = sum(positive) / len(positive)
        flows = [flow / mean_flow if flow > 0 else 1.0 for flow in flows]
    return points, flows


def airflow_input_warnings(count: int,
                           airflow_cfm: Sequence[float] | None) -> tuple[str, ...]:
    """Warn when only some diffusers have usable airflow.

    Weighting treats a missing, zero, negative or non-finite value as the
    average of the valid ones. That is a silent guess when the data is
    partially present, so the caller is told which diffusers were guessed.
    If no diffuser has airflow (or no list is given) the result is plain equal
    weighting, which is a consistent choice and produces no warning.
    """
    if airflow_cfm is None or count <= 0:
        return ()
    flows = [_clean_flow(airflow_cfm[i]) if i < len(airflow_cfm) else 0.0
             for i in range(count)]
    missing = [i + 1 for i, flow in enumerate(flows) if flow <= 0]
    if not missing or len(missing) == count:
        return ()
    names = ", ".join(f"#{n}" for n in missing)
    return (f"Airflow is missing or invalid for diffuser {names}; it was weighted "
            "as the average of the others, so the unit location may be biased. "
            "Enter CFM for every diffuser.",)


def _trunk_branch_length(unit: Point, outlets: Sequence[Point | Sequence[float]],
                         airflow_cfm: Sequence[float] | None = None) -> float:
    """Estimated duct length: one straight trunk through the unit + branches.

    Tries a trunk along X and along Y and returns the shorter total. Positive
    CFM values are normalized to mean weight 1.0, so uniform airflow preserves
    the legacy result while high-flow branches contribute proportionally more.
    """
    if not outlets:
        return 0.0
    points, flows = _outlet_points_and_flows(outlets, airflow_cfm)
    xs = [unit[0], *(p[0] for p in points)]
    ys = [unit[1], *(p[1] for p in points)]
    along_x = (max(xs) - min(xs)) + sum(
        flow * abs(point[1] - unit[1]) for point, flow in zip(points, flows))
    along_y = (max(ys) - min(ys)) + sum(
        flow * abs(point[0] - unit[0]) for point, flow in zip(points, flows))
    return min(along_x, along_y)


def validate_indoor_unit_position(
    polygon: Sequence[Point],
    x_m: float,
    y_m: float,
    footprint: UnitFootprint,
    rotation_deg: int = 0,
    diffusers: Sequence[Point] = (),
    *,
    clearance_m: float = DEFAULT_CLEARANCE_M,
    diffuser_gap_m: float = DEFAULT_DIFFUSER_GAP_M,
    service_zone_m: float = DEFAULT_SERVICE_ZONE_M,
    door_openings: Sequence[tuple[Point, Point]] = (),
    returns: Sequence[Point] = (),
    return_gap_m: float = DEFAULT_RETURN_GAP_M,
    other_units: Sequence[tuple[Point, UnitFootprint, int]] = (),
) -> tuple[str, ...]:
    """Return human-readable errors for a manual placement (empty = valid)."""
    errors: list[str] = []
    try:
        x, y = float(x_m), float(y_m)
    except (TypeError, ValueError):
        return ("Indoor unit position must be numeric.",)
    if not (math.isfinite(x) and math.isfinite(y)):
        return ("Indoor unit position must be finite.",)
    if int(rotation_deg) % 180 not in (0, 90):
        errors.append("Indoor unit rotation must be 0 or 90 degrees.")
    if not math.isfinite(service_zone_m) or service_zone_m < 0:
        errors.append("Indoor unit service-zone clearance must be finite and non-negative.")
        service_zone_m = 0.0
    ok, info = validate_polygon(list(polygon))
    if not ok:
        return (f"Room boundary is invalid: {info}",)
    inflated = footprint_rect(x, y, footprint, rotation_deg, clearance_m)
    if not rect_inside_polygon(inflated, polygon):
        errors.append(
            "Indoor unit footprint (with %.0f mm clearance) is not fully inside the room."
            % (clearance_m * 1000.0))
    bare = footprint_rect(x, y, footprint, rotation_deg, 0.0)
    for index, d in enumerate(diffusers, start=1):
        if _point_to_rect_distance((float(d[0]), float(d[1])), bare) < diffuser_gap_m:
            errors.append(
                f"Indoor unit is closer than {diffuser_gap_m:.2f} m to diffuser #{index}.")
    for index, r in enumerate(returns, start=1):
        if _point_to_rect_distance((float(r[0]), float(r[1])), bare) < return_gap_m:
            errors.append(
                f"Indoor unit is closer than {return_gap_m:.2f} m to return #{index}.")
    for index, (other_center, other_footprint, other_rotation) in enumerate(other_units, start=1):
        other_rect = footprint_rect(
            float(other_center[0]), float(other_center[1]), other_footprint,
            other_rotation)
        if _rects_overlap(bare, other_rect):
            errors.append(f"Indoor unit overlaps indoor unit #{index}.")
    service_zone = footprint_rect(x, y, footprint, rotation_deg, service_zone_m)
    for index, (start, end) in enumerate(door_openings, start=1):
        if _segment_intersects_rect(start, end, service_zone):
            errors.append(f"Indoor unit service zone overlaps door opening #{index}.")
    return tuple(errors)


def auto_place_indoor_unit(
    polygon: Sequence[Point],
    footprint: UnitFootprint,
    diffusers: Sequence[Point],
    returns: Sequence[Point] = (),
    *,
    clearance_m: float = DEFAULT_CLEARANCE_M,
    diffuser_gap_m: float = DEFAULT_DIFFUSER_GAP_M,
    return_gap_m: float = DEFAULT_RETURN_GAP_M,
    grid_step_m: float = DEFAULT_GRID_STEP_M,
    return_weight: float = DEFAULT_RETURN_WEIGHT,
    critical_path_weight: float = DEFAULT_CRITICAL_PATH_WEIGHT,
    diffuser_airflows_cfm: Sequence[float] | None = None,
    door_openings: Sequence[tuple[Point, Point]] = (),
    service_zone_m: float = DEFAULT_SERVICE_ZONE_M,
    other_units: Sequence[tuple[Point, UnitFootprint, int]] = (),
    max_alternatives: int = 3,
) -> IndoorUnitPlacementResult:
    """Find the feasible unit position with the shortest estimated duct run.

    Deterministic: identical inputs always give identical output. Ties are
    broken by (score, y, x, rotation).
    """
    if footprint.width_m <= 0 or footprint.depth_m <= 0 or not (
            math.isfinite(footprint.width_m) and math.isfinite(footprint.depth_m)):
        return IndoorUnitPlacementResult(
            UnitPlacementStatus.INVALID_INPUT, messages=("Unit footprint must be positive.",))
    if grid_step_m <= 0 or not math.isfinite(grid_step_m):
        return IndoorUnitPlacementResult(
            UnitPlacementStatus.INVALID_INPUT, messages=("Grid step must be positive.",))
    if not diffusers:
        return IndoorUnitPlacementResult(
            UnitPlacementStatus.INVALID_INPUT,
            messages=("Place the diffusers first: the unit location is optimised against them.",))
    ok, info = validate_polygon(list(polygon))
    if not ok:
        return IndoorUnitPlacementResult(
            UnitPlacementStatus.INVALID_GEOMETRY, messages=(f"Room boundary is invalid: {info}",))

    sup = [(float(p[0]), float(p[1])) for p in diffusers]
    _, sup_flows = _outlet_points_and_flows(sup, diffuser_airflows_cfm)
    ret = [(float(p[0]), float(p[1])) for p in returns]
    xs = [p[0] for p in polygon]
    ys = [p[1] for p in polygon]

    def evaluate(cx: float, cy: float, rot: int) -> UnitCandidate | None:
        bare = footprint_rect(cx, cy, footprint, rot, 0.0)
        if any(_point_to_rect_distance(d, bare) < diffuser_gap_m for d in sup):
            return None
        if any(_point_to_rect_distance(r, bare) < return_gap_m for r in ret):
            return None
        if any(_rects_overlap(bare, footprint_rect(
                float(center[0]), float(center[1]), other_footprint, other_rotation))
               for center, other_footprint, other_rotation in other_units):
            return None
        if not rect_inside_polygon(footprint_rect(cx, cy, footprint, rot, clearance_m), polygon):
            return None
        service_zone = footprint_rect(cx, cy, footprint, rot, service_zone_m)
        if any(_segment_intersects_rect(start, end, service_zone)
               for start, end in door_openings):
            return None
        supply = _trunk_branch_length((cx, cy), sup, sup_flows)
        ret_len = _trunk_branch_length((cx, cy), ret)
        critical = max(abs(cx - d[0]) + abs(cy - d[1]) for d in sup)
        score = supply + return_weight * ret_len + critical_path_weight * critical
        return UnitCandidate(round(cx, 6), round(cy, 6), rot, score, supply, ret_len, critical)

    def sweep(x_lo: float, x_hi: float, y_lo: float, y_hi: float, step: float
              ) -> list[UnitCandidate]:
        found: list[UnitCandidate] = []
        nx = int(math.floor((x_hi - x_lo) / step + _EPS)) + 1
        ny = int(math.floor((y_hi - y_lo) / step + _EPS)) + 1
        for i in range(nx):
            for j in range(ny):
                for rot in (0, 90):
                    cand = evaluate(x_lo + i * step, y_lo + j * step, rot)
                    if cand is not None:
                        found.append(cand)
        return found

    key = lambda c: (round(c.score, 9), c.y_m, c.x_m, c.rotation_deg)  # noqa: E731
    coarse = sweep(min(xs), max(xs), min(ys), max(ys), grid_step_m)
    if not coarse:
        return IndoorUnitPlacementResult(
            UnitPlacementStatus.NO_FEASIBLE_LOCATION, footprint=footprint,
            messages=("No position fits the unit footprint inside the room with the "
                      "required clearance and diffuser/return gap. Use a smaller "
                      "clearance, move diffusers or returns, or place the unit "
                      "manually.",))
    coarse.sort(key=key)
    # Refine around the best coarse cells at one quarter of the step.
    fine_step = grid_step_m / 4.0
    pool = list(coarse)
    for seed in coarse[:5]:
        pool += sweep(seed.x_m - grid_step_m, seed.x_m + grid_step_m,
                      seed.y_m - grid_step_m, seed.y_m + grid_step_m, fine_step)
    unique = {(c.x_m, c.y_m, c.rotation_deg): c for c in pool}
    ranked = sorted(unique.values(), key=key)
    best = ranked[0]
    alts: list[UnitCandidate] = []
    for cand in ranked[1:]:
        if len(alts) >= max_alternatives:
            break
        if all(math.hypot(cand.x_m - a.x_m, cand.y_m - a.y_m) >= 1.0
               for a in (best, *alts)):
            alts.append(cand)
    messages = []
    if footprint.assumed:
        messages.append("Unit dimensions were not available; a default footprint of "
                        "%.2f x %.2f m was assumed." % (footprint.width_m, footprint.depth_m))
    messages.extend(airflow_input_warnings(len(sup), diffuser_airflows_cfm))
    return IndoorUnitPlacementResult(
        UnitPlacementStatus.SUCCESS, best, footprint, tuple(alts), tuple(messages))


__all__ = [
    "DEFAULT_CLEARANCE_M", "DEFAULT_DIFFUSER_GAP_M", "DEFAULT_FOOTPRINT_M",
    "DEFAULT_RETURN_GAP_M", "DEFAULT_SERVICE_ZONE_M",
    "DEFAULT_CRITICAL_PATH_WEIGHT", "DEFAULT_GRID_STEP_M", "DEFAULT_RETURN_WEIGHT", "IndoorUnitPlacementResult",
    "UnitCandidate", "UnitFootprint", "UnitPlacementStatus", "airflow_input_warnings",
    "auto_place_indoor_unit",
    "footprint_from_dims_mm", "footprint_rect", "rect_inside_polygon",
    "validate_indoor_unit_position",
]
