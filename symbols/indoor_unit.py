"""Indoor unit (plan).  Origin = lower-left of the casing.
scale = metres per reference pixel (0.005 -> casing ~0.92 x 1.70 m)."""
from __future__ import annotations

from .primitives import circle, line, poly

X0, Y_BOTTOM = 44, 366


def build(scale: float = 0.005):
    def P(x, y):
        return ((x - X0) * scale, (Y_BOTTOM - y) * scale)

    prims = []

    def rect(x1, y1, x2, y2, layer="UNIT_BODY", fill=None):
        prims.append(poly([P(x1, y1), P(x2, y1), P(x2, y2), P(x1, y2)], layer, fill=fill))

    def ln(a, b, layer="UNIT_BODY"):
        prims.append(line(P(*a), P(*b), layer))

    rect(44, 25, 228, 366)
    for cx, cy in ((54, 36), (218, 36), (54, 355), (218, 355)):
        prims.append(circle(P(cx, cy), 3 * scale, "UNIT_BODY"))
    rect(66, 52, 155, 338); rect(155, 48, 200, 343); rect(207, 52, 218, 338)
    rect(66, 31, 120, 48); rect(66, 350, 120, 360)
    rect(121, 41, 157, 48); rect(161, 41, 195, 48)
    rect(121, 343, 157, 350); rect(161, 343, 195, 350)
    y = 36
    while y + 4 <= 350:
        rect(200, y, 207, y + 4)
        y += 5
    for y1, y2 in ((76, 150), (240, 315)):
        rect(76, y1, 153, y2)
        for x in (85, 94, 103, 111, 119, 127, 135, 143):
            ln((x, y1), (x, y2))
    rect(97, 169, 143, 221, fill="solid")
    rect(115, 162, 127, 169); rect(115, 221, 127, 229)
    ln((121, 150), (121, 162)); ln((121, 229), (121, 240))
    rect(92, 366, 166, 397)

    def zigzag(x, amp=4, teeth=3, tooth_h=3):
        top, bot = 48, 343
        pts = [P(x, top)]
        for i in range(teeth * 2):
            pts.append(P(x + (amp if i % 2 == 0 else -amp), top + (i + 1) * tooth_h / 2))
        pts.append(P(x, top + teeth * tooth_h))
        pts.append(P(x, bot - teeth * tooth_h))
        for i in range(teeth * 2):
            pts.append(P(x + (amp if i % 2 == 0 else -amp),
                         bot - teeth * tooth_h + (i + 1) * tooth_h / 2))
        pts.append(P(x, bot))
        prims.append(poly(pts, "UNIT_COIL", closed=False))

    zigzag(42); zigzag(51)
    rect(23, 52, 40, 338, layer="UNIT_COIL_FRAME")
    return prims
