"""Print CAD geometry diagnostics for a DXF/DWG file.
Run: python diagnose_cad.py /path/to/drawing.dxf
For DWG, install ODA File Converter first.
"""
import sys
try:
    from .readers import open_drawing
except ImportError:  # pragma: no cover - direct-script compatibility
    from readers import open_drawing
try:
    from . import rooms
except ImportError:  # pragma: no cover - direct-script compatibility
    import rooms


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python diagnose_cad.py <drawing.dxf|drawing.dwg>")
    drawing = open_drawing(sys.argv[1])
    report = rooms.drawing_diagnostics(drawing)
    print(f"File: {drawing.path}")
    print(f"Drawing unit scale: {drawing.unit_scale} m/unit")
    print(f"Geometry paths: {report['total_geometry']} | Texts: {report['texts']}")
    print(f"Entity types: {report['types']}")
    print("\nLayer | entities | closed | HATCH | vertices")
    for name, data in sorted(report["layers"].items()):
        print(f"{name} | {data['entities']} | {data['closed']} | {data['hatch']} | {data['vertices']}")


if __name__ == "__main__":
    main()
