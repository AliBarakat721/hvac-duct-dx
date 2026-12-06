"""Outdoor unit FRONT ELEVATION (not a plan symbol).  Origin = bottom-left of
cabinet at pipe/leg bottoms.  scale = metres per reference pixel."""
from __future__ import annotations

from .primitives import catmull_rom, line, poly

X0, Y_BOTTOM = 82, 487


def build(scale: float = 0.002):
    def P(x, y):
        return ((x - X0) * scale, (Y_BOTTOM - y) * scale)

    B = "UNIT_BODY"
    prims = []

    def rect(x1, y1, x2, y2):
        prims.append(poly([P(x1, y1), P(x2, y1), P(x2, y2), P(x1, y2)], B))

    def ln(p, q):
        prims.append(line(P(*p), P(*q), B))

    def spl(pts):
        prims.append(poly(catmull_rom([P(*p) for p in pts]), B, closed=False))

    rect(82, 164, 586, 371)
    rect(586, 250, 593, 283); rect(586, 297, 596, 312); rect(586, 327, 596, 354)
    rect(76, 336, 87, 380); rect(82, 336, 87, 371)
    rect(581, 336, 592, 380); rect(581, 336, 586, 371)
    rect(76, 380, 152, 398); rect(516, 380, 592, 398)
    rect(147, 398, 521, 435)
    ln((152, 380), (152, 435)); ln((516, 380), (516, 435))
    for x1, x2, fl in ((172, 196, -1), (472, 495, +1)):
        rect(x1, 435, x2, 487)
        xi = x1 + 3 if fl < 0 else x2 - 3
        ln((xi, 435), (xi, 478))
        xe = x1 if fl < 0 else x2
        spl([(xe + fl * 7, 487), (xe + fl * 1, 480), (xi, 468)])
    rect(130, 139, 387, 164)
    ln((130, 152), (387, 152))
    spl([(130, 139), (190, 117), (258, 96)])
    spl([(387, 139), (326, 117), (258, 96)])
    ln((185, 120), (333, 120))
    for x in (162, 209, 258, 307, 354):
        ln((258, 96), (x, 164))
    prims.append(poly([P(258, 6), P(322, 50), P(294, 50), P(294, 75),
                       P(222, 75), P(222, 50), P(194, 50)], "UNIT_AIRFLOW"))
    return prims
