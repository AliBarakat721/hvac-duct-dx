import csv
import math
import sys
from collections import Counter

import numpy as np

from PySide6.QtCore import QEvent, QPointF, QRectF, QThread, QTimer, Qt, Signal
from PySide6.QtGui import (QAction, QBrush, QColor, QFont, QKeySequence, QPainter,
                           QPainterPath, QPen, QPolygonF, QTransform)
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QDockWidget,
                               QAbstractItemView, QDoubleSpinBox, QFileDialog, QFormLayout, QGraphicsItem,
                               QGraphicsEllipseItem, QGraphicsPathItem, QGraphicsRectItem, QColorDialog, QGraphicsScene,
                               QGraphicsSimpleTextItem, QGraphicsView, QHeaderView, QStyleOptionGraphicsItem,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
                               QMenu, QMessageBox, QPushButton, QComboBox, QStyle, QTableWidget,
                               QTableWidgetItem, QToolBar, QVBoxLayout, QWidget)

from shapely.geometry import Polygon
from shapely.validation import explain_validity

try:
    from . import rooms as roomtools
    from .ensemble_detector import EnsembleDetector
    from .geometry_engine import (SnapIndex, apply_validation, compute_snap, iou,
                                  merge_polygons, orthogonal_point, polygon_to_ring,
                                  split_polygon, to_polygon, validate_room)
    from .core import Room
    from .readers import file_filter, open_drawing
except ImportError:  # pragma: no cover - direct-script compatibility
    import rooms as roomtools
    from ensemble_detector import EnsembleDetector
    from geometry_engine import (SnapIndex, apply_validation, compute_snap, iou,
                                 merge_polygons, orthogonal_point, polygon_to_ring,
                                 split_polygon, to_polygon, validate_room)
    from core import Room
    from readers import file_filter, open_drawing

# $INSUNITS=1 means inches; keep it explicit or 0.0254 m/unit is
# incorrectly rounded to centimetres by the previous three-unit selector.
UNITS = [("mm", 0.001), ("cm", 0.01), ("inch", 0.0254), ("ft", 0.3048), ("m", 1.0)]


class LodText(QGraphicsSimpleTextItem):
    """Hide text when it is smaller than 4 pixels to greatly speed up zooming and panning."""
    def paint(self, painter, option, widget=None):
        lod = QStyleOptionGraphicsItem.levelOfDetailFromTransform(painter.worldTransform())
        if self.font().pixelSize() * lod < 4:
            return
        super().paint(painter, option, widget)


def main_cluster_rect(pts, grid=128):
    """
    Return the bounds of the largest point cluster (the main drawing), ignoring
    distant outliers (such as a compass, stray point, or Xref) that shrink Zoom Extents.
    """
    mn, mx = pts.min(0), pts.max(0)
    span = np.maximum(mx - mn, 1e-9)
    ij = np.minimum(((pts - mn) / span * grid).astype(int), grid - 1)
    counts = np.zeros((grid, grid), dtype=np.int64)
    np.add.at(counts, (ij[:, 0], ij[:, 1]), 1)
    occ = counts > 0
    for _ in range(2):                       # Expand by two cells to connect nearby components
        e = occ.copy()
        e[1:] |= occ[:-1]; e[:-1] |= occ[1:]; e[:, 1:] |= occ[:, :-1]; e[:, :-1] |= occ[:, 1:]
        occ = e
    label = np.zeros((grid, grid), dtype=np.int32)
    best, best_n, cur = 0, -1, 0
    for sx in range(grid):
        for sy in range(grid):
            if occ[sx, sy] and not label[sx, sy]:
                cur += 1
                label[sx, sy] = cur
                stack, total = [(sx, sy)], 0
                while stack:
                    x, y = stack.pop()
                    total += counts[x, y]
                    for nx, ny in ((x+1, y), (x-1, y), (x, y+1), (x, y-1)):
                        if 0 <= nx < grid and 0 <= ny < grid and occ[nx, ny] and not label[nx, ny]:
                            label[nx, ny] = cur
                            stack.append((nx, ny))
                if total > best_n:
                    best, best_n = cur, total
    keep = label[ij[:, 0], ij[:, 1]] == best
    sel = pts[keep]
    a, b = sel.min(0), sel.max(0)
    return QRectF(a[0], a[1], max(b[0] - a[0], 1e-6), max(b[1] - a[1], 1e-6))


def build_snap_data(drawing):
    """Extract snap segments and build the :class:`SnapIndex` for ``drawing``.

    Returns ``(snap_segments, snap_index)`` where ``snap_segments`` is the
    ``(A, B)`` numpy endpoint pair used by extended-intersection snapping, or
    ``(None, None)`` when the drawing has no segments.

    This touches **no Qt objects** — only the plain ``Drawing`` dataclass — so
    it is safe to run on a worker thread.  Building the index is the expensive
    part of loading a large drawing (the sweep in ``SnapIndex`` is
    ``O(n log n)`` in the segment count), which is exactly why callers should
    run it off the GUI thread.
    """
    seg_a, seg_b = [], []
    for pl in drawing.polylines:
        pts = pl.points
        for k in range(len(pts) - 1):
            seg_a.append((pts[k][0], pts[k][1]))
            seg_b.append((pts[k + 1][0], pts[k + 1][1]))
        if getattr(pl, "closed", False) and len(pts) > 2:
            seg_a.append((pts[-1][0], pts[-1][1]))
            seg_b.append((pts[0][0], pts[0][1]))
    if not seg_a:
        return None, None
    snap_segments = (np.asarray(seg_a, dtype=float),
                     np.asarray(seg_b, dtype=float))
    pts = np.asarray(seg_a + seg_b, dtype=float)
    span = max(float(np.ptp(pts[:, 0])), float(np.ptp(pts[:, 1])), 1e-6)
    index = SnapIndex(list(zip(seg_a, seg_b)),
                      cell_size=max(span / 64.0, 1e-9))
    return snap_segments, index


def prepare_render_data(drawing, snap_data=None):
    """Build CAD painter paths off the GUI thread; return render descriptors."""
    if snap_data is None:
        snap_data = build_snap_data(drawing)

    tmp = {}
    for pl in drawing.polylines:
        tmp.setdefault(pl.layer, []).extend(pl.points)
    layer_pts = {key: np.asarray(points, dtype=float) for key, points in tmp.items()}
    layer_vis = {name: layer.visible for name, layer in drawing.layers.items()}

    arrays = [points for points in layer_pts.values() if len(points)]
    all_points = (np.concatenate(arrays) if arrays
                  else np.empty((0, 2), dtype=float))
    tile = 1.0
    if len(all_points):
        main_bounds = main_cluster_rect(all_points)
        tile = max(main_bounds.width(), main_bounds.height(), 1e-6) / 24.0
    snap_arr = None if snap_data[1] is not None else all_points
    visible_arrays = [layer_pts[name] for name, visible in layer_vis.items()
                      if visible and name in layer_pts and len(layer_pts[name])]
    fit_rect = (main_cluster_rect(np.concatenate(visible_arrays))
                if visible_arrays else None)

    paths = {}
    for pl in drawing.polylines:
        if len(pl.points) == 0:
            continue
        x0, y0 = pl.points[0]
        key = (pl.layer, pl.color, int(x0 // tile), int(y0 // tile))
        painter_path = paths.setdefault(key, QPainterPath())
        painter_path.moveTo(*pl.points[0])
        for point in pl.points[1:]:
            painter_path.lineTo(*point)
        if getattr(pl, "closed", False) and len(pl.points) > 2:
            painter_path.closeSubpath()

    path_items = [("path", layer, color, painter_path)
                  for (layer, color, _ix, _iy), painter_path in paths.items()]
    text_items = [("text", t.layer, t.text, t.height, t.color, t.rotation, t.x, t.y)
                  for t in drawing.texts]
    return {
        "snap_data": snap_data,
        "layer_pts": layer_pts,
        "layer_vis": layer_vis,
        "snap_arr": snap_arr,
        "fit_rect": fit_rect,
        "render_items": path_items + text_items,
    }

class Worker(QThread):
    """Runs a heavy function off the GUI thread so the window never freezes."""
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self):
        try:
            self.finished_ok.emit(self.fn())
        except Exception as ex:          # shown to the user by the GUI thread
            self.failed.emit(str(ex))


class EmptyState(QWidget):
    """Centered message and Open button shown before any file is opened."""
    def __init__(self, parent, on_open):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lbl = QLabel("Open a DXF or DWG file, or drop it here")
        lbl.setAlignment(Qt.AlignCenter)
        lbl.setStyleSheet("color:#aaa;font-size:16px;")
        btn = QPushButton("Open file…  (Ctrl+O)")
        btn.setStyleSheet("padding:10px 24px;font-size:14px;")
        btn.clicked.connect(on_open)
        lay.addWidget(lbl)
        lay.addWidget(btn, alignment=Qt.AlignCenter)
        self.adjustSize()


class VertexHandle(QGraphicsRectItem):
    """Draggable corner of the room being edited (always 10 px on screen)."""

    def __init__(self, view, idx, pos):
        super().__init__(-5, -5, 10, 10)
        self.view, self.idx, self._ready = view, idx, False
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemSendsGeometryChanges |
                      QGraphicsItem.ItemIgnoresTransformations)
        self.setBrush(QBrush(QColor(0, 220, 255)))
        pen = QPen(QColor(0, 0, 0))
        pen.setCosmetic(True)
        self.setPen(pen)
        self.setZValue(30)
        self.setCursor(Qt.SizeAllCursor)
        self.setPos(*pos)
        self._ready = True

    def itemChange(self, change, value):
        if self._ready:
            if change == QGraphicsItem.ItemPositionChange:   # snap to line ends while dragging
                x, y = self.view._snap(value)
                return QPointF(x, y)
            if change == QGraphicsItem.ItemPositionHasChanged:
                self.view._live_edit()
        return super().itemChange(change, value)

    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:                     # right-click = remove this corner
            self.view._remove_vertex(self.idx)
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        if e.button() == Qt.LeftButton:
            self.view._commit_edit()


