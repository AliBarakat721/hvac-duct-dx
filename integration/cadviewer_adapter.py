"""Embedding boundary for the existing CADViewer implementation."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox
from .project_room_service import RoomCandidate

def _resolve_cad_root() -> Path:
    """Locate CADViewer for both editable checkouts and installed wheels.

    In a source tree, CADViewer sits next to ``integration/``.  After a wheel
    install it is a sibling package under site-packages.  Prefer the package
    location when importable so non-editable installs keep working.
    """
    try:
        import CADViewer_Enhanced_Final as cad_pkg
        package_root = Path(cad_pkg.__file__).resolve().parent
        if (package_root / "main.py").is_file():
            return package_root
    except Exception:
        pass
    candidate = Path(__file__).resolve().parents[1] / "CADViewer_Enhanced_Final"
    if (candidate / "main.py").is_file():
        return candidate
    raise ImportError(
        "CADViewer_Enhanced_Final package was not found. "
        "Reinstall hvac-duct-dx with the CADViewer package included."
    )


def _cad_root() -> Path:
    return _resolve_cad_root()
UNIT_SCALES = {"mm": 0.001, "cm": 0.01, "inch": 0.0254, "ft": 0.3048, "m": 1.0}
DXF_INSUNITS = {0: None, 1: "inch", 2: "ft", 4: "mm", 5: "cm", 6: "m"}


def _load_cadviewer_main():
    root = str(_cad_root())
    if root not in sys.path:
        # Keep the production repository root ahead of CADViewer.  The
        # embedded module is loaded under an alias; its sibling modules need
        # this directory, but it must never shadow production ``main``.
        sys.path.append(root)
    module_name = "hvac_embedded_cadviewer_main"
    module = sys.modules.get(module_name)
    if module is None:
        spec = importlib.util.spec_from_file_location(module_name, _cad_root() / "main.py")
        if spec is None or spec.loader is None:
            raise ImportError("CADViewer main module could not be loaded")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
    return module


class CadViewerAdapter:
    """Creates the existing CADViewer widget without starting its application."""

    def __init__(self, parent=None):
        self.parent = parent
        self._cad_module = _load_cadviewer_main()
        self.viewer = self._cad_module.Main()
        self._import_generation = 0
        self._closed = False
        self.source_units: str | None = None
        self.resolved_units: str | None = None
        self.source_path = ""

    @staticmethod
    def inspect_units(path: str | Path) -> str | None:
        try:
            import ezdxf
            doc = ezdxf.readfile(str(path))
            return DXF_INSUNITS.get(int(doc.header.get("$INSUNITS", 0) or 0))
        except (OSError, ValueError, TypeError, ImportError):
            return None

    def import_dxf(self, path: str | Path, explicit_units: str | None = None) -> str:
        if self._closed:
            raise ValueError("CADViewer adapter is closed")
        path = str(path)
        drawing = self._cad_module.open_drawing(path)
        source_units = self._units_from_scale(drawing.unit_scale)
        resolved = source_units or explicit_units
        if resolved not in UNIT_SCALES:
            raise ValueError("DXF units are missing or ambiguous; choose the drawing units explicitly.")
        self.viewer._apply_drawing(
            path, drawing, self._cad_module.build_snap_data(drawing),
            incremental=False,
        )
        if self.viewer.drawing is None:
            raise ValueError("CADViewer did not produce a drawing")
        self._apply_units(path, source_units, resolved)
        return resolved

    @staticmethod
    def _units_from_scale(scale: float | None) -> str | None:
        if scale is None:
            return None
        return min(
            UNIT_SCALES,
            key=lambda unit: abs(UNIT_SCALES[unit] - float(scale)),
        ) if any(abs(value - float(scale)) < 1e-9
                  for value in UNIT_SCALES.values()) else None

    def _apply_units(self, path, source_units, resolved):
        self.source_units = source_units
        self.resolved_units = resolved
        self.source_path = str(path)
        # ``_apply_drawing`` has already refreshed the room table using the unit
        # it derived from the drawing, so only re-measure when the resolved unit
        # really differs (i.e. an explicit override was applied).  Refreshing
        # unconditionally rebuilt the whole table twice for every import.
        drawing = getattr(self.viewer, "drawing", None)
        current = getattr(drawing, "unit_scale", None)
        changed = current is not None and current != UNIT_SCALES[resolved]
        self.viewer.unit_scale = UNIT_SCALES[resolved]
        index = next(
            i for i, item in enumerate(self._cad_module.UNITS)
            if item[0] == resolved)
        self.viewer.units.blockSignals(True)
        self.viewer.units.setCurrentIndex(index)
        self.viewer.units.blockSignals(False)
        if changed:
            self.viewer.refresh_rooms()

    def import_dxf_async(self, path: str | Path,
                         explicit_units: str | None,
                         on_done, on_error=None) -> None:
        """Load and parse once in CADViewer's worker, then update the GUI."""
        if self._closed:
            raise ValueError("CADViewer adapter is closed")
        path = str(path)
        self._import_generation += 1
        generation = self._import_generation

        def load():
            drawing = self._cad_module.open_drawing(path)
            source_units = self._units_from_scale(drawing.unit_scale)
            resolved = source_units or explicit_units
            if resolved not in UNIT_SCALES:
                raise ValueError(
                    "DXF units are missing or ambiguous; choose the drawing units explicitly.")
            # Build the snap index here, on the worker thread: it is the most
            # expensive part of applying a large drawing and must never block
            # the GUI thread (see the CADViewer freeze diagnosis).
            # Build the snap index and painter-path descriptors on the worker.
            # CadView.load_incremental consumes a prepared mapping, not the
            # (segments, SnapIndex) tuple returned by build_snap_data. Passing
            # that tuple through previously caused a string-index TypeError;
            # preparing here also keeps this CPU-heavy work off the GUI thread.
            snap_data = self._cad_module.build_snap_data(drawing)
            prepared = self._cad_module.prepare_render_data(drawing, snap_data)
            return drawing, source_units, resolved, prepared

        def apply(result):
            # Closing/cancelling the adapter invalidates queued worker results.
            # The worker is allowed to finish so QThread teardown remains safe,
            # but its result must never replace the current document afterwards.
            if self._closed or generation != self._import_generation:
                return
            drawing, source_units, resolved, prepared = result
            # Resolve units before room measurement begins.  The viewer's
            # completion callback is the point at which the scene and room
            # table are both ready; callers must not tear down the widget
            # while queued incremental-render batches are still pending.
            drawing.unit_scale = UNIT_SCALES[resolved]
            self.viewer.unit_scale = UNIT_SCALES[resolved]

            def rendered():
                # A new import or close can supersede this document while
                # incremental scene batches are still pending.
                if self._closed or generation != self._import_generation:
                    return
                self._apply_units(path, source_units, resolved)
                on_done(resolved)

            self.viewer._apply_drawing(
                path, drawing, prepared, on_rendered=rendered,
                incremental=True,
            )

        def failed(message):
            if self._closed or generation != self._import_generation:
                return
            if on_error is not None:
                on_error(message)
            else:
                QMessageBox.critical(self.viewer, "Error", message)

        self.viewer._run_bg("Importing DXF…", load, apply, failed)

    def candidates(self) -> tuple[RoomCandidate, ...]:
        if not self.resolved_units or not self.source_path:
            raise ValueError("Import a DXF and resolve its units before accepting rooms")
        scale = UNIT_SCALES[self.resolved_units]
        result = []
        selected_rows = sorted({index.row() for index in self.viewer.table.selectedIndexes()})
        # Detection Preview has already applied the user's per-room Keep/Reject
        # choices to viewer.rooms. In the embedded workspace those kept rooms
        # are the accepted candidate set; requiring a second, unrelated table
        # selection silently discarded them. Explicit table selection remains
        # an override when the user wants only a subset of the kept rooms.
        if selected_rows:
            rooms_by_uid = {
                str(getattr(room, "uid", "")): room
                for room in self.viewer.rooms
                if str(getattr(room, "uid", "") or "")
            }
            selected_rooms = []
            for row in selected_rows:
                if not 0 <= row < self.viewer.table.rowCount():
                    continue
                item = self.viewer.table.item(row, 0)
                room_uid = item.data(Qt.UserRole) if item is not None else None
                room = rooms_by_uid.get(str(room_uid)) if room_uid else None
                # Compatibility for test doubles/older embedded CADViewer
                # builds that do not yet publish the stable UID role.
                if room is None and 0 <= row < len(self.viewer.rooms):
                    room = self.viewer.rooms[row]
                if room is not None:
                    selected_rooms.append(room)
            selection_source = "manual_table_selection"
        else:
            selected_rooms = list(self.viewer.rooms)
            selection_source = "detection_kept_rooms"
        for room in selected_rooms:
            exterior = tuple((float(x) * scale, float(y) * scale) for x, y in room.points)
            holes = tuple(tuple((float(x) * scale, float(y) * scale) for x, y in hole)
                          for hole in getattr(room, "holes", ()))
            layers = tuple(sorted({str(getattr(polyline, "layer", ""))
                                   for polyline in self.viewer.drawing.polylines
                                   if any(point in polyline.points for point in room.points)} - {""}))
            result.append(RoomCandidate(
                candidate_id=str(getattr(room, "uid", "") or f"room-{len(result)}"),
                name=str(getattr(room, "name", "") or f"Room {len(result) + 1}"),
                exterior_polygon_m=exterior, interior_holes_m=holes,
                source="CADViewer", source_drawing=self.source_path,
                source_identifiers={"cadviewer_uid": str(getattr(room, "uid", ""))},
                source_layers=layers,
                validation_status=str(getattr(room, "status", "valid")),
                metadata={"resolved_units": self.resolved_units,
                          "source_unit_scale_m": scale,
                          "candidate_selection_source": selection_source},
            ))
        return tuple(result)

    def close(self):
        self._closed = True
        self._import_generation += 1
        worker = getattr(self.viewer, "_worker", None)
        if worker is not None and worker.isRunning():
            worker.requestInterruption()
            return False
        self.viewer.close()
        self.viewer.deleteLater()
        return True
