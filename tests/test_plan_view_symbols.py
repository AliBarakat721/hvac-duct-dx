"""Offscreen regression coverage for symbols rendered by Room Designer's PlanView."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from room_designer import DiffuserPlacement, PlanView, ReturnPlacement, Room, Wall


def test_plan_view_grab_with_supply_and_return_symbols(tmp_path):
    app = QApplication.instance() or QApplication([])
    room = Room(
        name="Symbol Preview",
        walls=[Wall(8.0, 0.0), Wall(6.0, 90.0),
               Wall(8.0, 180.0), Wall(6.0, 270.0)],
        diffusers=[DiffuserPlacement("D1", 4.0, 3.0, pattern="3-way",
                                     blank_side_deg=180)],
        returns=[ReturnPlacement("R1", 2.0, 2.0, size_in=12)],
    )
    view = PlanView()
    view.resize(520, 500)
    view.zoom = 48.0
    view.pan = QPointF(100.0, 360.0)
    view.set_room(room)
    view.show()
    app.processEvents()

    image = view.grab().toImage()
    assert not image.isNull()
    assert image.width() == 520
    assert image.height() == 500
    colors = {}
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            key = (color.red(), color.green(), color.blue())
            if key in {(255, 255, 0), (0, 255, 0), (255, 176, 176),
                       QColor("#ef4444").getRgb()[:3]}:
                colors[key] = colors.get(key, 0) + 1
    assert colors.get((255, 255, 0), 0) > 0  # supply diffuser geometry
    assert colors.get((0, 255, 0), 0) > 0    # supply arrows
    assert colors.get((255, 176, 176), 0) > 0  # return grille geometry
    assert colors.get(QColor("#ef4444").getRgb()[:3], 0) > 0  # blank-side marker
    assert image.save(str(tmp_path / "plan_view_symbols.png"))
    view.close()
