import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from duct_design.routing.cad_package import build_routed_cad_package
from duct_design.routing.qt_preview import RoutedDuctPreviewWidget
from duct_design.routing.project_adapter import ProjectRoutingResult, RoutedNetwork
from duct_design.routing.spatial_router import RoutedSegment
from integration.project_cad_export import (
    DuctNetworkExportSnapshot, DuctNodeSnapshot, DuctSegmentSnapshot,
)


def _package():
    network = DuctNetworkExportSnapshot(
        network_id="SUP-1",
        network_type="SUPPLY",
        source_node_id="SRC",
        nodes=(
            DuctNodeSnapshot("SRC", "SOURCE"),
            DuctNodeSnapshot("J", "JUNCTION"),
            DuctNodeSnapshot("T1", "TERMINAL"),
            DuctNodeSnapshot("T2", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot("MAIN", "SRC", "J", 10.0, 900.0, 18.0, 10.0),
            DuctSegmentSnapshot("B1", "J", "T1", 8.0, 400.0, 12.0, 8.0),
            DuctSegmentSnapshot("B2", "J", "T2", 8.0, 500.0, 14.0, 8.0),
        ),
    )
    routed = ProjectRoutingResult((
        RoutedNetwork("SUP-1", "SUPPLY", (
            RoutedSegment("MAIN", ((0.0, 5.0), (4.0, 5.0)), 4.0, 0, 18.0 * 0.0254),
            RoutedSegment("B1", ((4.0, 5.0), (4.0, 0.0), (10.0, 0.0)), 11.0, 1, 12.0 * 0.0254),
            RoutedSegment("B2", ((4.0, 5.0), (4.0, 10.0), (10.0, 10.0)), 11.0, 1, 14.0 * 0.0254),
        ), ()),
    ))
    return build_routed_cad_package(routed, (network,))


def test_qt_preview_renders_generated_geometry_and_fitting_schedule():
    app = QApplication.instance() or QApplication([])
    package = _package()
    widget = RoutedDuctPreviewWidget()
    widget.set_package(package)
    assert len(widget.scene.items()) == sum(
        entity.geometry_kind != "TEXT" for entity in package.geometry.entities
    )
    assert widget.schedule.rowCount() == len(package.fitting_schedule)
    assert widget.schedule.columnCount() == 14
    if package.fitting_schedule:
        assert widget.schedule.item(0, 6).text() == "NOT_RUN"
        assert "has not been run" in widget.schedule.item(0, 13).text().lower()
    assert "read-only plan preview" in widget.status.text().lower()
    widget.close()
    app.processEvents()