class CadView(QGraphicsView):
    roomClicked = Signal(int)
    roomDrawn = Signal(list)
    magicClicked = Signal(float, float)
    drawProgress = Signal(list)      # corners (incl. cursor) while drawing
    drawInvalid = Signal(str)
    roomEdited = Signal(int, list)   # (room index, new corners)
    escapePressed = Signal()
    roomHovered = Signal(int)        # room index under the cursor (-1 = none)
    roomContextMenu = Signal(int, object)   # (room index, global position)

    def __init__(self, on_coords, on_open):
        super().__init__()
        self.on_coords = on_coords
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QBrush(QColor(30, 30, 34)))
        self.setRenderHint(QPainter.Antialiasing, False)   # Much faster for large drawings
        self.setOptimizationFlags(QGraphicsView.DontSavePainterState |
                                  QGraphicsView.DontAdjustForAntialiasing)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.BoundingRectViewportUpdate)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.scale(1, -1)   # CAD Y-axis points upward

        self.layer_items = {}
        self.layer_pts = {}
        self.layer_vis = {}
        self._lo, self._hi = 1e-9, 1e9
        self._panning, self._last = False, None
        self.room_items, self.room_labels, self.room_pts = [], [], []
        self.snap_arr = None
        self.snap_segments = None       # (N,2) arrays of segment endpoints for extended snap
        self.mode = "pan"
        self._draw_pts, self._rubber = [], None
        self._rect_start, self._rect_item = None, None
        self._cursor_scene = None
        self._last_hover = -1
        self._press, self._skip_release = None, False
        self.validator = None            # callable(points) -> error text or None
        self._handles, self._edit_idx, self.room_holes = [], -1, []
        self._magic_preview, self._seed_item = [], None
        self.snap_enabled = True
        self.ortho = False
        self.snap_tol_px = 12
        self.snap_index = None          # cached SnapIndex, rebuilt on load
        self.snap_priority = None       # None -> geometry_engine.SNAP_PRIORITY
        # Nearest is opt-in (as in AutoCAD): it can match almost any segment,
        # so it is off by default and never overrides Ortho / Shift locking.
        self.snap_modes = {"endpoint": True, "intersection": True,
                           "midpoint": True, "nearest": False}
        self._snap_marker, self._snap_label = None, None
        self._snap_halo = None
        self._last_snap = None
        self._edit_original = None
        self.empty = EmptyState(self.viewport(), on_open)
        self.empty.show()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.empty.move((self.viewport().width() - self.empty.width()) // 2,
                        (self.viewport().height() - self.empty.height()) // 2)

    # ---------- Load drawing ----------
    def _add_render_batch(self, generation, on_finished=None):
        if generation != self._render_generation:
            return
        stop = min(self._render_index + self._render_chunk_size, len(self._render_items))
        while self._render_index < stop:
            spec = self._render_items[self._render_index]
            self._render_index += 1
            if spec[0] == "path":
                _, layer, color, painter_path = spec
                item = QGraphicsPathItem(painter_path)
                pen = QPen(QColor(*color))
                pen.setCosmetic(True)
                item.setPen(pen)
            else:
                _, layer, text, height, color, rotation, x, y = spec
                item = LodText(text)
                font = QFont()
                font.setPixelSize(max(1, int(height * 10)))
                item.setFont(font)
                item.setBrush(QBrush(QColor(*color)))
                item.setScale(0.1)
                item.setTransform(item.transform().scale(1, -1))
                item.setRotation(-rotation)
                item.setPos(x, y)
            item.setVisible(self.layer_vis.get(layer, True))
            self.scene().addItem(item)
            self.layer_items.setdefault(layer, []).append(item)
        if self._render_index < len(self._render_items):
            QTimer.singleShot(0, lambda: self._add_render_batch(generation, on_finished))
            return
        for name, visible in self.layer_vis.items():
            self.set_layer_visible(name, visible)
        self._rendering = False
        self._render_items = []
        self.empty.hide()
        rect = self.scene().itemsBoundingRect()
        if not rect.isNull():
            self.scene().setSceneRect(rect.adjusted(
                -8 * rect.width(), -8 * rect.height(),
                8 * rect.width(), 8 * rect.height()))
            base = min(self.viewport().width() / max(rect.width(), 1e-9),
                       self.viewport().height() / max(rect.height(), 1e-9))
            self._lo, self._hi = base * 0.3, base * 100000
        if self._prepared_fit_rect is not None and not self._prepared_fit_rect.isNull():
            self._fit_rect(self._prepared_fit_rect)
        else:
            self.fit_all()
        if on_finished is not None:
            on_finished()

    def cancel_incremental_render(self):
        """Invalidate queued render callbacks, for example when the window closes."""
        self._render_generation = getattr(self, "_render_generation", 0) + 1
        self._render_items = []
        self._render_index = 0
        self._rendering = False

    def load_incremental(self, drawing, prepared, chunk_size=64, on_finished=None):
        """Populate the scene in short GUI-thread batches; stale loads are cancelled."""
        self._render_generation = getattr(self, "_render_generation", 0) + 1
        generation = self._render_generation
        self.scene().clear()
        self.empty.hide()
        self._magic_preview, self._seed_item = [], None
        self.layer_items = {name: [] for name in drawing.layers}
        self.room_items, self.room_labels, self.room_pts = [], [], []
        self._rubber, self._draw_pts = None, []
        self._rect_start, self._rect_item = None, None
        self._last_hover = -1
        self._handles, self._edit_idx, self.room_holes = [], -1, []
        self.layer_pts = prepared["layer_pts"]
        self.layer_vis = prepared["layer_vis"]
        self.snap_segments, self.snap_index = prepared["snap_data"]
        self.snap_arr = prepared["snap_arr"]
        self._prepared_fit_rect = prepared["fit_rect"]
        self._render_items = prepared["render_items"]
        self._render_index = 0
        self._render_chunk_size = max(1, int(chunk_size))
        self._rendering = True
        self._add_render_batch(generation, on_finished)
        return generation

    def load(self, drawing, snap_data=None):
        """Synchronous compatibility path for existing callers and small fixtures."""
        prepared = prepare_render_data(drawing, snap_data)
        self._render_generation = getattr(self, "_render_generation", 0) + 1
        self.scene().clear()
        self._magic_preview, self._seed_item = [], None
        self.layer_items = {name: [] for name in drawing.layers}
        self.room_items, self.room_labels, self.room_pts = [], [], []
        self._rubber, self._draw_pts = None, []
        self._rect_start, self._rect_item = None, None
        self._last_hover = -1
        self._handles, self._edit_idx, self.room_holes = [], -1, []
        self.layer_pts = prepared["layer_pts"]
        self.layer_vis = prepared["layer_vis"]
        self.snap_segments, self.snap_index = prepared["snap_data"]
        self.snap_arr = prepared["snap_arr"]
        self._prepared_fit_rect = prepared["fit_rect"]
        self._render_items = prepared["render_items"]
        self._render_index = 0
        self._rendering = True
        while self._render_index < len(self._render_items):
            spec = self._render_items[self._render_index]
            self._render_index += 1
            if spec[0] == "path":
                _, layer, color, painter_path = spec
                item = QGraphicsPathItem(painter_path)
                pen = QPen(QColor(*color))
                pen.setCosmetic(True)
                item.setPen(pen)
            else:
                _, layer, text, height, color, rotation, x, y = spec
                item = LodText(text)
                font = QFont()
                font.setPixelSize(max(1, int(height * 10)))
                item.setFont(font)
                item.setBrush(QBrush(QColor(*color)))
                item.setScale(0.1)
                item.setTransform(item.transform().scale(1, -1))
                item.setRotation(-rotation)
                item.setPos(x, y)
            self.scene().addItem(item)
            self.layer_items.setdefault(layer, []).append(item)
        for name, visible in self.layer_vis.items():
            self.set_layer_visible(name, visible)
        self._rendering = False
        self._render_items = []
        self.empty.hide()
        rect = self.scene().itemsBoundingRect()
        if not rect.isNull():
            self.scene().setSceneRect(rect.adjusted(
                -8 * rect.width(), -8 * rect.height(),
                8 * rect.width(), 8 * rect.height()))
            base = min(self.viewport().width() / max(rect.width(), 1e-9),
                       self.viewport().height() / max(rect.height(), 1e-9))
            self._lo, self._hi = base * 0.3, base * 100000
        if self._prepared_fit_rect is not None and not self._prepared_fit_rect.isNull():
            self._fit_rect(self._prepared_fit_rect)
        else:
            self.fit_all()

    def set_layer_visible(self, name, visible):
        self.layer_vis[name] = visible
        for it in self.layer_items.get(name, []):
            it.setVisible(visible)

    def _fit_rect(self, r):
        if r.isNull():
            return
        self.fitInView(r.adjusted(-r.width() * .04, -r.height() * .04,
                                  r.width() * .04, r.height() * .04), Qt.KeepAspectRatio)

    def fit(self, *_):
        """Zoom Extents: fit the main drawing (visible layers), excluding outliers."""
        arrays = [a for n, a in self.layer_pts.items() if self.layer_vis.get(n, True) and len(a)]
        if not arrays:
            return self.fit_all()
        self._fit_rect(main_cluster_rect(np.concatenate(arrays)))

    def fit_all(self, *_):
        """Zoom All: fit everything in the file, including distant objects."""
        self._fit_rect(self.scene().itemsBoundingRect())

    # ---------- Rooms ----------
    @staticmethod
    def _room_path(points, holes=()):
        path = QPainterPath()
        path.setFillRule(Qt.OddEvenFill)             # holes (columns) stay unfilled
        for ring in [points] + list(holes):
            path.addPolygon(QPolygonF([QPointF(x, y) for x, y in ring]))
            path.closeSubpath()
        return path

    @staticmethod
    def _clean_ring(points):
        out = []
        for p in points:
            q = (float(p[0]), float(p[1]))
            if not out or q != out[-1]:
                out.append(q)
        if len(out) > 1 and out[0] == out[-1]:
            out.pop()
        return out

    #: Rooms are bucketed into at most this many cells per axis, so a hover
    #: test only has to look at the handful of rooms under the cursor.
    ROOM_GRID = 64

    def _index_rooms(self):
        """Build the hover lookup: bounding-box grid plus cached room areas.

        ``mouseMoveEvent`` and ``mousePressEvent`` need the room under the
        cursor.  Scanning every room and recomputing its area on each event is
        O(rooms) per mouse move, which is visibly sluggish on a plan with
        thousands of rooms.  Rooms are small, so bucketing them by bounding box
        keeps each cell short and makes the hit test effectively O(1).
        """
        self._room_areas = [roomtools.area_perimeter(pts)[0] for pts in self.room_pts]
        self._room_grid = {}
        self._room_cell = 1.0
        self._room_x0 = self._room_y0 = 0.0
        if not self.room_pts:
            return
        xs = [p[0] for pts in self.room_pts for p in pts]
        ys = [p[1] for pts in self.room_pts for p in pts]
        x0, y0 = min(xs), min(ys)
        cell = max(max(xs) - x0, max(ys) - y0, 1e-9) / float(self.ROOM_GRID)
        self._room_cell, self._room_x0, self._room_y0 = cell, x0, y0
        for i, pts in enumerate(self.room_pts):
            rxs = [p[0] for p in pts]
            rys = [p[1] for p in pts]
            for cx in range(int((min(rxs) - x0) // cell),
                            int((max(rxs) - x0) // cell) + 1):
                for cy in range(int((min(rys) - y0) // cell),
                                int((max(rys) - y0) // cell) + 1):
                    self._room_grid.setdefault((cx, cy), []).append(i)

    def _room_at(self, x, y):
        """Index of the smallest room containing ``(x, y)``, or ``-1``.

        Smallest wins so that a room nested inside another is the one reported,
        matching the previous linear scan.
        """
        grid = getattr(self, "_room_grid", None)
        if not grid:
            return -1
        cell = self._room_cell
        key = (int((x - self._room_x0) // cell), int((y - self._room_y0) // cell))
        best, best_area = -1, None
        for i in grid.get(key, ()):
            if not roomtools.point_in_polygon(x, y, self.room_pts[i]):
                continue
            area = self._room_areas[i]
            if best_area is None or area < best_area:
                best, best_area = i, area
        return best

    def set_rooms(self, rooms, labels, colors=None):
        sc = self.scene()
        self.clear_handles()
        for it in self.room_items + self.room_labels:
            sc.removeItem(it)
        self.room_items, self.room_labels = [], []
        self.room_pts = [r.points for r in rooms]
        self.room_holes = [list(getattr(r, "holes", [])) for r in rooms]
        self._index_rooms()
        for i, (r, text) in enumerate(zip(rooms, labels)):
            # ``colors`` lets the caller override the fill for display only
            # (e.g. the area heat-map) without mutating the room's own colour.
            custom = colors[i] if colors is not None else getattr(r, "color", None)
            if custom:                                    # user-chosen / display colour
                fill, pen_c = QColor(*custom), QColor(*custom)
            else:
                hue = (i * 47) % 360
                fill = QColor.fromHsv(hue, 150, 255)
                pen_c = QColor.fromHsv(hue, 180, 255)
            fill.setAlpha(55)
            poly = QGraphicsPathItem(self._room_path(r.points, getattr(r, "holes", [])))
            pen = QPen(pen_c)
            pen.setCosmetic(True)
            poly.setBrush(QBrush(fill))
            poly.setPen(pen)
            poly.setZValue(-1)
            sc.addItem(poly)
            self.room_items.append(poly)

            lab = QGraphicsSimpleTextItem(text)
            lab.setFlag(QGraphicsItem.ItemIgnoresTransformations)
            lab.setBrush(QBrush(QColor(255, 255, 255)))
            lab.setZValue(10)
            br = lab.boundingRect()
            lab.setTransform(QTransform.fromTranslate(-br.width() / 2, -br.height() / 2))
            lab.setPos(*roomtools.centroid(r.points))
            sc.addItem(lab)
            self.room_labels.append(lab)

    # ---------- Magic Fill preview ----------
    def clear_magic_preview(self):
        """Remove the temporary candidate outline and seed marker."""
        for item in list(getattr(self, "_magic_preview", [])):
            if item is not None and item.scene() is not None:
                item.scene().removeItem(item)
        self._magic_preview = []
        seed = getattr(self, "_seed_item", None)
        if seed is not None and seed.scene() is not None:
            seed.scene().removeItem(seed)
        self._seed_item = None

    def show_magic_preview(self, points, holes=(), seed=None):
        """Draw a dashed candidate boundary plus a seed marker (non-destructive)."""
        self.clear_magic_preview()
        sc = self.scene()
        item = QGraphicsPathItem(self._room_path(points, list(holes or ())))
        pen = QPen(QColor(80, 220, 140))
        pen.setCosmetic(True)
        pen.setWidth(2)
        pen.setStyle(Qt.DashLine)
        item.setPen(pen)
        fill = QColor(80, 220, 140)
        fill.setAlpha(45)
        item.setBrush(QBrush(fill))
        item.setZValue(5)
        sc.addItem(item)
        self._magic_preview.append(item)
        if seed is not None:
            r = max(self._span_hint() * 0.006, 1e-6)
            marker = QGraphicsEllipseItem(seed[0] - r, seed[1] - r, 2 * r, 2 * r)
            mpen = QPen(QColor(255, 210, 90))
            mpen.setCosmetic(True)
            mpen.setWidth(2)
            marker.setPen(mpen)
            marker.setZValue(11)
            sc.addItem(marker)
            self._magic_preview.append(marker)
            self._seed_item = marker
        return item

    def _span_hint(self):
        rect = self.scene().itemsBoundingRect()
        return max(rect.width(), rect.height(), 1.0)

    def highlight_room(self, idx, center=True):
        for i, it in enumerate(self.room_items):
            pen = it.pen()
            pen.setWidth(3 if i == idx else 1)
            it.setPen(pen)
            c = it.brush().color()
            c.setAlpha(130 if i == idx else 55)
            it.setBrush(QBrush(c))
        if center and 0 <= idx < len(self.room_items):
            self.centerOn(self.room_items[idx].boundingRect().center())

    # ---------- Edit room vertices ----------
    def clear_handles(self):
        for h in self._handles:
            if h.scene() is not None:
                h.scene().removeItem(h)
        self._handles, self._edit_idx = [], -1
        self._edit_original = None

    def show_handles(self, idx):
        """Corner handles for room ``idx`` (only while the edit tool is active)."""
        self.clear_handles()
        if self.mode != "edit" or not (0 <= idx < len(self.room_pts)):
            return
        self._edit_idx = idx
        self._edit_original = list(self._clean_ring(self.room_pts[idx]))
        for i, p in enumerate(self._clean_ring(self.room_pts[idx])):
            h = VertexHandle(self, i, p)
            self.scene().addItem(h)
            self._handles.append(h)

    def _handle_points(self):
        return [(h.pos().x(), h.pos().y()) for h in self._handles]

    def _live_edit(self):
        i = self._edit_idx
        if 0 <= i < len(self.room_items) and self._handles:
            self.room_items[i].setPath(self._room_path(self._handle_points(), self.room_holes[i]))

    def _emit_edit(self, idx, pts):
        QTimer.singleShot(0, lambda: self.roomEdited.emit(idx, pts))

    def _commit_edit(self):
        i = self._edit_idx
        if i < 0 or not self._handles:
            return
        pts, old = self._handle_points(), self._clean_ring(self.room_pts[i])
        if len(old) == len(pts) and all(abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) < 1e-9
                                        for a, b in zip(old, pts)):
            return                                       # handle was only clicked, not moved
        self._emit_edit(i, pts)

    def _cancel_edit(self):
        """Discard in-progress vertex edits and restore the original outline."""
        idx = self._edit_idx
        original = self._edit_original
        if idx >= 0 and original:
            self._emit_edit(idx, list(original))
        self.clear_handles()

    def _confirm_edit(self):
        """Keep the current outline and stop editing its vertices."""
        self._commit_edit()
        self.clear_handles()

    def _remove_vertex(self, k):
        pts = self._handle_points()
        if len(pts) <= 3 or not (0 <= k < len(pts)):
            return
        del pts[k]
        self._emit_edit(self._edit_idx, pts)

    def _insert_vertex(self, sp):
        """Add a corner on the edge nearest to ``sp`` (scene point)."""
        pts = self._handle_points()
        n = len(pts)
        if n < 3:
            return False
        tol = 10 / max(abs(self.transform().m11()), 1e-9)
        best = None
        for i in range(n):
            a, b = pts[i], pts[(i + 1) % n]
            dx, dy = b[0] - a[0], b[1] - a[1]
            l2 = dx * dx + dy * dy
            if l2 <= 0:
                continue
            t = max(0.0, min(1.0, ((sp.x() - a[0]) * dx + (sp.y() - a[1]) * dy) / l2))
            q = (a[0] + t * dx, a[1] + t * dy)
            d = math.hypot(sp.x() - q[0], sp.y() - q[1])
            if d < tol and (best is None or d < best[0]):
                best = (d, i, q)
        if best is None:
            return False
        _d, i, q = best
        if min(math.dist(q, pts[i]), math.dist(q, pts[(i + 1) % n])) < tol * 0.5:
            return False                                 # too close to an existing corner
        pts.insert(i + 1, q)
        self._emit_edit(self._edit_idx, pts)
        return True

    # ---------- Modes (Pan / Draw / Magic / Edit) ----------
    def set_mode(self, mode):
        self.mode = mode
        self._cancel_draw()
        if mode != "edit":
            self.clear_handles()
        if mode in ("draw", "rect"):
            self.setDragMode(QGraphicsView.NoDrag)
            self.viewport().setCursor(Qt.CrossCursor)
        elif mode == "magic":
            self.setDragMode(QGraphicsView.NoDrag)
            self.viewport().setCursor(Qt.PointingHandCursor)
        else:                                            # pan / edit (edit can still pan)
            self.setDragMode(QGraphicsView.ScrollHandDrag)
            self.viewport().unsetCursor()
        if mode in ("draw", "rect", "edit"):
            self.setFocus()                              # so Enter / Esc / E reach the view

    def _snap(self, sp):
        """Snap to endpoints, intersections, midpoints or the nearest point.

        Uses the canonical :func:`geometry_engine.compute_snap` so the priority
        order (endpoint > intersection > midpoint > nearest) is identical
        everywhere.  Candidate lookup goes through the cached
        :class:`geometry_engine.SnapIndex`, so only the grid cells around the
        cursor are examined instead of every segment in the drawing.
        """
        if not self.snap_enabled:
            self._last_snap = None
            self._update_snap_marker(None)
            return (sp.x(), sp.y())
        tol = self.snap_tol_px / max(abs(self.transform().m11()), 1e-9)
        px, py = float(sp.x()), float(sp.y())
        modes = getattr(self, "snap_modes", None) or {}

        vertices, midpoints, intersections = [], [], []
        segments = []
        index = getattr(self, "snap_index", None)
        if index is not None:
            vertices, midpoints, intersections = index.query(px, py, tol)
            segments = index.segments_near(px, py, tol)
        else:
            # No index (e.g. a drawing loaded before this feature): fall back
            # to the vectorised vertex filter and a bounded segment scan.
            a = self.snap_arr
            if a is not None and len(a):
                dx = a[:, 0] - px
                dy = a[:, 1] - py
                d = dx * dx + dy * dy
                near = np.flatnonzero(d <= tol * tol)
                if len(near):
                    near = near[np.argsort(d[near])[:64]]
                    vertices = [(float(a[i, 0]), float(a[i, 1])) for i in near]
            segs = self.snap_segments
            if segs is not None:
                A, B = segs
                if len(A):
                    reach = tol * 4.0
                    mask = ((np.minimum(A[:, 0], B[:, 0]) - reach <= px) &
                            (np.maximum(A[:, 0], B[:, 0]) + reach >= px) &
                            (np.minimum(A[:, 1], B[:, 1]) - reach <= py) &
                            (np.maximum(A[:, 1], B[:, 1]) + reach >= py))
                    idx = np.flatnonzero(mask)[:400]
                    segments = [((float(A[i, 0]), float(A[i, 1])),
                                 (float(B[i, 0]), float(B[i, 1]))) for i in idx]

        # A segment that merely passes near the cursor also contributes its
        # midpoint; the index only returns midpoints whose cell is near, so
        # this stays cheap.
        room_vertices = [p for pts in self.room_pts for p in pts]
        result = compute_snap(
            px, py, tol,
            vertices=vertices,
            segments=segments,
            room_vertices=room_vertices,
            use_vertices=modes.get("endpoint", True),
            use_midpoints=modes.get("midpoint", True),
            use_intersections=modes.get("intersection", True),
            use_nearest=modes.get("nearest", True),
            priority=getattr(self, "snap_priority", None),
            intersections=intersections,
        )
        if result.kind == "none":
            # Fall back to the virtual intersection of nearby wall lines.
            hit = self._extended_intersection(sp, tol)
            if hit is not None:
                result = compute_snap(hit[0], hit[1], 1e-9, vertices=[hit])
                result.kind = "extended"
        self._last_snap = result
        self._update_snap_marker(result)
        return (result.x, result.y)

    # Marker geometry is expressed in device pixels and the item ignores the
    # view transform, so it stays the same size at every zoom level.
    SNAP_MARKER_PX = 9

    def _ensure_snap_marker(self):
        sc = self.scene()
        if self._snap_halo is None or self._snap_halo.scene() is None:
            halo = QGraphicsEllipseItem(-self.SNAP_MARKER_PX - 1,
                                        -self.SNAP_MARKER_PX - 1,
                                        2 * (self.SNAP_MARKER_PX + 1),
                                        2 * (self.SNAP_MARKER_PX + 1))
            halo.setFlag(QGraphicsItem.ItemIgnoresTransformations)
            pen = QPen(QColor(0, 0, 0, 200))
            pen.setWidth(4)
            halo.setPen(pen)
            halo.setBrush(QBrush(Qt.NoBrush))
            halo.setZValue(29)
            sc.addItem(halo)
            self._snap_halo = halo
        if self._snap_marker is None or self._snap_marker.scene() is None:
            marker = QGraphicsEllipseItem(-self.SNAP_MARKER_PX,
                                          -self.SNAP_MARKER_PX,
                                          2 * self.SNAP_MARKER_PX,
                                          2 * self.SNAP_MARKER_PX)
            marker.setFlag(QGraphicsItem.ItemIgnoresTransformations)
            pen = QPen(QColor(255, 210, 60))       # yellow, visible on dark+light
            pen.setWidth(2)
            marker.setPen(pen)
            marker.setBrush(QBrush(Qt.NoBrush))
            marker.setZValue(30)
            sc.addItem(marker)
            self._snap_marker = marker
        if self._snap_label is None or self._snap_label.scene() is None:
            label = QGraphicsSimpleTextItem()
            label.setFlag(QGraphicsItem.ItemIgnoresTransformations)
            label.setBrush(QBrush(QColor(255, 210, 60)))
            f = QFont()
            f.setPointSize(9)
            f.setBold(True)
            label.setFont(f)
            label.setZValue(31)
            sc.addItem(label)
            self._snap_label = label

    def _update_snap_marker(self, result):
        """Show a constant-size yellow marker and the snap type at the point."""
        if result is None or result.kind == "none":
            for item in (self._snap_marker, self._snap_label, self._snap_halo):
                if item is not None and item.scene() is not None:
                    item.scene().removeItem(item)
            self._snap_marker = self._snap_label = self._snap_halo = None
            return
        self._ensure_snap_marker()
        # Items ignore the view transform, so setPos anchors them to the exact
        # snapped scene coordinate while their size stays in device pixels.
        self._snap_halo.setPos(result.x, result.y)
        self._snap_marker.setPos(result.x, result.y)
        self._snap_label.setText(result.label)
        # Offset the label by a constant number of pixels.
        scale = max(abs(self.transform().m11()), 1e-9)
        off = (self.SNAP_MARKER_PX + 6) / scale
        self._snap_label.setPos(result.x + off, result.y + off)

    def clear_snap_marker(self):
        self._update_snap_marker(None)

    def _extended_intersection(self, sp, tol):
        """Intersection of the infinite extensions of two nearby segments.

        The previous suggestion iterated the vertex array in steps of two and
        treated consecutive vertices as a segment; that is wrong because
        ``snap_arr`` stores one point per row. Here real segments are used.
        """
        segs = self.snap_segments
        if segs is None:
            return None
        A, B = segs
        if len(A) == 0:
            return None
        p = np.array([sp.x(), sp.y()], dtype=float)
        ab = B - A
        len2 = np.einsum("ij,ij->i", ab, ab)
        ap = p - A
        # Distance to the *infinite* line through each segment (not to the
        # segment itself): cut walls are extended to their virtual crossing.
        cross = ab[:, 0] * ap[:, 1] - ab[:, 1] * ap[:, 0]
        dist = np.abs(cross) / np.maximum(np.sqrt(len2), 1e-18)
        near = np.flatnonzero(dist < tol * 4.0)
        if len(near) < 2:
            return None
        if len(near) > 16:                       # keep the closest few only
            near = near[np.argsort(dist[near])[:16]]
        best, best_d = None, tol
        for ii in range(len(near)):
            i = int(near[ii])
            di = B[i] - A[i]
            for jj in range(ii + 1, len(near)):
                j = int(near[jj])
                dj = B[j] - A[j]
                den = di[0] * dj[1] - di[1] * dj[0]
                # Reject (nearly) parallel lines: their intersection is unstable.
                if abs(den) < 1e-9 * (np.hypot(*di) * np.hypot(*dj) + 1e-18):
                    continue
                w = A[j] - A[i]
                tt = (w[0] * dj[1] - w[1] * dj[0]) / den
                inter = A[i] + tt * di
                dd = float(np.hypot(inter[0] - p[0], inter[1] - p[1]))
                if dd < best_d:
                    best_d, best = dd, (float(inter[0]), float(inter[1]))
        return best

    def _extend_wall(self):
        """Extend the current polyline from its last corner to the nearest wall
        in the direction of the cursor (AutoCAD-like Extend)."""
        if not self._draw_pts or self.snap_segments is None:
            return
        last = np.array(self._draw_pts[-1], dtype=float)
        if self._cursor_scene is not None:
            d = np.array([self._cursor_scene.x(), self._cursor_scene.y()]) - last
        elif len(self._draw_pts) >= 2:
            d = last - np.array(self._draw_pts[-2], dtype=float)
        else:
            return
        norm = float(np.linalg.norm(d))
        if norm < 1e-9:
            return
        d = d / norm
        A, B = self.snap_segments
        e = B - A
        den = d[0] * e[:, 1] - d[1] * e[:, 0]
        ok = np.abs(den) > 1e-12
        if not np.any(ok):
            return
        w = A - last
        safe = np.where(ok, den, 1.0)
        t = (w[:, 0] * e[:, 1] - w[:, 1] * e[:, 0]) / safe
        u = (w[:, 0] * d[1] - w[:, 1] * d[0]) / safe
        valid = ok & (t > 1e-9) & (u >= -1e-9) & (u <= 1.0 + 1e-9)
        if not np.any(valid):
            return
        k = int(np.argmin(np.where(valid, t, np.inf)))
        pt = last + t[k] * d
        self._draw_pts.append((float(pt[0]), float(pt[1])))
        self._update_rubber()

    # ---------- rectangle tool ----------
    def _clear_rect_preview(self):
        if self._rect_item is not None:
            if self._rect_item.scene() is not None:
                self._rect_item.scene().removeItem(self._rect_item)
            self._rect_item = None

    def _update_rect_preview(self, end):
        if self._rect_start is None:
            return
        x1, y1 = self._rect_start
        x2, y2 = end
        if self._rect_item is None:
            self._rect_item = QGraphicsPathItem()
            pen = QPen(QColor(255, 210, 60), 1, Qt.DashLine)
            pen.setCosmetic(True)
            self._rect_item.setPen(pen)
            self._rect_item.setZValue(20)
            self.scene().addItem(self._rect_item)
        path = QPainterPath()
        path.addRect(QRectF(min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1)))
        self._rect_item.setPath(path)

    def _point_for(self, sp, shift=False):
        """Next drawing point: an object snap wins, otherwise Ortho constrains.

        Object snap takes precedence (as in AutoCAD), so the yellow marker and
        the vertex that is actually created are always the same coordinate.
        When no candidate is within tolerance, Shift / Ortho locks the point to
        the horizontal or vertical axis through the previous corner.
        """
        snapped = self._snap(sp)
        kind = self._last_snap.kind if self._last_snap is not None else "none"
        # A "nearest" hit exists almost everywhere on a line, so it must not
        # defeat an explicit Ortho / Shift lock; real feature snaps still win.
        if kind not in ("none", "nearest"):
            return snapped
        if (shift or self.ortho) and self._draw_pts:
            self.clear_snap_marker()
            return orthogonal_point(self._draw_pts[-1], float(sp.x()), float(sp.y()))
        return snapped

    def _update_rubber(self, cursor=None):
        if self._rubber is None:
            self._rubber = QGraphicsPathItem()
            pen = QPen(QColor(255, 210, 60), 1, Qt.DashLine)
            pen.setCosmetic(True)
            self._rubber.setPen(pen)
            self._rubber.setZValue(20)
            self.scene().addItem(self._rubber)
        pts = self._draw_pts + ([cursor] if cursor else [])
        path = QPainterPath()
        if pts:
            path.moveTo(*pts[0])
            for p in pts[1:]:
                path.lineTo(*p)
        self._rubber.setPath(path)
        self.drawProgress.emit(list(pts))                # live area in the status bar

    def _cancel_draw(self):
        if self._rubber is not None:
            self.scene().removeItem(self._rubber)
        self._rubber, self._draw_pts = None, []
        self._clear_rect_preview()
        self._rect_start = None
        self.drawProgress.emit([])

    def _finish_draw(self):
        pts = list(self._draw_pts)
        if not pts:
            return
        err = ("A room needs at least 3 corners." if len(pts) < 3
               else (self.validator(pts) if self.validator else None))
        if err:                                          # keep the corners so the user can fix them
            QTimer.singleShot(0, lambda: self.drawInvalid.emit(err))
            return
        self._cancel_draw()
        self.roomDrawn.emit(pts)

    def _add_draw_point(self, sp, shift=False):
        if len(self._draw_pts) >= 3:                     # click near the start = auto-close
            fx, fy = self._draw_pts[0]
            tol = 12 / max(abs(self.transform().m11()), 1e-9)
            if math.hypot(sp.x() - fx, sp.y() - fy) < tol:
                return self._finish_draw()
        self._draw_pts.append(self._point_for(sp, shift))
        self._update_rubber()

    # ---------- Mouse and keyboard events ----------
    def wheelEvent(self, e):
        steps = e.angleDelta().y() / 120.0
        if steps == 0:
            return
        cur = abs(self.transform().m11())
        new = min(max(cur * 1.2 ** steps, self._lo), self._hi)
        f = new / cur if cur > 0 else 1.0
        self.scale(f, f)
        e.accept()

    def mousePressEvent(self, e):
        if e.button() == Qt.MiddleButton:          # Pan with the middle button (as in AutoCAD)
            self._panning, self._last = True, e.position().toPoint()
            self.viewport().setCursor(Qt.ClosedHandCursor)
            e.accept()
            return
        if self.mode == "rect" and e.button() == Qt.LeftButton:
            sp = self.mapToScene(e.position().toPoint())
            self._rect_start = self._snap(sp)
            self._update_rect_preview(self._rect_start)
            e.accept()
            return
        self._press = e.position().toPoint()
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MiddleButton:
            self.fit()
            return
        if self.mode == "draw":
            self._skip_release = True
            self._finish_draw()
        elif self.mode == "edit" and e.button() == Qt.LeftButton:
            self._skip_release = True
            self._insert_vertex(self.mapToScene(e.position().toPoint()))
        else:
            super().mouseDoubleClickEvent(e)

    def mouseReleaseEvent(self, e):
        if self._panning and e.button() == Qt.MiddleButton:
            self._panning = False
            if self.mode == "draw":
                self.viewport().setCursor(Qt.CrossCursor)
            elif self.mode == "magic":
                self.viewport().setCursor(Qt.PointingHandCursor)
            else:
                self.viewport().unsetCursor()
            return
        if self.mode == "rect" and e.button() == Qt.LeftButton and self._rect_start is not None:
            end = self._snap(self.mapToScene(e.position().toPoint()))
            x1, y1 = self._rect_start
            x2, y2 = end
            self._rect_start = None
            self._clear_rect_preview()
            if abs(x1 - x2) > 1e-9 and abs(y1 - y2) > 1e-9:
                self.roomDrawn.emit([(x1, y1), (x2, y1), (x2, y2), (x1, y2)])
            e.accept()
            return
        super().mouseReleaseEvent(e)
        if self._skip_release:
            self._skip_release = False
            return
        if e.button() != Qt.LeftButton or self._press is None:
            return
        if (e.position().toPoint() - self._press).manhattanLength() >= 4:
            return   # This was a pan drag, not a click
        if self.mode == "edit" and isinstance(self.itemAt(e.position().toPoint()), VertexHandle):
            return   # clicking a corner handle must not change which room is edited
        sp = self.mapToScene(e.position().toPoint())
        if self.mode == "draw":
            self._add_draw_point(sp, bool(e.modifiers() & Qt.ShiftModifier))
        elif self.mode == "magic":
            self.magicClicked.emit(sp.x(), sp.y())
        else:
            idx = self._room_at(sp.x(), sp.y())
            if idx >= 0:   # Choose the smallest area (if one room is inside another)
                self.roomClicked.emit(idx)

    def mouseMoveEvent(self, e):
        p = self.mapToScene(e.position().toPoint())
        self._cursor_scene = p
        self.on_coords(p.x(), p.y())
        if self._panning:
            d = e.position().toPoint() - self._last
            self._last = e.position().toPoint()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - d.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - d.y())
            return
        if self.mode == "rect" and self._rect_start is not None:
            self._update_rect_preview(self._snap(p))
            return
        if self.mode == "draw":
            # Evaluate the snap on every move so the yellow marker is visible
            # before the first click as well as between corners.
            pt = self._point_for(p, bool(e.modifiers() & Qt.ShiftModifier))
            if self._draw_pts:
                self._update_rubber(pt)
        elif self.mode == "pan" and self.room_pts:
            # Hover sync: tell the table which room is under the cursor.
            idx = self._room_at(p.x(), p.y())
            if idx != self._last_hover:
                self._last_hover = idx
                self.roomHovered.emit(idx)
        super().mouseMoveEvent(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:                     # Main cancels the tool and returns to Pan
            if self.mode == "edit" and self._handles:
                self._cancel_edit()                      # discard unfinished vertex edits
            self.escapePressed.emit()
            return
        if self.mode == "edit" and e.key() in (Qt.Key_Return, Qt.Key_Enter):
            return self._confirm_edit()
        if self.mode == "draw":
            if e.key() == Qt.Key_E:
                return self._extend_wall()
            if e.key() in (Qt.Key_Return, Qt.Key_Enter):
                return self._finish_draw()
            if e.key() == Qt.Key_Backspace and self._draw_pts:
                self._draw_pts.pop()
                return self._update_rubber()
        super().keyPressEvent(e)

    def contextMenuEvent(self, event):
        """Right-click on a room: rename / recolour / isolate / delete."""
        sp = self.mapToScene(event.pos())
        item = self.scene().itemAt(sp, self.transform())
        idx = -1
        for i, it in enumerate(self.room_items):
            if it is item:
                idx = i
                break
        if idx < 0:
            for i, it in enumerate(self.room_labels):
                if it is item:
                    idx = i
                    break
        if idx < 0:
            super().contextMenuEvent(event)
            return
        self.roomContextMenu.emit(idx, event.globalPos())
        event.accept()


class DetectDialog(QDialog):
    def __init__(self, drawing, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Detect rooms")
        self.setMinimumWidth(480)
        diagnostics = roomtools.drawing_diagnostics(drawing)
        counts = Counter(p.layer for p in drawing.polylines)
        keywords = ("wall", "walls", "m_wall", "mur", "wand", "جدار", "حائط",
                    "حوائط", "room", "space", "architect")
        guess = {name for name in counts
                 if name.lower() == "0"
                 or any(k in name.lower() for k in keywords)
                 or name.lower().startswith(("a-wall", "a-arch", "arch-"))}

        lay = QVBoxLayout(self)
        summary = (f"Geometry: {diagnostics['total_geometry']} entities · "
                   f"Text: {diagnostics['texts']} · "
                   f"Closed: {sum(v['closed'] for v in diagnostics['layers'].values())} · "
                   f"HATCH boundaries: {sum(v['hatch'] for v in diagnostics['layers'].values())}")
        info = QLabel(summary)
        info.setWordWrap(True)
        info.setStyleSheet("color:#9aa;font-size:11px;padding:4px;")
        lay.addWidget(info)
        lay.addWidget(QLabel("Select only layers containing room boundaries or wall outlines:"))
        self.list = QListWidget()
        for name, count in sorted(counts.items()):
            meta = diagnostics["layers"].get(name, {})
            suffix = f"({count} entities, {meta.get('closed', 0)} closed, {meta.get('hatch', 0)} HATCH)"
            it = QListWidgetItem(f"{name}   {suffix}")
            it.setData(Qt.UserRole, name)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if name in guess else Qt.Unchecked)
            self.list.addItem(it)
        lay.addWidget(self.list)

        form = QFormLayout()
        self.gap = QDoubleSpinBox()
        self.gap.setRange(0, 1e7)
        self.gap.setDecimals(3)
        self.gap.setSingleStep(0.1)
        self.gap.setToolTip("Maximum opening width in drawing units. Start at 0; increase only for known gaps.")
        self.min_area = QDoubleSpinBox()
        self.min_area.setRange(0, 1e6)
        self.min_area.setDecimals(2)
        self.min_area.setValue(1.0)
        self.min_area.setSuffix(" m²")
        form.addRow("Opening / gap width (drawing units):", self.gap)
        form.addRow("Minimum room area:", self.min_area)
        lay.addLayout(form)
        note = QLabel("Tip: Closed boundaries are tested first. If they are rejected, wall-line detection is attempted on the selected layers. Select architectural wall layers as well as space outlines; begin with Gap = 0.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#9aa;font-size:11px;")
        lay.addWidget(note)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def values(self):
        layers = {self.list.item(i).data(Qt.UserRole)
                  for i in range(self.list.count())
                  if self.list.item(i).checkState() == Qt.Checked}
        return layers, self.gap.value(), self.min_area.value()


class DetectPreviewDialog(QDialog):
    """Review detected rooms before they replace the current set.

    Existing rooms are never lost: nothing is applied until the user accepts.
    Each candidate can be toggled, and the diagnostics panel explains why some
    rooms are flagged.
    """

    def __init__(self, rooms, report, validation=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Detection preview")
        self.resize(720, 480)
        self._rooms = list(rooms)
        lay = QVBoxLayout(self)

        summary = (f"{len(rooms)} candidate rooms \u00b7 method: {report.get('method', 'n/a')}")
        if validation:
            summary += (f" \u00b7 valid {validation['counts'].get('valid', 0)}, "
                        f"warnings {validation['counts'].get('warning', 0)}, "
                        f"invalid {validation['counts'].get('invalid', 0)}")
        head = QLabel(summary)
        head.setStyleSheet("font-weight:600;padding:2px;")
        lay.addWidget(head)

        self.table = QTableWidget(len(rooms), 6)
        self.table.setHorizontalHeaderLabels(["Keep", "Name", "Area (m\u00b2)",
                                              "Perimeter (m)", "Confidence", "Status"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setToolTip(
            "Select row(s) to accept only those rooms. With no row selected, "
            "all rooms checked in Keep are accepted."
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for row, room in enumerate(rooms):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            check.setCheckState(Qt.Checked)
            self.table.setItem(row, 0, check)
            self.table.setItem(row, 1, QTableWidgetItem(room.name or room.uid))
            self.table.setItem(row, 2, QTableWidgetItem(f"{room.area_m2():.2f}"))
            self.table.setItem(row, 3, QTableWidgetItem(f"{room.perimeter_m():.2f}"))
            conf = "\u2014" if room.confidence is None else f"{room.confidence:.2f}"
            self.table.setItem(row, 4, QTableWidgetItem(conf))
            status = room.status + (f" ({'; '.join(room.warnings)})" if room.warnings else "")
            self.table.setItem(row, 5, QTableWidgetItem(status))
        lay.addWidget(self.table, 1)
        self.selection_hint = QLabel(
            "Select one or more room rows to accept only those rooms. "
            "If no row is selected, all checked Keep rooms are accepted."
        )
        self.selection_hint.setWordWrap(True)
        self.selection_hint.setStyleSheet("color:#9aa;font-size:11px;")
        lay.addWidget(self.selection_hint)

        details = []
        if validation and validation["issues"]:
            details.append("Diagnostics:")
            for item in validation["issues"][:200]:
                details.append(f"  [{item['severity']}] {item['room']}: {item['issue']}")
        rejected = report.get("rejected") or {}
        if rejected:
            details.append("\nRejected candidates:")
            for reason, count in rejected.items():
                details.append(f"  {reason}: {count}")
        if report.get("reason"):
            details.append(f"\nReason: {report['reason']}")
        box = QLabel("\n".join(details) or "No diagnostics.")
        box.setWordWrap(True)
        box.setStyleSheet("color:#9aa;font-size:11px;")
        box.setMaximumHeight(130)
        lay.addWidget(box)

        bb = QDialogButtonBox()
        self.accept_btn = bb.addButton("Accept selected", QDialogButtonBox.AcceptRole)
        bb.addButton("Cancel", QDialogButtonBox.RejectRole)
        # Connect the actual button click directly. Relying only on the
        # QDialogButtonBox.accepted signal has proved fragile for this
        # dynamically-created AcceptRole button in the embedded CAD workflow.
        # Keep the dialog open when every candidate has been unchecked.
        self.table.itemChanged.connect(self._update_accept_state)
        self.table.itemSelectionChanged.connect(self._update_accept_state)
        self.accept_btn.clicked.connect(self._accept_selected)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._update_accept_state()

    def _update_accept_state(self, *_args):
        """Enable acceptance only while at least one room is checked."""
        self.accept_btn.setEnabled(bool(self.accepted_rooms()))

    def _accept_selected(self):
        """Accept the checked candidates through an explicit button handler."""
        if not self.accepted_rooms():
            self._update_accept_state()
            return
        self.done(QDialog.Accepted)

    def accepted_rooms(self):
        """Return checked rooms, scoped to selected rows when present.

        Keep remains the per-room inclusion control. Selecting table rows narrows
        acceptance to that explicit subset; with no selected rows, all checked
        Keep candidates are accepted.
        """
        selected_rows = {
            index.row() for index in self.table.selectedIndexes()
        }
        out = []
        for row, room in enumerate(self._rooms):
            if selected_rows and row not in selected_rows:
                continue
            item = self.table.item(row, 0)
            if item is not None and item.checkState() == Qt.Checked:
                out.append(room)
        return out


class GapDialog(QDialog):
    """Inspect small wall gaps and preview a non-destructive repair."""

    def __init__(self, drawing, layers, gaps, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Gap detection and repair preview")
        self.resize(560, 420)
        self.drawing = drawing
        self.layers = layers
        self.gaps = list(gaps)
        self.preview_rooms = []

        lay = QVBoxLayout(self)
        head = QLabel(
            "Small openings between wall pieces are listed below. "
            "Choose a tolerance and preview the resulting rooms. "
            "Nothing is changed on the drawing until you accept.")
        head.setWordWrap(True)
        lay.addWidget(head)

        self.table = QTableWidget(len(self.gaps), 4)
        self.table.setHorizontalHeaderLabels(["#", "Width (m)", "Type", "Location"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        for i, g in enumerate(self.gaps):
            self.table.setItem(i, 0, QTableWidgetItem(str(i + 1)))
            self.table.setItem(i, 1, QTableWidgetItem(f"{g['width_m']:.3f}"))
            self.table.setItem(i, 2, QTableWidgetItem(g.get("kind", "")))
            mx, my = g.get("midpoint", (0, 0))
            self.table.setItem(i, 3, QTableWidgetItem(f"{mx:.1f}, {my:.1f}"))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        lay.addWidget(self.table, 1)

        row = QWidget()
        rl = QVBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        from PySide6.QtWidgets import QHBoxLayout
        hl = QHBoxLayout()
        hl.addWidget(QLabel("Gap tolerance (m):"))
        self.spin = QDoubleSpinBox()
        self.spin.setRange(0.0, 2.0)
        self.spin.setDecimals(2)
        self.spin.setSingleStep(0.1)
        self.spin.setValue(0.9)
        hl.addWidget(self.spin)
        btn_prev = QPushButton("Preview")
        btn_prev.clicked.connect(self.preview)
        hl.addWidget(btn_prev)
        hl.addStretch(1)
        rl.addLayout(hl)
        self.info = QLabel("No preview yet.")
        self.info.setWordWrap(True)
        rl.addWidget(self.info)
        lay.addWidget(row)

        self.buttons = QDialogButtonBox()
        self.accept_btn = self.buttons.addButton("Accept rooms", QDialogButtonBox.AcceptRole)
        self.accept_btn.setEnabled(False)
        self.buttons.addButton("Close", QDialogButtonBox.RejectRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)

    def preview(self):
        scale = float(getattr(self.drawing, "unit_scale", 1.0) or 1.0)
        gap_units = self.spin.value() / scale if scale > 0 else self.spin.value()
        try:
            res = roomtools.repair_preview(self.drawing, self.layers, gap_units, 1.0)
        except Exception as ex:                      # pragma: no cover - defensive
            self.info.setText(f"Preview failed: {ex}")
            return
        self.preview_rooms = res.get("rooms", [])
        rep = res.get("validation") or res.get("report") or {}
        n = len(self.preview_rooms)
        self.info.setText(
            f"{n} room(s) would be created at {self.spin.value():.2f} m tolerance. "
            f"Valid: {rep.get('valid', 0)} \u00b7 warnings: {rep.get('warning', 0)} "
            f"\u00b7 invalid: {rep.get('invalid', 0)}")
        self.accept_btn.setEnabled(n > 0)


class AreaLegend(QWidget):
    """Small gradient legend for the deterministic colour-by-area scale."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(64)
        self.lo = 0.0
        self.hi = 1.0
        self.setToolTip("Colour by area: red = smallest room, green = largest room.")

    def set_range(self, lo, hi):
        self.lo, self.hi = float(lo), float(hi)
        self.update()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w = self.width()
        bar = QRectF(10, 8, max(10, w - 20), 18)
        from PySide6.QtGui import QLinearGradient
        g = QLinearGradient(bar.topLeft(), bar.topRight())
        for frac in (0.0, 0.5, 1.0):
            g.setColorAt(frac, QColor.fromHsv(int(120 * frac), 200, 255))
        p.fillRect(bar, QBrush(g))
        p.setPen(QPen(QColor(90, 90, 90)))
        p.drawRect(bar)
        p.setPen(QPen(QColor(40, 40, 40)))
        f = QFont(self.font())
        f.setPointSizeF(max(7.0, f.pointSizeF() - 1))
        p.setFont(f)
        p.drawText(QRectF(10, 30, w - 20, 16), Qt.AlignLeft, f"small  {self.lo:.1f} m\u00b2")
        p.drawText(QRectF(10, 30, w - 20, 16), Qt.AlignRight, f"large  {self.hi:.1f} m\u00b2")
        p.end()


class Main(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CAD Viewer")
        self.resize(1300, 820)
        self.drawing = None
        self.rooms = []
        self._xy, self._live_area, self._live_perimeter = None, None, None
        self._labels_visible = True
        self._focus_idx = None
        self._sort_col, self._sort_asc = None, True
        self.magic_gap_m = 0.9
        self._last_detection = None
        self._undo_stack, self._redo_stack = [], []
        self._worker = None
        self._close_after_worker = False

        self.view = CadView(self._on_coords, self.open_dialog)
        self.view.validator = self._validate_points
        self.setCentralWidget(self.view)
        self.view.roomClicked.connect(self.select_room)
        self.view.roomDrawn.connect(self.add_manual_room)
        self.view.magicClicked.connect(self.add_magic_room)
        self.view.drawProgress.connect(self._on_progress)
        self.view.drawInvalid.connect(self._on_invalid)
        self.view.roomEdited.connect(self.edit_room)
        self.view.escapePressed.connect(self.escape)
        self.view.roomHovered.connect(self._on_view_hover)
        self.view.roomContextMenu.connect(self._room_context_menu)

        st = self.style()
        self.a_open = QAction(st.standardIcon(QStyle.SP_DialogOpenButton), "Open", self,
                              shortcut=QKeySequence.Open, triggered=self.open_dialog)
        self.a_fit = QAction(st.standardIcon(QStyle.SP_FileDialogContentsView), "Zoom Extents",
                             self, shortcut="Ctrl+E", triggered=self.view.fit)
        self.a_fit_all = QAction("Zoom All", self, shortcut="Ctrl+Shift+E",
                                 triggered=self.view.fit_all)
        self.a_detect = QAction(st.standardIcon(QStyle.SP_FileDialogDetailedView), "Detect Rooms",
                                self, shortcut="Ctrl+R", triggered=self.detect_rooms)
        self.a_draw = QAction(st.standardIcon(QStyle.SP_FileDialogNewFolder), "Draw Room", self,
                              checkable=True, toggled=self.toggle_draw)
        self.a_magic = QAction(st.standardIcon(QStyle.SP_FileDialogContentsView), "Magic Fill", self,
                               checkable=True, toggled=self.toggle_magic)
        self.a_magic.setToolTip("Click inside a closed room to extract and colour it.")
        self.a_del = QAction(st.standardIcon(QStyle.SP_TrashIcon), "Delete Room", self,
                             shortcut="Del", triggered=self.delete_room)
        self.a_csv = QAction(st.standardIcon(QStyle.SP_DialogSaveButton), "Export CSV", self,
                             triggered=self.export_csv)
        self.a_edit = QAction(st.standardIcon(QStyle.SP_FileDialogInfoView), "Edit Vertices", self,
                              checkable=True, toggled=self.toggle_edit)
        self.a_edit.setToolTip("Select a room, drag its corners. Double-click an edge to add a corner, "
                               "right-click a corner to remove it. Esc to leave.")
        self.a_merge = QAction(st.standardIcon(QStyle.SP_FileDialogListView), "Merge Rooms", self,
                               shortcut="Ctrl+M", triggered=self.merge_rooms)
        self.a_merge.setToolTip("Select two or more adjacent rooms in the table (Ctrl/Shift+click) and merge them.")
        self.a_color = QAction(st.standardIcon(QStyle.SP_DesktopIcon), "Room Color", self,
                               triggered=self.color_rooms)
        self.a_color_reset = QAction("Reset Room Color", self, triggered=self.reset_room_colors)
        self.a_toggle_labels = QAction("Labels", self, checkable=True)
        self.a_toggle_labels.setChecked(True)
        self.a_toggle_labels.setToolTip("Show or hide the room name / area labels on the plan.")
        self.a_toggle_labels.triggered.connect(self.toggle_labels)
        self.a_focus = QAction("Focus Room", self, checkable=True)
        self.a_focus.setToolTip("Dim the whole plan and highlight only the selected room.")
        self.a_focus.triggered.connect(self.toggle_focus)
        self.a_heatmap = QAction("Color by Area", self, checkable=True)
        self.a_heatmap.setToolTip("Colour rooms by size: small = red, medium = yellow, large = green.")
        self.a_heatmap.triggered.connect(lambda _=False: self.refresh_rooms())
        self.a_rect = QAction("Draw Rectangle", self, checkable=True)
        self.a_rect.setShortcut("R")
        self.a_rect.setToolTip("Drag between two opposite corners to create a rectangular room (R).")
        self.a_rect.toggled.connect(self.toggle_rect)
        self.a_snap = QAction("Snap", self, checkable=True)
        self.a_snap.setChecked(True)
        self.a_snap.setShortcut("F9")
        self.a_snap.setToolTip("Snap to endpoints, room vertices, midpoints and wall intersections (F9).")
        self.a_snap.triggered.connect(self.toggle_snap)
        # Individual object-snap modes.  They are sub-actions of the Snap
        # toggle so the existing button keeps working unchanged.
        self.snap_mode_actions = {}
        for key, label, tip in (
                ("endpoint", "Endpoint", "Snap to the start/end of every wall segment."),
                ("intersection", "Intersection", "Snap to true intersections of two segments."),
                ("midpoint", "Midpoint", "Snap to the exact midpoint of a segment."),
                ("nearest", "Nearest", "Snap to the perpendicular foot on a segment "
                                       "(clamped to the segment).")):
            act = QAction(label, self, checkable=True)
            act.setChecked(self.view.snap_modes.get(key, False))
            act.setToolTip(tip)
            act.triggered.connect(
                lambda checked, k=key: self.set_snap_mode(k, checked))
            self.snap_mode_actions[key] = act
        self.snap_priority_actions = {}
        self._snap_priority_menu = QMenu("Snap Priority", self)
        for key, label in (("endpoint", "Endpoint first"),
                           ("intersection", "Intersection first"),
                           ("midpoint", "Midpoint first"),
                           ("nearest", "Nearest first")):
            act = QAction(label, self, checkable=True)
            act.triggered.connect(
                lambda _=False, k=key: self.set_snap_priority(k))
            self.snap_priority_actions[key] = act
            self._snap_priority_menu.addAction(act)
        self._sync_snap_priority_actions()
        self.a_ortho = QAction("Ortho", self, checkable=True)
        self.a_ortho.setShortcut("F8")
        self.a_ortho.setToolTip("Constrain drawing to 90° horizontal/vertical segments (F8). "
                                "Shift constrains temporarily.")
        self.a_ortho.triggered.connect(self.toggle_ortho)
        self.a_undo = QAction("Undo", self, shortcut=QKeySequence.Undo,
                              triggered=self.undo)
        self.a_undo.setEnabled(False)
        self.a_redo = QAction("Redo", self, shortcut=QKeySequence.Redo,
                              triggered=self.redo)
        self.a_redo.setEnabled(False)
        self.a_split = QAction("Split Room", self, triggered=self.split_room)
        self.a_report = QAction("Validation Report", self, triggered=self.show_validation_report)
        self.a_gaps = QAction("Find Gaps / Repair...", self, triggered=self.find_gaps)
        self.a_gaps.setToolTip("List small wall openings and preview a safe, non-destructive repair.")

        tb = QToolBar("Main")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.addToolBar(tb)
        tb.addActions([self.a_open, self.a_fit])
        tb.addSeparator()
        tb.addActions([self.a_detect, self.a_draw, self.a_rect, self.a_magic, self.a_edit,
                       self.a_merge, self.a_color, self.a_del, self.a_csv])
        tb.addSeparator()
        tb.addWidget(QLabel(" Units: "))
        self.units = QComboBox()
        for n, _ in UNITS:
            self.units.addItem(n)
        self.units.currentIndexChanged.connect(self.change_units)
        tb.addWidget(self.units)

        # A second, short toolbar keeps the display controls visible instead of
        # letting them fall into the main toolbar's overflow menu.
        self.addToolBarBreak()
        tb2 = QToolBar("View", self)
        tb2.setMovable(False)
        tb2.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.addToolBar(tb2)
        tb2.addActions([self.a_toggle_labels, self.a_focus, self.a_heatmap])
        tb2.addSeparator()
        tb2.addActions([self.a_snap, self.a_ortho, self.a_undo, self.a_redo])
        tb2.addSeparator()
        tb2.addWidget(QLabel(" Magic gap (m): "))
        self.magic_gap_spin = QDoubleSpinBox()
        self.magic_gap_spin.setRange(0.0, 2.0)
        self.magic_gap_spin.setDecimals(2)
        self.magic_gap_spin.setSingleStep(0.1)
        self.magic_gap_spin.setValue(self.magic_gap_m)
        self.magic_gap_spin.setToolTip(
            "Widest door/opening Magic Fill may bridge, in metres. "
            "0 = only strictly closed walls. Values above 2 m are never applied automatically.")
        self.magic_gap_spin.valueChanged.connect(self._set_magic_gap)
        tb2.addWidget(self.magic_gap_spin)

        m = self.menuBar().addMenu("File")
        m.addActions([self.a_open, self.a_csv])
        m = self.menuBar().addMenu("View")
        m.addActions([self.a_fit, self.a_fit_all, self.a_toggle_labels, self.a_focus,
                      self.a_heatmap, self.a_snap, self.a_ortho, self.a_undo, self.a_redo])
        sm = m.addMenu("Object Snap")
        sm.addActions(list(self.snap_mode_actions.values()))
        sm.addSeparator()
        sm.addMenu(self._snap_priority_menu)
        m.addSeparator()
        m.addAction(self.a_report)
        m.addAction(self.a_gaps)
        m = self.menuBar().addMenu("Rooms")
        m.addActions([self.a_detect, self.a_draw, self.a_rect, self.a_magic, self.a_edit, self.a_merge,
                      self.a_split, self.a_color, self.a_color_reset, self.a_del])
        m.addSeparator()
        m.addAction(self.a_gaps)

        self.layer_list = QListWidget()
        self.layer_list.itemChanged.connect(
            lambda it: self.view.set_layer_visible(it.text(), it.checkState() == Qt.Checked))
        d1 = QDockWidget("Layers", self)
        d1.setWidget(self.layer_list)
        self.addDockWidget(Qt.RightDockWidgetArea, d1)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Name", "Area (m²)", "Perimeter (m)"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.ExtendedSelection)   # Ctrl/Shift for merge / colour
        self.table.setMouseTracking(True)                              # hover sync (table -> plan)
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.table.itemChanged.connect(self.rename_room)
        self.table.itemEntered.connect(self._on_table_hover)
        # Custom sorting: the built-in sort reorders visual rows and would break
        # every row -> room-index mapping (delete/merge/rename). Sorting the
        # model list keeps row index == room index.
        self.table.horizontalHeader().setSectionsClickable(True)
        self.table.horizontalHeader().setSortIndicatorShown(True)
        self.table.horizontalHeader().sectionClicked.connect(self._sort_by_column)
        self.table.viewport().installEventFilter(self)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search rooms by name…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._apply_filter)
        panel = QWidget()
        playout = QVBoxLayout(panel)
        playout.setContentsMargins(0, 0, 0, 0)
        playout.setSpacing(2)
        playout.addWidget(self.search)
        playout.addWidget(self.table)
        d2 = QDockWidget("Rooms", self)
        d2.setWidget(panel)
        self.addDockWidget(Qt.BottomDockWidgetArea, d2)

        self.legend = AreaLegend()
        self.legend_dock = QDockWidget("Area legend", self)
        self.legend_dock.setWidget(self.legend)
        self.legend_dock.setAllowedAreas(Qt.RightDockWidgetArea | Qt.LeftDockWidgetArea)
        self.addDockWidget(Qt.RightDockWidgetArea, self.legend_dock)
        self.legend_dock.hide()
        self.setAcceptDrops(True)

    # ---------- Open files ----------
    def open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open CAD file", "", file_filter())
        if path:
            self.open_file(path)

    def open_file(self, path):
        def load():
            drawing = open_drawing(path)
            snap_data = build_snap_data(drawing)
            prepared = prepare_render_data(drawing, snap_data)
            return drawing, prepared

        def apply(result):
            drawing, prepared = result
            self._apply_drawing(path, drawing, prepared)

        self._run_bg("Opening CAD drawing…", load, apply)

    def _apply_drawing(self, path, d, prepared=None, on_rendered=None,
                       incremental=True):
        """Apply drawing metadata and populate the scene safely.

        incremental=False preserves the synchronous adapter contract used by
        standalone callers and explicitly synchronous operations. Normal GUI
        imports use the incremental renderer and signal completion only after
        room refresh has finished.
        """
        self.drawing, self.rooms = d, []
        self.layer_list.blockSignals(True)
        self.layer_list.clear()
        for name, layer in sorted(d.layers.items()):
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if layer.visible else Qt.Unchecked)
            item.setForeground(QColor(*layer.color))
            self.layer_list.addItem(item)
        self.layer_list.blockSignals(False)
        idx = min(range(len(UNITS)), key=lambda i: abs(UNITS[i][1] - d.unit_scale))
        self.units.blockSignals(True)
        self.units.setCurrentIndex(idx)
        self.units.blockSignals(False)
        d.unit_scale = UNITS[idx][1]
        self.setWindowTitle(f"CAD Viewer — {path}")

        if not incremental:
            snap_data = prepared.get("snap_data") if isinstance(prepared, dict) else prepared
            self.view.load(d, snap_data)
            self.refresh_rooms()
            self.statusBar().showMessage(f"Loaded CAD drawing: {path}", 5000)
            if on_rendered is not None:
                on_rendered()
            return

        if prepared is None:
            prepared = prepare_render_data(d)

        def rendered():
            self.refresh_rooms()
            self.statusBar().showMessage(f"Loaded CAD drawing: {path}", 5000)
            if on_rendered is not None:
                on_rendered()

        self.statusBar().showMessage("Rendering CAD geometry…")
        self.view.load_incremental(d, prepared, on_finished=rendered)

    # ---------- Rooms ----------
    def _need_drawing(self):
        if self.drawing is None:
            QMessageBox.information(self, "No drawing", "Open a CAD file first.")
            return False
        return True

    def _run_bg(self, message, fn, on_done, on_error=None):
        """Run fn in a worker thread with a busy cursor; on_done(result) runs in the GUI thread."""
        if getattr(self, "_worker", None) is not None:
            self.statusBar().showMessage("Still working on the previous task...")
            return
        self.statusBar().showMessage(message)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        for act in (self.a_detect, self.a_open):
            act.setEnabled(False)
        w = Worker(fn, self)
        self._worker = w

        def cleanup():
            # QThread.finished is emitted just before the native thread has
            # completely returned. Join it here (the GUI receives this queued
            # callback after the signal) before dropping the last application
            # reference; otherwise closing the parent can destroy a still-
            # finishing QThread and crash the interpreter.
            w.wait()
            QApplication.restoreOverrideCursor()
            for act in (self.a_detect, self.a_open):
                act.setEnabled(True)
            if self._worker is w:
                self._worker = None

        # Result/error handlers run on the GUI thread, but cleanup is tied to
        # QThread.finished so closeEvent never mistakes an emitted result for
        # a fully stopped thread.
        # These handlers touch Qt widgets and viewer state.  The slots are
        # local Python callables (not QObject-bound methods), so make the
        # thread boundary explicit instead of relying on AutoConnection's
        # receiver-affinity inference for Python callables.
        w.finished_ok.connect(on_done, Qt.ConnectionType.QueuedConnection)
        w.failed.connect(
            lambda msg: (
                on_error(msg) if on_error is not None
                else QMessageBox.critical(self, "Error", msg)),
            Qt.ConnectionType.QueuedConnection,
        )
        w.finished.connect(cleanup, Qt.ConnectionType.QueuedConnection)
        w.finished.connect(w.deleteLater)
        w.start()

    def detect_rooms(self):
        """One click: the program inspects layers and geometry itself."""
        if not self._need_drawing():
            return
        drawing = self.drawing
        self._run_bg("Detecting rooms... (the window stays responsive)",
                     lambda: EnsembleDetector(drawing).detect(),
                     self._detect_done)

    def _detect_done(self, found):
        rep = roomtools.detect_rooms_auto.last_report
        if not found:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Information)
            box.setWindowTitle("Detect rooms")
            box.setDetailedText(
                "Layers:\n" + "\n".join(roomtools.layer_summary(self.drawing)) +
                f"\n\nRoom/space layers: {rep.get('room_layers')}\n{rep.get('room_layer_note', '')}")
            box.setText(
                "No rooms were detected automatically.\n\n"
                f"Layers analysed: {', '.join(rep.get('layers_used', [])) or 'none'}\n"
                f"Grid layers skipped: {', '.join(rep.get('grid_layers_skipped', [])) or 'none'}\n"
                f"Closed regions found: {rep.get('wall_candidates', 0)}\n"
                f"Reason: {rep.get('reason', 'No diagnostic reason available.')}\n"
                f"Rejected: {rep.get('rejected', {})}\n\n"
                "Check the layer names, drawing units, and whether wall endpoints touch. "
                "For a single room, Magic Fill can bridge a door opening.\n\n"
                "Click 'Show Details' and send that text to tune detection to your file.")
            box.exec()
            self.statusBar().showMessage("No rooms detected.")
            return
        validation = roomtools.detection_report(found, self.drawing.unit_scale)
        self._last_detection = {"rooms": found, "report": rep, "validation": validation}
        dialog = DetectPreviewDialog(found, rep, validation, self)
        if dialog.exec() != QDialog.Accepted:
            self.statusBar().showMessage("Detection cancelled \u2014 existing rooms kept.")
            return
        chosen = dialog.accepted_rooms()
        if not chosen:
            self.statusBar().showMessage("No rooms accepted \u2014 existing rooms kept.")
            return
        self.rooms = [r for r in self.rooms if r.manual] + chosen
        self.refresh_rooms()
        self.statusBar().showMessage(
            f"{len(chosen)} rooms accepted ({rep.get('method')}) · "
            f"total {sum(self._metrics(r)[0] for r in chosen):.1f} m²")

    def _exclusive(self, keep):
        for act in (self.a_draw, self.a_rect, self.a_magic, self.a_edit):
            if act is not keep and act.isChecked():
                act.blockSignals(True)
                act.setChecked(False)
                act.blockSignals(False)

    def _apply_mode(self):
        mode = ("draw" if self.a_draw.isChecked()
                else "rect" if self.a_rect.isChecked()
                else "magic" if self.a_magic.isChecked()
                else "edit" if self.a_edit.isChecked() else "pan")
        self.view.set_mode(mode)
        if mode == "edit":
            self.view.show_handles(self.table.currentRow())
        return mode

    # ---------- view helpers: labels / focus / heat-map ----------
    def toggle_labels(self, checked=True):
        self._labels_visible = bool(checked)
        for lab in self.view.room_labels:
            lab.setVisible(self._labels_visible)

    def toggle_snap(self, checked=True):
        self.view.snap_enabled = bool(checked)
        if not checked:
            self.view.clear_snap_marker()
        self.statusBar().showMessage("Snap " + ("on" if checked else "off"))

    def set_snap_mode(self, key, checked):
        """Enable/disable one object-snap mode (endpoint/intersection/…)."""
        if key not in self.view.snap_modes:
            return
        self.view.snap_modes[key] = bool(checked)
        act = self.snap_mode_actions.get(key)
        if act is not None and act.isChecked() != bool(checked):
            act.setChecked(bool(checked))
        # Re-evaluate at the current cursor so the marker updates at once.
        self.view.clear_snap_marker()

    def set_snap_priority(self, first):
        """Make one snap mode outrank the rest.

        The remaining modes keep their canonical relative order, so the
        resolver still behaves predictably; only ``first`` is promoted.
        """
        base = ["endpoint", "room", "intersection", "midpoint", "nearest",
                "extended"]
        if first not in base:
            return
        order = [first] + [k for k in base if k != first]
        self.view.snap_priority = {k: i for i, k in enumerate(order)}
        self._sync_snap_priority_actions()
        self.view.clear_snap_marker()

    def _sync_snap_priority_actions(self):
        prio = getattr(self.view, "snap_priority", None)
        first = None
        if prio:
            first = min(prio, key=prio.get)
        for key, act in self.snap_priority_actions.items():
            act.setChecked(key == first)

    def toggle_ortho(self, checked=True):
        self.view.ortho = bool(checked)
        self.statusBar().showMessage(
            "Orthogonal mode " + ("on (90°)" if checked else "off"))

    def toggle_focus(self, checked=True):
        if checked:
            rows = self._selected_rows()
            if not rows:
                self.statusBar().showMessage("Select a room from the table first.")
                self.a_focus.setChecked(False)
                self._focus_idx = None
                return
            self._focus_idx = rows[0]
            self._apply_focus()
        else:
            self._focus_idx = None
            self.view.setBackgroundBrush(QBrush(QColor(30, 30, 34)))
            self.refresh_rooms()

    def _apply_focus(self):
        if self._focus_idx is not None and not (0 <= self._focus_idx < len(self.rooms)):
            self._focus_idx = None                 # the focused room was deleted
        if self._focus_idx is None:
            self.view.setBackgroundBrush(QBrush(QColor(30, 30, 34)))
            for lab in self.view.room_labels:
                lab.setOpacity(1.0)
            row = self.table.currentRow()
            self.view.highlight_room(row if 0 <= row < len(self.rooms) else -1, center=False)
            return
        self.view.setBackgroundBrush(QBrush(QColor(15, 15, 18)))
        for i, item in enumerate(self.view.room_items):
            c = item.brush().color()
            c.setAlpha(150 if i == self._focus_idx else 10)
            item.setBrush(QBrush(c))
            pen = item.pen()
            pen.setColor(QColor(255, 255, 255) if i == self._focus_idx else QColor(50, 50, 50))
            item.setPen(pen)
        for i, lab in enumerate(self.view.room_labels):
            lab.setOpacity(1.0 if i == self._focus_idx else 0.25)
        if 0 <= self._focus_idx < len(self.rooms):
            self.statusBar().showMessage(f"Focusing on: {self.rooms[self._focus_idx].name}")

    def toggle_rect(self, on=True):
        if on:
            self._exclusive(self.a_rect)
        self._apply_mode()
        self.statusBar().showMessage(
            "Rectangle mode: drag between two opposite corners to create a room." if on else "")

    # ---------- table: sort / search / hover ----------
    def _sort_by_column(self, col):
        if not self.rooms:
            return
        if self._sort_col == col:
            self._sort_asc = not self._sort_asc
        else:
            self._sort_col, self._sort_asc = col, True
        keys = {0: lambda r: r.name.lower(),
                1: lambda r: self._metrics(r)[0],
                2: lambda r: self._metrics(r)[1]}
        key = keys.get(col)
        if key is None:
            return
        row = self.table.currentRow()
        current = self.rooms[row] if 0 <= row < len(self.rooms) else None
        focused = (self.rooms[self._focus_idx]
                   if self._focus_idx is not None and 0 <= self._focus_idx < len(self.rooms) else None)
        self.rooms.sort(key=key, reverse=not self._sort_asc)
        self.table.horizontalHeader().setSortIndicator(col, Qt.AscendingOrder if self._sort_asc else Qt.DescendingOrder)
        if focused is not None:
            self._focus_idx = next((i for i, r in enumerate(self.rooms) if r is focused), None)
        self.refresh_rooms()
        if current is not None:
            for i, r in enumerate(self.rooms):
                if r is current:
                    self.table.selectRow(i)
                    break

    def _apply_filter(self, *_):
        if not hasattr(self, "search"):
            return
        text = self.search.text().strip().lower()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            self.table.setRowHidden(row, bool(text) and text not in (item.text().lower() if item else ""))

    def _on_table_hover(self, item):
        if item is None:
            return
        row = item.row()
        if not (0 <= row < len(self.rooms)):
            return
        if self.a_focus.isChecked():
            self._focus_idx = row
            self._apply_focus()
        else:
            self.view.highlight_room(row, center=False)

    def eventFilter(self, obj, event):
        # Restore the selection highlight when the cursor leaves the table.
        if obj is self.table.viewport() and event.type() == QEvent.Leave:
            if self.a_focus.isChecked():
                self._apply_focus()
            else:
                row = self.table.currentRow()
                self.view.highlight_room(row if 0 <= row < len(self.rooms) else -1, center=False)
        return super().eventFilter(obj, event)

    def _on_view_hover(self, idx):
        if idx < 0 or not (0 <= idx < len(self.rooms)):
            return
        if idx == self.table.currentRow():
            return
        self.table.blockSignals(True)
        self.table.selectRow(idx)
        self.table.blockSignals(False)
        if self.a_focus.isChecked():
            self._focus_idx = idx
            self._apply_focus()
        else:
            self.view.highlight_room(idx, center=False)

    def _room_context_menu(self, idx, global_pos):
        """Context menu for a room row: rename, colour, polygon edit, merge,
        split, delete and focus.  Destructive entries ask for confirmation."""
        if not (0 <= idx < len(self.rooms)):
            return
        self.table.selectRow(idx)
        menu = QMenu(self)
        act_rename = menu.addAction("Rename Room")
        act_color = menu.addAction("Change Color")
        act_reset = menu.addAction("Reset Color")
        menu.addSeparator()
        act_edit = menu.addAction("Edit Polygon")
        act_edit.setCheckable(True)
        act_edit.setChecked(bool(self.a_edit.isChecked()))
        menu.addSeparator()
        act_merge = menu.addAction("Merge Rooms")
        act_merge.setEnabled(len(self.table.selectionModel().selectedRows()) >= 2
                             if self.table.selectionModel() else False)
        act_split = menu.addAction("Split Room")
        menu.addSeparator()
        act_focus = menu.addAction("Isolate Room")
        act_delete = menu.addAction("Delete Room")
        chosen = menu.exec(global_pos)
        if chosen is None:
            return
        if chosen == act_rename:
            it = self.table.item(idx, 0)
            if it is not None:
                self.table.editItem(it)
        elif chosen == act_color:
            self.color_rooms()
        elif chosen == act_reset:
            self.reset_room_colors()
        elif chosen == act_edit:
            if not self.a_edit.isChecked():
                self.a_edit.setChecked(True)
                self.toggle_edit(True)
            self.view.highlight_room(idx)
            self.statusBar().showMessage(
                "Edit Polygon: drag corners, double-click an edge to add, "
                "right-click a corner to remove, Enter to confirm, Esc to cancel.")
        elif chosen == act_merge:
            self.merge_rooms()
        elif chosen == act_split:
            self.split_room()
        elif chosen == act_focus:
            self._focus_idx = idx
            self.a_focus.setChecked(True)
            self._apply_focus()
        elif chosen == act_delete:
            self.delete_room()

    def toggle_magic(self, on):
        if on:
            self._exclusive(self.a_magic)
        self._apply_mode()
        if on and self.drawing is not None:
            # Build the topology once now; clicks afterwards are a cheap lookup.
            drawing, layers, gap = self.drawing, self._magic_layers(), self._magic_gap()
            self._run_bg("Building topology for Magic Fill...",
                         lambda: roomtools.prepare_magic(drawing, layers, gap),
                         lambda _n: self.statusBar().showMessage(
                             "Magic Fill ready: click inside any enclosed room."))
            return
        self.statusBar().showMessage("")

    def _magic_layers(self):
        """Visible layers minus fine tile/grid layers (ceiling grids), cached per drawing."""
        vis = {n for n, v in self.view.layer_vis.items() if v}
        key = (id(self.drawing), self.drawing.unit_scale)
        if getattr(self, "_grid_key", None) != key:
            self._grid_key = key
            self._grid_names = roomtools._grid_layers(
                self.drawing, {p.layer for p in self.drawing.polylines},
                self.drawing.unit_scale or 1.0, 1.0)
        return vis - self._grid_names

    def _set_magic_gap(self, value):
        self.magic_gap_m = float(value)
        if self.drawing is not None:
            self.statusBar().showMessage(
                f"Magic Fill gap tolerance: {self.magic_gap_m:.2f} m "
                f"({self.magic_gap_m / (self.drawing.unit_scale or 1.0):.1f} drawing units)")

    def _magic_gap(self):
        """Magic Fill opening tolerance in drawing units (UI value is in metres)."""
        gap_m = float(getattr(self, "magic_gap_m", 0.9))
        return max(0.0, gap_m) / (self.drawing.unit_scale or 1.0)

    def add_magic_room(self, x, y):
        if not self._need_drawing() or getattr(self, "_worker", None) is not None:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)   # only visible if layers changed (rebuild)
        try:
            room = roomtools.room_at_point(self.drawing, x, y, gap=self._magic_gap(),
                                           visible_layers=self._magic_layers())
        finally:
            QApplication.restoreOverrideCursor()
        if room is None:
            self.view.clear_magic_preview()
            gap_m = float(getattr(self, "magic_gap_m", 0.9))
            self.statusBar().showMessage(
                f"No closed room here (gap tolerance {gap_m:.2f} m). Check the walls form a "
                "closed loop, increase the tolerance for a door opening, or hide non-wall layers.")
            return
        scale = self.drawing.unit_scale or 1.0
        result = validate_room(room.points, room.holes, unit_scale=scale,
                               min_area_m2=0.25, max_area_m2=5000.0)
        self.view.show_magic_preview(room.points, room.holes, seed=(x, y))
        if result.status == "invalid":
            self.view.clear_magic_preview()
            QMessageBox.warning(
                self, "Magic Fill",
                "The selected region is not a valid room:\n\n" +
                "\n".join(result.errors or ["invalid geometry"]))
            return

        candidate = to_polygon(room.points, room.holes, scale)
        overlaps = []
        if candidate is not None:
            for other in self.rooms:
                other_poly = to_polygon(other.points, other.holes, scale)
                if other_poly is not None and iou(candidate, other_poly) >= 0.70:
                    overlaps.append(other.name or other.uid)

        info = [f"Perimeter: {room.perimeter_m():.2f} m", f"Status: {room.status}"]
        if room.confidence is not None:
            info.append(f"Confidence: {room.confidence:.2f}")
        if overlaps:
            info.append("Overlaps existing room(s): " + ", ".join(overlaps) +
                        "\nAccepting will create a duplicate.")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Magic Fill preview")
        box.setText(f"Candidate room: {room.area_m2():.2f} m\u00b2")
        box.setInformativeText("\n".join(info))
        accept = box.addButton("Accept", QMessageBox.AcceptRole)
        box.addButton("Cancel", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is not accept:
            self.view.clear_magic_preview()
            self.statusBar().showMessage("Magic Fill cancelled.")
            return
        room.name = f"Room {len(self.rooms) + 1}"
        self._push_undo()
        self.rooms.append(room)
        self.view.clear_magic_preview()
        self.refresh_rooms()
        self.table.selectRow(len(self.rooms) - 1)
        self.statusBar().showMessage(f"Room extracted: {self._metrics(room)[0]:.2f} m\u00b2")

    def toggle_draw(self, on):
        if on:
            self._exclusive(self.a_draw)
        self._apply_mode()
        self.statusBar().showMessage(
            "Draw room: click corners (snaps to line ends) · Shift = horizontal/vertical · "
            "click the first corner to close · Enter / double-click = finish · "
            "Backspace = undo · Esc = cancel" if on else "")

    def toggle_edit(self, on):
        if on:
            self._exclusive(self.a_edit)
        self._apply_mode()
        self.statusBar().showMessage(
            "Edit vertices: select a room, drag a corner · double-click an edge = add corner · "
            "right-click a corner = remove · Esc = done" if on else "")

    def escape(self):
        """Esc: drop the temporary lines, switch the active tool off, back to Pan."""
        self.view._cancel_draw()
        for act in (self.a_draw, self.a_rect, self.a_magic, self.a_edit):
            if act.isChecked():
                act.setChecked(False)          # toggled-handler returns the view to Pan
        self._apply_mode()
        self.statusBar().showMessage("")

    def keyPressEvent(self, e):                # Esc while the table/other widget has focus
        if e.key() == Qt.Key_Escape:
            self.escape()
            return
        super().keyPressEvent(e)

    # ---------- status bar: coordinates + live area ----------
    def _on_coords(self, x, y):
        self._xy = (x, y)
        self._show_status()

    def _on_progress(self, pts):
        s = (self.drawing.unit_scale if self.drawing else 0.001) or 1.0
        if len(pts) >= 3:
            area, perimeter = roomtools.area_perimeter(pts)
            self._live_area = area * s * s
            self._live_perimeter = perimeter * s
        else:
            self._live_area = self._live_perimeter = None
        self._show_status()

    def _show_status(self):
        parts = []
        if self._xy is not None:
            parts.append(f"X: {self._xy[0]:.3f}   Y: {self._xy[1]:.3f}")
        if self._live_area is not None:
            parts.append(f"Current area: {self._live_area:.2f} m\u00b2")
            parts.append(f"Perimeter: {self._live_perimeter:.2f} m")
        if parts:
            self.statusBar().showMessage("   |   ".join(parts))

    # ---------- validation ----------
    def _validate_points(self, pts):
        """None if the outline is a usable room, otherwise the reason it is not."""
        clean = []
        for p in pts:
            q = (float(p[0]), float(p[1]))
            if not clean or q != clean[-1]:
                clean.append(q)
        if len(clean) > 1 and clean[0] == clean[-1]:
            clean.pop()
        if len(clean) < 3:
            return "A room needs at least 3 distinct corners."
        poly = Polygon(clean)
        s = (self.drawing.unit_scale if self.drawing else 0.001) or 1.0
        if poly.convex_hull.area * s * s < 1e-4:       # all corners on one line
            return "The room has zero area (the corners are on one line)."
        if not poly.is_valid:                          # checked before area: a bow-tie nets to 0
            return f"The outline crosses itself ({explain_validity(poly)})."
        if poly.area * s * s < 1e-4:
            return "The room has zero area."
        return None

    def _on_invalid(self, msg):
        QMessageBox.warning(self, "Invalid room", msg + "\n\nFix the corners (Backspace removes "
                            "the last one) or press Esc to cancel.")

    # ---------- room management ----------
    def add_manual_room(self, pts):
        err = self._validate_points(pts)
        if err:
            QMessageBox.warning(self, "Invalid room", err)
            return
        scale = (self.drawing.unit_scale if self.drawing else 1.0) or 1.0
        room = Room(pts, f"Room {len(self.rooms) + 1}", manual=True,
                    source="manual", unit_scale=scale, confidence=1.0)
        apply_validation(room, unit_scale=scale, min_area_m2=0.0, max_area_m2=5000.0)
        self._push_undo()
        self.rooms.append(room)
        self.refresh_rooms()
        self.table.selectRow(len(self.rooms) - 1)

    def _selected_rows(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows and 0 <= self.table.currentRow() < len(self.rooms):
            rows = [self.table.currentRow()]
        return [r for r in rows if 0 <= r < len(self.rooms)]

    # ---------- undo / redo ----------
    def _snapshot(self):
        return [room.clone() for room in self.rooms]

    def _push_undo(self):
        """Record the current room set before a mutating operation."""
        self._undo_stack.append(self._snapshot())
        if len(self._undo_stack) > 60:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self._update_undo_actions()

    def _restore(self, snapshot):
        self.rooms = [room.clone() for room in snapshot]
        self.refresh_rooms()

    def _update_undo_actions(self):
        self.a_undo.setEnabled(bool(self._undo_stack))
        self.a_redo.setEnabled(bool(self._redo_stack))

    def undo(self):
        if not self._undo_stack:
            return
        self._redo_stack.append(self._snapshot())
        self._restore(self._undo_stack.pop())
        self._update_undo_actions()
        self.statusBar().showMessage("Undo")

    def redo(self):
        if not self._redo_stack:
            return
        self._undo_stack.append(self._snapshot())
        self._restore(self._redo_stack.pop())
        self._update_undo_actions()
        self.statusBar().showMessage("Redo")

    def _reselect(self, idx):
        self.table.blockSignals(True)
        self.table.selectRow(idx)
        self.table.blockSignals(False)
        self.view.highlight_room(idx, center=False)
        if self.view.mode == "edit":
            self.view.show_handles(idx)

    def _on_selection(self):
        row = self.table.currentRow()
        if self.a_focus.isChecked() and 0 <= row < len(self.rooms):
            self._focus_idx = row
            self._apply_focus()
        else:
            self.view.highlight_room(row)
        if self.view.mode == "edit":
            self.view.show_handles(row)

    def delete_room(self, confirm=True):
        """Delete the selected rooms.  Destructive, so ask first unless
        ``confirm`` is False (used by undo/redo and by tests)."""
        rows = self._selected_rows()
        if not rows:
            return
        if confirm:
            if len(rows) == 1:
                name = self.rooms[rows[0]].name or f"Room {rows[0] + 1}"
                text = f"Delete \u201c{name}\u201d?\n\nYou can undo this with Ctrl+Z."
            else:
                text = f"Delete {len(rows)} selected rooms?\n\nYou can undo this with Ctrl+Z."
            if QMessageBox.question(self, "Delete room", text) != QMessageBox.Yes:
                return
        self._push_undo()
        for i in reversed(rows):
            del self.rooms[i]
        self.refresh_rooms()
        self.statusBar().showMessage(f"Deleted {len(rows)} room(s) \u2014 Ctrl+Z to undo.")

    def edit_room(self, idx, pts):
        if not (0 <= idx < len(self.rooms)):
            return
        err = self._validate_points(pts)
        if err:
            QMessageBox.warning(self, "Edit rejected", err + "\n\nThe change was discarded.")
            self.refresh_rooms()
            self._reselect(idx)
            return
        self._push_undo()
        r = self.rooms[idx]
        r.points = [(float(x), float(y)) for x, y in pts]
        r.manual = True            # an edited room must survive the next auto-detection
        self.refresh_rooms()
        self._reselect(idx)
        self.statusBar().showMessage(f"Room updated: {self._metrics(r)[0]:.2f} m²")

    def merge_rooms(self):
        rows = self._selected_rows()
        if len(rows) < 2:
            QMessageBox.information(self, "Merge rooms",
                                    "Select two or more rooms in the table first (Ctrl/Shift + click).")
            return
        s = (self.drawing.unit_scale if self.drawing else 0.001) or 1.0
        polys = [to_polygon(self.rooms[i].points, getattr(self.rooms[i], "holes", ()), s)
                 for i in rows]
        if any(p is None for p in polys):
            QMessageBox.warning(self, "Merge rooms",
                                "One of the selected rooms has invalid geometry. "
                                "Fix it first; nothing was changed.")
            return
        merged, reason = merge_polygons(polys, max_gap_m=0.30)
        if merged is None:
            QMessageBox.warning(self, "Merge rooms",
                                f"The selected rooms cannot be merged: {reason}.\n"
                                "The original rooms were left unchanged.")
            return
        merged = merged.simplify(0.002 / s)
        ring = polygon_to_ring(merged, s)
        if len(ring) < 3:
            QMessageBox.warning(self, "Merge rooms",
                                "The merged outline is invalid; the original rooms were left unchanged.")
            return
        holes = [polygon_to_ring(Polygon(list(inner.coords)), s) for inner in merged.interiors]
        first = self.rooms[rows[0]]
        self._push_undo()
        room = Room(points=ring, name=first.name, manual=True, source="Merged",
                    holes=holes, color=first.color, unit_scale=s, confidence=1.0)
        apply_validation(room, unit_scale=s, min_area_m2=0.0, max_area_m2=5000.0)
        self.rooms[rows[0]] = room
        for i in reversed(rows[1:]):
            del self.rooms[i]
        self.refresh_rooms()
        self._reselect(rows[0])
        self.statusBar().showMessage(
            f"{len(rows)} rooms merged into '{room.name}' \u00b7 {self._metrics(room)[0]:.2f} m\u00b2")

    def split_room(self):
        """Split one room in two along its longer axis (safe: no change on failure)."""
        rows = self._selected_rows()
        if len(rows) != 1:
            QMessageBox.information(self, "Split room", "Select exactly one room first.")
            return
        idx = rows[0]
        room = self.rooms[idx]
        s = (self.drawing.unit_scale if self.drawing else 0.001) or 1.0
        poly = to_polygon(room.points, getattr(room, "holes", ()), s)
        if poly is None:
            QMessageBox.warning(self, "Split room", "The room geometry is invalid; nothing was changed.")
            return
        minx, miny, maxx, maxy = poly.bounds
        axis = "x" if (maxx - minx) >= (maxy - miny) else "y"
        parts, reason = split_polygon(poly, axis=axis, min_area_m2=0.25)
        if parts is None:
            QMessageBox.warning(self, "Split room",
                                f"The room cannot be split: {reason}.\nThe original room is unchanged.")
            return
        self._push_undo()
        new_rooms = []
        for n, part in enumerate(sorted(parts, key=lambda p: p.area, reverse=True)):
            ring = polygon_to_ring(part, s)
            holes = [polygon_to_ring(Polygon(list(inner.coords)), s) for inner in part.interiors]
            piece = Room(points=ring, name=f"{room.name}.{n + 1}", manual=True,
                         source="Split", holes=holes, color=room.color,
                         unit_scale=s, confidence=1.0)
            apply_validation(piece, unit_scale=s, min_area_m2=0.0, max_area_m2=5000.0)
            new_rooms.append(piece)
        self.rooms[idx:idx + 1] = new_rooms
        self.refresh_rooms()
        self._reselect(idx)
        self.statusBar().showMessage(f"Room split into {len(new_rooms)} rooms.")

    def show_validation_report(self):
        """Show detection diagnostics and per-room validation issues."""
        if self._last_detection is None and not self.rooms:
            QMessageBox.information(self, "Validation report",
                                    "Detect or draw rooms first.")
            return
        report = roomtools.detection_report(self.rooms,
                                            self.drawing.unit_scale if self.drawing else 1.0)
        lines = [f"Rooms: {report['total']} \u00b7 valid {report['counts'].get('valid', 0)} "
                 f"\u00b7 warnings {report['counts'].get('warning', 0)} "
                 f"\u00b7 invalid {report['counts'].get('invalid', 0)}"]
        if report["issues"]:
            lines.append("")
            for item in report["issues"][:300]:
                lines.append(f"[{item['severity']}] {item['room']}: {item['issue']}")
        else:
            lines.append("\nNo geometry issues were found.")
        box = QMessageBox(self)
        box.setWindowTitle("Validation report")
        box.setText("\n".join(lines[:40]))
        if len(lines) > 40:
            box.setDetailedText("\n".join(lines))
        box.exec()

    def find_gaps(self):
        """List small wall gaps and offer a non-destructive repair preview."""
        if self.drawing is None:
            QMessageBox.information(self, "Find gaps", "Open a CAD file first.")
            return
        layers = self._magic_layers()
        drawing = self.drawing
        self._run_bg("Scanning wall gaps...",
                     lambda: roomtools.suggest_gaps(drawing, layers, None),
                     self._gaps_done)

    def _gaps_done(self, gaps):
        if not gaps:
            QMessageBox.information(
                self, "Find gaps",
                "No small wall gaps were found on the active layers.\n\n"
                "Large openings are never suggested for automatic closing.")
            return
        dlg = GapDialog(self.drawing, self._magic_layers(), gaps, self)
        if dlg.exec() == QDialog.Accepted and dlg.preview_rooms:
            self._push_undo()
            chosen = dlg.preview_rooms
            self.rooms = [r for r in self.rooms if r.manual] + chosen
            self.refresh_rooms()
            self.statusBar().showMessage(
                f"{len(chosen)} room(s) added from gap repair preview \u2014 Ctrl+Z to undo.")

    def color_rooms(self):
        rows = self._selected_rows()
        if not rows:
            QMessageBox.information(self, "Room colour", "Select one or more rooms first.")
            return
        cur = self.rooms[rows[0]].color
        c = QColorDialog.getColor(QColor(*cur) if cur else QColor(0, 170, 255), self, "Room colour")
        if not c.isValid():
            return
        self._push_undo()
        for i in rows:
            self.rooms[i].color = (c.red(), c.green(), c.blue())
        self.refresh_rooms()
        self._reselect(rows[0])

    def reset_room_colors(self):
        self._push_undo()
        for i in self._selected_rows():
            self.rooms[i].color = None
        self.refresh_rooms()

    def change_units(self, i):
        if not self.drawing:
            return
        new_scale = UNITS[i][1]
        self.drawing.unit_scale = new_scale
        # Keep every existing Room in sync: Room.area_m2() reads room.unit_scale
        # while the table reads drawing.unit_scale.  Leaving rooms stale produced
        # two different areas for the same room after a unit switch.
        for room in self.rooms:
            room.unit_scale = new_scale
        self.refresh_rooms()

    def _metrics(self, r):
        s = self.drawing.unit_scale if self.drawing else 0.001
        a, p = roomtools.area_perimeter(r.points)
        for h in getattr(r, "holes", []):
            a -= roomtools.area_perimeter(h)[0]
        return a * s * s, p * s

    def refresh_rooms(self):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.rooms))
        # Measure every room once and reuse the result for the heat-map range,
        # the table cells, the on-plan labels and the status bar.  ``_metrics``
        # is pure Python (``area_perimeter`` walks the ring), so calling it
        # repeatedly per room was a measurable share of the refresh cost.
        metrics = [self._metrics(r) for r in self.rooms]
        areas = [m[0] for m in metrics]
        min_a = min(areas) if areas else 0.0
        max_a = max(areas) if areas else 1.0
        heat = self.a_heatmap.isChecked()
        display_colors = [] if heat else None
        labels = []
        for i, r in enumerate(self.rooms):
            a, p = metrics[i]
            shown = None
            if heat:
                ratio = (a - min_a) / (max_a - min_a) if max_a > min_a else 0.0
                c = QColor.fromHsv(int(120 * ratio), 200, 255)   # red -> yellow -> green
                shown = (c.red(), c.green(), c.blue())
                display_colors.append(shown)
            name_item = QTableWidgetItem(r.name)
            # The table can be sorted independently from the backing room list.
            # Carry the stable room UID so embedded integrations never mistake
            # a visual row index for a room identity.
            name_item.setData(Qt.UserRole, str(getattr(r, "uid", "")))
            swatch = shown or getattr(r, "color", None)
            if swatch:
                name_item.setData(Qt.DecorationRole, QColor(*swatch))
            self.table.setItem(i, 0, name_item)
            for col, val in ((1, a), (2, p)):
                it = QTableWidgetItem(f"{val:.2f}")
                it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(i, col, it)
            # Show the key measurements on the plan itself. The table remains
            # useful for selection, but detection must not require a results dialog.
            labels.append(f"{r.name}\n{a:.2f} m²\nP: {p:.2f} m")
        self.table.blockSignals(False)
        if heat:
            self.legend.set_range(min_a, max_a)
            self.legend_dock.show()
        else:
            self.legend_dock.hide()
        self.view.set_rooms(self.rooms, labels, display_colors)
        for lab in self.view.room_labels:
            lab.setVisible(self._labels_visible)
        if self.view.mode == "edit":
            self.view.show_handles(self.table.currentRow())
        self._apply_filter()
        if self.a_focus.isChecked():
            self._apply_focus()
        elif self.rooms:
            self.statusBar().showMessage(
                f"{len(self.rooms)} rooms · total {sum(areas):.1f} m²")

    def rename_room(self, item):
        if item.column() == 0 and 0 <= item.row() < len(self.rooms):
            self._push_undo()
            self.rooms[item.row()].name = item.text()
            self.refresh_rooms()

    def select_room(self, idx):
        self.table.selectRow(idx)

    def export_csv(self):
        if not self.rooms:
            QMessageBox.information(self, "Export CSV", "No rooms to export. Detect or draw rooms first.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export rooms", "rooms.csv", "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["#", "Name", "Area_m2", "Perimeter_m", "Center_X", "Center_Y"])
            for i, r in enumerate(self.rooms, 1):
                a, p = self._metrics(r)
                cx, cy = roomtools.centroid(r.points)
                w.writerow([i, r.name, round(a, 3), round(p, 3), round(cx, 3), round(cy, 3)])

    def closeEvent(self, event):
        """Request worker cancellation without blocking the GUI thread."""
        w = getattr(self, "_worker", None)
        if w is not None and w.isRunning():
            w.requestInterruption()
            self._close_after_worker = True
            self.statusBar().showMessage(
                "Finishing the current CAD operation before closing…")
            event.ignore()
            QTimer.singleShot(50, self._finish_close_after_worker)
            return
        self._close_after_worker = False
        self.view.cancel_incremental_render()
        super().closeEvent(event)

    def _finish_close_after_worker(self):
        """Poll thread completion without ever calling an unbounded wait()."""
        if not getattr(self, "_close_after_worker", False):
            return
        worker = getattr(self, "_worker", None)
        if worker is not None and worker.isRunning():
            QTimer.singleShot(50, self._finish_close_after_worker)
            return
        self._close_after_worker = False
        self.close()

    # ---------- Drag & Drop ----------
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.open_file(e.mimeData().urls()[0].toLocalFile())


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    w = Main()
    w.show()
    if len(sys.argv) > 1:
        w.open_file(sys.argv[1])
    sys.exit(app.exec())
