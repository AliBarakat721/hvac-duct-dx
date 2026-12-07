"""GUI demo: load a real architectural DXF and capture the yellow snap marker
at an endpoint, a true wall intersection, a nearest point and a midpoint.
Run headless:  QT_QPA_PLATFORM=offscreen python demo_osnap.py
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import sys

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication

try:
    from . import main as app_main
except ImportError:  # pragma: no cover - direct-script compatibility
    import main as app_main
try:
    from .readers import open_drawing
except ImportError:  # pragma: no cover - direct-script compatibility
    from readers import open_drawing

HERE = os.path.dirname(os.path.abspath(__file__))
DXF = "/workspace/real_plan_osnap.dxf"
if not os.path.exists(DXF):
    DXF = os.path.join(HERE, "sample_real_plan.dxf")
OUT = os.path.join(HERE, "snap_demo")

CASES = [
    # name,          cursor probe,        expected point,   mode tweaks
    ("endpoint",     (5970, 3970),        (6000, 4000),     {}),
    ("intersection", (2540, 2040),        (2500, 2000),     {}),
    ("midpoint",     (5050, 1545),        (5000, 1500),     {}),
    ("nearest",      (700, 55),           (700, 0),        {"nearest": True}),
]


def main():
    os.makedirs(OUT, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    win = app_main.Main()
    win.resize(1280, 860)
    win.show()
    app.processEvents()
    d = open_drawing(DXF)
    win.drawing = d
    win.view.load(d)
    win.view.fit_all()
    app.processEvents()
    print(f"loaded {DXF}: {len(d.polylines)} polylines, unit_scale={d.unit_scale}")
    print(f"view zoom (px per drawing unit) = {win.view.transform().m11():.4f}")

    win.a_draw.setChecked(True)          # Draw Room tool active
    win.view.snap_enabled = True

    ok = True
    for name, probe, expected, modes in CASES:
        for k, v in win.view.snap_modes.items():
            win.view.snap_modes[k] = (k == "nearest" and modes.get("nearest", False)) \
                or (k != "nearest")
        win.view._snap(QPointF(*probe))
        r = win.view._last_snap
        got = (round(r.x, 3), round(r.y, 3))
        hit = (r.kind == name and
               abs(r.x - expected[0]) < 1e-6 and abs(r.y - expected[1]) < 1e-6)
        ok &= hit
        print(f"{name:13s} probe={probe} -> kind={r.kind:13s} "
              f"point={got} expected={expected} {'OK' if hit else 'FAIL'}")
        path = os.path.join(OUT, f"{name}.png")
        win.view.viewport().grab().save(path)
        print("  screenshot:", path)

    win.view.snap_enabled = False
    win.view.clear_snap_marker()
    print("RESULT:", "ALL OK" if ok else "FAILURES")

    # --- light-background check: the same marker must stay readable ---
    from PySide6.QtGui import QBrush, QColor
    from PySide6.QtWidgets import QGraphicsPathItem
    win.view.setBackgroundBrush(QBrush(QColor(248, 248, 248)))
    for it in win.view.scene().items():
        if isinstance(it, QGraphicsPathItem) and it.zValue() < 10:
            pen = it.pen()
            pen.setColor(QColor(40, 40, 40))
            it.setPen(pen)
    win.view.snap_enabled = True
    for k in win.view.snap_modes:
        win.view.snap_modes[k] = (k != "nearest")
    win.view._snap(QPointF(2540, 2040))
    win.view.viewport().grab().save(os.path.join(OUT, "light_background.png"))
    print("light-background screenshot:", os.path.join(OUT, "light_background.png"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
