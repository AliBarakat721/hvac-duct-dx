import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from duct_design.routing.cad_package import build_routed_cad_package
from duct_design.routing.qt_preview import RoutedDuctPreviewWidget
from test_routed_cad_package import _network, _result


def test_qt_preview_renders_generated_geometry_and_fitting_schedule():
    app = QApplication.instance() or QApplication([])
    package = build_routed_cad_package(_result(), (_network(),))
    widget = RoutedDuctPreviewWidget()
    widget.set_package(package)
    assert len(widget.scene.items()) == len(package.geometry.entities)
    assert widget.schedule.rowCount() == len(package.fitting_schedule)
    assert "read-only plan preview" in widget.status.text().lower()
    widget.close()
    app.processEvents()
