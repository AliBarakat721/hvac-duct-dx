"""Regression tests for responsive, cancellable CAD scene population."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from CADViewer_Enhanced_Final.core import Drawing, Layer, Polyline, Text
from CADViewer_Enhanced_Final.main import CadView, prepare_render_data


def _drawing(count, layer="WALL"):
    drawing = Drawing(unit_scale=1.0)
    drawing.layers = {
        "WALL": Layer("WALL", (240, 240, 240), True),
        "HIDDEN": Layer("HIDDEN", (120, 120, 120), False),
    }
    drawing.polylines = [
        Polyline(layer, (240, 240, 240), [(i * 10.0, 0.0), (i * 10.0, 8.0)])
        for i in range(count)
    ]
    drawing.polylines.append(
        Polyline("HIDDEN", (120, 120, 120), [(0.0, 20.0), (10.0, 20.0)])
    )
    drawing.texts = [Text("WALL", (255, 255, 0), "A1", 0.0, 0.0, 2.5)]
    return drawing


def _wait_until_rendered(app, view, timeout_ms=5000):
    loop = QEventLoop()
    deadline = QTimer()
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)
    poll = QTimer()
    poll.setInterval(5)

    def check():
        if not view._rendering:
            loop.quit()

    poll.timeout.connect(check)
    poll.start()
    deadline.start(timeout_ms)
    if view._rendering:
        loop.exec()
    poll.stop()
    deadline.stop()
    app.processEvents()
    assert not view._rendering, "incremental rendering did not finish before timeout"


def test_incremental_render_preserves_layers_text_and_cancels_stale_batches():
    app = QApplication.instance() or QApplication([])
    view = CadView(lambda *_: None, lambda: None)
    view.resize(800, 600)
    view.show()
    app.processEvents()

    first = _drawing(150)
    first_prepared = prepare_render_data(first)
    view.load_incremental(first, first_prepared, chunk_size=16)
    assert view._rendering
    assert view._render_index == 16

    second = _drawing(3)
    second_prepared = prepare_render_data(second)
    completed = []
    view.load_incremental(
        second, second_prepared, chunk_size=2,
        on_finished=lambda: completed.append("second"),
    )
    _wait_until_rendered(app, view)

    assert completed == ["second"]
    assert not view._rendering
    assert set(view.layer_items) == {"WALL", "HIDDEN"}
    assert len(view.layer_items["WALL"]) == 4  # 3 grouped polylines + one text item
    assert len(view.layer_items["HIDDEN"]) == 1
    assert all(not item.isVisible() for item in view.layer_items["HIDDEN"])
    assert len(view.scene().items()) == 5
    view.close()
