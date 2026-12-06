"""Multi-blade damper (plan).  Origin = left end of body on its centre line.
scale = metres per reference pixel (0.0025 -> body ~0.98 m long)."""
from __future__ import annotations

from .primitives import circle, line, poly

X0, YC = 90, 253.5


def build(scale: float = 0.0025):
    def P(x, y):
        return ((x - X0) * scale, (YC - y) * scale)

    L = "DAMPER"
    prims = []

    def rect(x1, y1, x2, y2, fill=None):
        prims.append(poly([P(x1, y1), P(x2, y1), P(x2, y2), P(x1, y2)], L, fill=fill))

    rect(90, 219, 482, 288)
    prims.append(line(P(90, YC), P(482, YC), L))
    for i, cx in enumerate((130, 216, 293, 369, 447)):
        prims.append(circle(P(cx, YC), 12.5 * scale, L, fill="solid"))
        s = 1 if i % 2 == 0 else -1
        prims.append(line(P(cx - s * 19, 222), P(cx + s * 19, 286), L))
    prims.append(poly([P(42, 249), P(68, 249), P(68, 258), P(42, 258), P(50, 253.5)], L))
    rect(68, 240, 90, 269, "cross")
    rect(482, 239, 502, 269, "cross")
    prims.append(poly([P(*p) for p in
                       ((502, 247), (538, 247), (538, 217), (550, 217), (550, 260), (502, 260))],
                      L, fill="cross"))
    return prims
