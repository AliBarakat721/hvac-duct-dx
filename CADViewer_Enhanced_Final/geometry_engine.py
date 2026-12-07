"""Canonical geometry engine.

This module is the **single source of truth** for every geometric operation in
the application: ring normalisation, area/perimeter, polygon validation,
overlap (IoU) tests, duplicate suppression, snapping, gap detection, and safe
merge/split helpers.

Conventions
-----------
* Rings are ordered lists of ``(x, y)`` tuples in **drawing units**, *not*
  closed (the last vertex is not repeated) and free of consecutive duplicates.
* Functions whose name ends in ``_m`` (or that take ``unit_scale``) operate in
  **metres**: ``metres = drawing_units * unit_scale``.
* Nothing here mutates the CAD entities it is given; every helper returns new
  objects.  This keeps detection and editing non-destructive.

Shapely is used for robust topology.  When it is unavailable the module still
imports and the cheap operations (area, perimeter, point-in-polygon, snapping,
orthogonal projection) keep working; the topology-heavy helpers then return a
clear "unavailable" reason instead of raising.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

try:  # Shapely is a hard requirement, but degrade gracefully if missing.
    from shapely.geometry import (GeometryCollection, LineString, MultiPolygon,
                                  Polygon)
    from shapely.ops import split as _shapely_split
    from shapely.ops import unary_union
    from shapely.validation import explain_validity

    try:
        from shapely import make_valid as _make_valid
    except Exception:  # pragma: no cover - very old Shapely
        from shapely.validation import make_valid as _make_valid

    HAS_SHAPELY = True
except Exception:  # pragma: no cover - exercised only on broken installs
    HAS_SHAPELY = False
    _make_valid = None


TAU = 2.0 * math.pi
