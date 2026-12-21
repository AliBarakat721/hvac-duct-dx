"""Read-only Qt preview for generated spatial duct CAD packages."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QGraphicsScene,
    QGraphicsView,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from duct_design.routing.cad_package import (
    P6_CLEARANCE_ENVELOPE_LAYER,
    P6_CLEARANCE_HOLE_LAYER,
    P6_CLEARANCE_OBSTACLE_LAYER,
    RETURN_OUTLINE_LAYER,
    SUPPLY_OUTLINE_LAYER,
    RoutedCadPackage,
)


class RoutedDuctPreviewWidget(QWidget):
    """Display plan-view duct envelopes/centerlines and the preliminary fitting schedule.

    This component is deliberately read-only. It does not move verified anchors,
    edit route waypoints, or approve a manually altered route.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._package: RoutedCadPackage | None = None
        self.scene = QGraphicsScene(self)
        self.view = QGraphicsView(self.scene, self)
        self.view.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.view.setMinimumHeight(280)
        self.status = QLabel("No routed duct package loaded.")
        self.status.setWordWrap(True)
        self.schedule = QTableWidget(0, 14, self)
        self.schedule.setHorizontalHeaderLabels((
            "Fitting ID", "Type", "Node", "Connected segments",
            "Inlet segment", "Outlet segment", "Branch segment", "Location (m)",
            "Topology status", "Resolver status", "ASHRAE key", "K",
            "ΔP (Pa)", "Engineering explanation",
        ))
        self.schedule.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.schedule.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.schedule.setAlternatingRowColors(True)
        self.schedule.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.schedule.horizontalHeader().setStretchLastSection(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.status)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.schedule)

    def clear_package(self) -> None:
        """Clear the old drawing when its source snapshot changes or routing fails."""
        self._package = None
        self.scene.clear()
        self.schedule.setRowCount(0)
        self.status.setText("No routed duct package loaded.")

    def set_package(self, package: RoutedCadPackage) -> None:
        if not isinstance(package, RoutedCadPackage):
            raise TypeError("package must be a RoutedCadPackage.")
        self._package = package
        self.scene.clear()
        for entity in package.geometry.entities:
            if entity.geometry_kind == "TEXT":
                continue
            path = QPainterPath()
            first_x, first_y = entity.points_m[0]
            path.moveTo(first_x, -first_y)
            for x, y in entity.points_m[1:]:
                path.lineTo(x, -y)
            if entity.closed:
                path.closeSubpath()
            if entity.layer == P6_CLEARANCE_OBSTACLE_LAYER:
                pen = QPen(QColor("#c0392b"), 0.02, Qt.PenStyle.DashLine)
                brush = QBrush(QColor(192, 57, 43, 28))
            elif entity.layer == P6_CLEARANCE_HOLE_LAYER:
                pen = QPen(QColor("#c0392b"), 0.015, Qt.PenStyle.DotLine)
                brush = QBrush(Qt.BrushStyle.NoBrush)
            elif entity.layer == P6_CLEARANCE_ENVELOPE_LAYER:
                pen = QPen(QColor("#d39e00"), 0.015, Qt.PenStyle.DashLine)
                brush = QBrush(Qt.BrushStyle.NoBrush)
            elif entity.layer == SUPPLY_OUTLINE_LAYER:
                pen = QPen(QColor("#238b57"), 0.015)
                brush = QBrush(QColor(35, 139, 87, 45))
            elif entity.layer == RETURN_OUTLINE_LAYER:
                pen = QPen(QColor("#2774b8"), 0.015)
                brush = QBrush(QColor(39, 116, 184, 45))
            elif "SUPPLY" in entity.layer:
                pen = QPen(QColor("#16834a"), 0.025)
                brush = QBrush(Qt.BrushStyle.NoBrush)
            else:
                pen = QPen(QColor("#2166ac"), 0.025)
                brush = QBrush(Qt.BrushStyle.NoBrush)
            self.scene.addPath(path, pen, brush)
        resolutions = {item.fitting_id: item for item in package.fitting_resolutions}
        self.schedule.setRowCount(len(package.fitting_schedule))
        for row, fitting in enumerate(package.fitting_schedule):
            resolution = resolutions.get(fitting.fitting_id)
            values = (
                fitting.fitting_id,
                fitting.fitting_type,
                fitting.node_id or "—",
                ", ".join(fitting.connected_segment_ids),
                fitting.inlet_segment_id or "—",
                fitting.outlet_segment_id or "—",
                fitting.branch_segment_id or "—",
                f"({fitting.location_m[0]:.3f}, {fitting.location_m[1]:.3f})",
                fitting.status,
                resolution.status if resolution else "NOT_RUN",
                (resolution.ashrae_key or "—") if resolution else "—",
                f"{resolution.coefficient_k:.5g}" if resolution and resolution.coefficient_k is not None else "—",
                f"{resolution.pressure_loss_pa:.4f}" if resolution and resolution.pressure_loss_pa is not None else "—",
                resolution.message if resolution else "ASHRAE fitting resolution has not been run.",
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column == 13:
                    cell.setToolTip(str(value))
                self.schedule.setItem(row, column, cell)
        self.schedule.resizeRowsToContents()
        bounds = self.scene.itemsBoundingRect()
        if not bounds.isNull():
            self.scene.setSceneRect(bounds.adjusted(-0.5, -0.5, 0.5, 0.5))
            self.view.fitInView(self.scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        resolved = sum(item.fitting_input is not None for item in package.fitting_resolutions)
        self.status.setText(
            f"PRELIMINARY - NOT FOR CONSTRUCTION. Read-only plan preview with "
            f"duct width/clearance envelopes and registered obstacles: "
            f"{len(package.geometry.entities)} CAD entities; "
            f"{len(package.fitting_schedule)} fitting schedule entries; "
            f"{resolved}/{len(package.fitting_schedule)} fitting loss result(s) resolved. "
            "ASHRAE coefficients remain provisional; this view is not fabrication approval."
        )


__all__ = ["RoutedDuctPreviewWidget"]
