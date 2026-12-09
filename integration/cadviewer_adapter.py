"""Embedding boundary for the existing CADViewer implementation."""
from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
import sys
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
        self.source_units: str | None = None
        self.resolved_units: str | None = None
        #: Unit chosen explicitly by the user.  It outranks the drawing's own
        #: metadata, which is the only way to correct a wrong ``$INSUNITS``.
        self.preferred_units: str | None = None
        self.source_path = ""
        self._listeners = []
        self._closed = False
        self._install_viewer_hook()

    # ---------- lifecycle ----------
    def is_alive(self) -> bool:
        """True while the embedded viewer still has a live C++ object.

        ``deleteLater()`` destroys the widget asynchronously, so a plain
        ``self.viewer is not None`` check is not enough: touching the object
        after that point raises ``RuntimeError: Internal C++ object (Main)
        already deleted`` from inside whatever Qt slot happens to be running,
        where PySide6 swallows it.
        """
        if self._closed or self.viewer is None:
            return False
        try:
            import shiboken6
        except Exception:      # pragma: no cover - shiboken ships with PySide6
            return True
        try:
            return bool(shiboken6.isValid(self.viewer))
        except Exception:      # pragma: no cover - defensive
            return False

    def _install_viewer_hook(self):
        """Notice drawings loaded through the viewer's own Open button.

        The embedded viewer is a full ``Main`` window with its own File\u2192Open
        action and toolbar button.  A user can load a drawing that way and
        never touch the dialog's "Import DXF" button, which used to leave
        ``source_path`` and ``resolved_units`` empty -- so the Accept button
        stayed disabled forever even with rooms detected and selected.
        """
        self.viewer.drawingApplied.connect(self._note_drawing)

    def _note_drawing(self, path, drawing):
        """Record a drawing applied by any route and notify listeners."""
        self.source_path = str(path)
        # Read the DXF header itself. CADViewer normalizes unitless drawings to
        # millimetres for display, which is a display fallback, not reliable metadata.
        self.source_units = self.inspect_units(path)
        # An explicit choice always wins, including for drawings loaded through
        # the viewer's own File->Open action.
        self.resolved_units = self.preferred_units or self.source_units
        for callback in list(self._listeners):
            try:
                callback()
            except Exception:      # noqa: BLE001 - a listener must not break loading
                logging.exception("CAD workspace drawing listener failed")

    def add_listener(self, callback):
        """Register ``callback()`` to run whenever a drawing is applied."""
        self._listeners.append(callback)

    def resolve_units(self, unit: str) -> str:
        """Apply an explicit unit choice to an already loaded drawing."""
        if unit not in UNIT_SCALES:
            raise ValueError(f"Unknown drawing unit: {unit}")
        if not self.is_alive():
            raise ValueError("The CAD workspace has been closed.")
        self.preferred_units = unit
        self._apply_units(self.source_path, self.source_units, unit)
        return unit

    def clear_preferred_units(self) -> None:
        """Drop an explicit choice and fall back to the drawing's metadata."""
        self.preferred_units = None
        if not self.source_path or not self.is_alive():
            return
        if self.source_units is None:
            # Nothing to fall back to: the drawing really is unitless.
            self.resolved_units = None
            return
        self._apply_units(self.source_path, self.source_units, self.source_units)

    @staticmethod
    def inspect_units(path: str | Path) -> str | None:
        try:
            import ezdxf
            doc = ezdxf.readfile(str(path))
            return DXF_INSUNITS.get(int(doc.header.get("$INSUNITS", 0) or 0))
        except (OSError, ValueError, TypeError, ImportError):
            return None

    def import_dxf(self, path: str | Path, explicit_units: str | None = None) -> str:
        if not self.is_alive():
            raise ValueError("The CAD workspace has been closed.")
        path = str(path)
        drawing = self._cad_module.open_drawing(path)
        source_units = self.inspect_units(path)
        resolved = explicit_units or source_units
        if resolved not in UNIT_SCALES:
            raise ValueError("DXF units are missing or ambiguous; choose the drawing units explicitly.")
        self.preferred_units = explicit_units
        self.viewer._apply_drawing(path, drawing,
                                   self._cad_module.build_snap_data(drawing))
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
        if resolved not in UNIT_SCALES:
            raise ValueError("DXF units are missing or ambiguous; choose the drawing units explicitly.")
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
        if drawing is not None:
            drawing.unit_scale = UNIT_SCALES[resolved]
            # Room.area_m2() reads each Room's cached unit scale, while the
            # table reads drawing.unit_scale. Keep both representations in sync.
            for room in getattr(self.viewer, "rooms", ()):
                if hasattr(room, "unit_scale"):
                    room.unit_scale = UNIT_SCALES[resolved]
        index = next(
            (i for i, item in enumerate(self._cad_module.UNITS)
             if item[0] == resolved), None)
        if index is None:      # pragma: no cover - UNIT_SCALES and UNITS agree
            raise ValueError(f"CADViewer has no unit entry for {resolved!r}")
        self.viewer.units.blockSignals(True)
        self.viewer.units.setCurrentIndex(index)
        self.viewer.units.blockSignals(False)
        if changed:
            self.viewer.refresh_rooms()

    def import_dxf_async(self, path: str | Path,
                         explicit_units: str | None,
                         on_done, on_error=None) -> None:
        """Load and parse once in CADViewer's worker, then update the GUI."""
        path = str(path)
        if not self.is_alive():
            if on_error is not None:
                on_error("The CAD workspace has been closed.")
            return

        def load():
            drawing = self._cad_module.open_drawing(path)
            source_units = self.inspect_units(path)
            # An explicit choice outranks the drawing's metadata so the first
            # render is already correct instead of being re-measured twice.
            resolved = explicit_units or source_units
            if resolved not in UNIT_SCALES:
                raise ValueError(
                    "DXF units are missing or ambiguous; choose the drawing units explicitly.")
            # Build the snap index here, on the worker thread: it is the most
            # expensive part of applying a large drawing and must never block
            # the GUI thread (see the CADViewer freeze diagnosis).
            return drawing, source_units, resolved, self._cad_module.build_snap_data(drawing)

        def apply(result):
            # Qt swallows exceptions raised inside a slot: it prints the
            # traceback and returns, so a failure here used to leave the
            # caller's buttons permanently disabled with no message.  Report
            # every failure through ``on_error`` instead.
            try:
                drawing, source_units, resolved, snap_data = result
                # Set this before _apply_drawing emits drawingApplied, so every
                # listener observes the final unit preference for this import.
                self.preferred_units = explicit_units
                self.viewer._apply_drawing(path, drawing, snap_data)
                self._apply_units(path, source_units, resolved)
            except Exception as exc:      # noqa: BLE001 - surfaced to the user
                if on_error is None:
                    raise
                on_error(f"Could not apply the drawing: {exc}")
                return
            on_done(resolved)

        self.viewer._run_bg("Importing DXF…", load, apply, on_error)

    def candidates(self) -> tuple[RoomCandidate, ...]:
        if not self.is_alive():
            raise ValueError("The CAD workspace has been closed.")
        if not self.resolved_units or not self.source_path:
            raise ValueError("Import a DXF and resolve its units before accepting rooms")
        scale = UNIT_SCALES[self.resolved_units]
        result = []
        selected_rows = sorted({index.row() for index in self.viewer.table.selectedIndexes()})
        for row in selected_rows:
            if not 0 <= row < len(self.viewer.rooms):
                continue
            room = self.viewer.rooms[row]
            exterior = tuple((float(x) * scale, float(y) * scale) for x, y in room.points)
            holes = tuple(tuple((float(x) * scale, float(y) * scale) for x, y in hole)
                          for hole in getattr(room, "holes", ()))
            layers = tuple(sorted({str(getattr(polyline, "layer", ""))
                                   for polyline in self.viewer.drawing.polylines
                                   if any(point in polyline.points for point in room.points)} - {""}))
            result.append(RoomCandidate(
                candidate_id=str(getattr(room, "uid", f"row-{row}")),
                name=str(getattr(room, "name", "") or f"Room {row + 1}"),
                exterior_polygon_m=exterior, interior_holes_m=holes,
                source="CADViewer", source_drawing=self.source_path,
                source_identifiers={"cadviewer_uid": str(getattr(room, "uid", ""))},
                source_layers=layers,
                validation_status=str(getattr(room, "status", "valid")),
                metadata={"resolved_units": self.resolved_units,
                          "source_unit_scale_m": scale},
            ))
        return tuple(result)

    def close(self):
        """Close the embedded viewer exactly once.

        ``reject()``, ``accept()`` and ``closeEvent()`` all funnel through
        here, and Qt may deliver a ``closeEvent`` after the dialog was already
        rejected.  Calling ``viewer.close()`` a second time used to raise
        ``RuntimeError: libshiboken: Internal C++ object (Main) already
        deleted`` and could segfault the interpreter during teardown.

        Returns ``True`` when the viewer is gone, ``False`` when a worker is
        still running (the caller must keep the window open).
        """
        if self._closed:
            return True
        if not self.is_alive():
            self._closed = True
            return True
        worker = getattr(self.viewer, "_worker", None)
        if worker is not None and worker.isRunning():
            worker.requestInterruption()
            return False
        viewer = self.viewer
        self._closed = True
        try:
            viewer.close()
        except RuntimeError:
            pass
        finally:
            try:
                viewer.deleteLater()
            except RuntimeError:
                pass
        return True
