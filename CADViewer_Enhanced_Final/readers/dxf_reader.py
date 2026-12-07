import ezdxf
from ezdxf import colors, units, path as ezpath
from ezdxf.recover import readfile as recover_readfile

try:
    from ..core import Drawing, Layer, Polyline, Text
except ImportError:  # pragma: no cover - direct-script compatibility
    from core import Drawing, Layer, Polyline, Text

PATH_TYPES = {"LINE", "LWPOLYLINE", "POLYLINE", "CIRCLE", "ARC", "ELLIPSE", "SPLINE"}
FLATTEN_MM = 0.3


def _aci_rgb(aci):
    if aci in (0, 7, 256, 257):
        return (255, 255, 255)
    return colors.aci2rgb(aci)


class DxfReader:
    extensions = (".dxf",)

    def read(self, filepath):
        try:
            doc = ezdxf.readfile(filepath)
        except (ezdxf.DXFStructureError, IOError):
            doc, _ = recover_readfile(filepath)

        out = Drawing(path=filepath)
        insunits = doc.header.get("$INSUNITS", 0)
        if insunits:
            out.unit_scale = units.conversion_factor(insunits, units.M)
        for layer in doc.layers:
            out.layers[layer.dxf.name] = Layer(
                layer.dxf.name, _aci_rgb(abs(layer.dxf.color)),
                layer.is_on() and not layer.is_frozen())

        self.flatten = max((FLATTEN_MM / 1000.0) / out.unit_scale, 1e-9)
        self._walk(doc.modelspace(), out)
        return out

    def _color(self, entity, drawing):
        if entity.dxf.hasattr("true_color"):
            return colors.int2rgb(entity.dxf.true_color)
        aci = entity.dxf.get("color", 256)
        if aci == 256:
            layer = drawing.layers.get(entity.dxf.layer)
            return layer.color if layer else (255, 255, 255)
        return _aci_rgb(aci)

    def _append_path(self, entity, path, drawing, source="geometry", closed=False):
        for sub in path.sub_paths():
            points = [(v.x, v.y) for v in sub.flattening(self.flatten)]
            is_closed = bool(closed or getattr(sub, "is_closed", False))
            if len(points) > 2 and is_closed:
                if points[0] != points[-1]:
                    points.append(points[0])
            if len(points) > 1:
                drawing.polylines.append(Polyline(
                    entity.dxf.layer, self._color(entity, drawing), points,
                    closed=is_closed, entity_type=entity.dxftype(), source=source))

    def _walk(self, entities, out, depth=0):
        if depth > 8:
            return
        for entity in entities:
            kind = entity.dxftype()
            try:
                if kind in PATH_TYPES:
                    path = ezpath.make_path(entity)
                    closed = False
                    if kind == "LWPOLYLINE":
                        closed = bool(entity.closed)
                    elif kind == "POLYLINE":
                        closed = bool(entity.is_closed)
                    elif kind == "CIRCLE":
                        closed = True
                    self._append_path(entity, path, out, closed=closed)
                elif kind == "HATCH":
                    for hatch_path in ezpath.from_hatch(entity):
                        self._append_path(entity, hatch_path, out, source="HATCH", closed=True)
                elif kind == "INSERT":
                    self._walk(entity.virtual_entities(), out, depth + 1)
                elif kind == "TEXT":
                    ins = entity.dxf.insert
                    out.texts.append(Text(entity.dxf.layer, self._color(entity, out), entity.dxf.text,
                                          ins.x, ins.y, entity.dxf.get("height", 1.0),
                                          entity.dxf.get("rotation", 0.0)))
                elif kind == "MTEXT":
                    ins = entity.dxf.insert
                    out.texts.append(Text(entity.dxf.layer, self._color(entity, out), entity.plain_text(),
                                          ins.x, ins.y, entity.dxf.get("char_height", 1.0),
                                          entity.dxf.get("rotation", 0.0)))
            except Exception:
                # A malformed entity must not prevent the rest of the drawing from loading.
                continue
