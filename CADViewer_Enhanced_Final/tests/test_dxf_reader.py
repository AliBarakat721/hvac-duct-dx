from pathlib import Path
import ezdxf
import pytest
from readers.dxf_reader import DxfReader
from readers.libredwg_reader import LibreDwgReader


def test_reader_preserves_closed_lwpolyline_and_hatch(tmp_path: Path):
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (4, 0), (4, 4), (0, 4)], close=True, dxfattribs={"layer": "ROOMS"})
    hatch = msp.add_hatch(color=3, dxfattribs={"layer": "ROOM_HATCH"})
    hatch.paths.add_polyline_path([(10, 0), (14, 0), (14, 4), (10, 4)], is_closed=True)
    path = tmp_path / "sample.dxf"
    doc.saveas(path)

    drawing = DxfReader().read(str(path))
    closed = [p for p in drawing.polylines if p.layer == "ROOMS"]
    hatched = [p for p in drawing.polylines if p.layer == "ROOM_HATCH"]
    assert closed and closed[0].closed
    assert hatched and hatched[0].closed and hatched[0].source == "HATCH"


def test_libredwg_reader_reports_missing_optional_converter(monkeypatch):
    monkeypatch.delenv("LIBREDWG_CONVERTER", raising=False)
    monkeypatch.setattr("readers.libredwg_reader.shutil.which", lambda _: None)
    with pytest.raises(RuntimeError, match="LibreDWG"):
        LibreDwgReader().read("missing.dwg")
