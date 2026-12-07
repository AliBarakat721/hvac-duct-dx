"""Smoke test for CADViewer imports from an installed wheel.

The CI packaging job runs this file with the repository root supplied through
``HVAC_DX_SOURCE_ROOT`` while its current directory is outside the checkout.
"""
from __future__ import annotations

import os
from pathlib import Path


def main() -> None:
    source_root = Path(os.environ["HVAC_DX_SOURCE_ROOT"]).resolve()
    fixture = source_root / "CADViewer_Enhanced_Final" / "sample_real_plan.dxf"
    assert fixture.is_file(), fixture

    import CADViewer_Enhanced_Final.main as packaged_main
    from CADViewer_Enhanced_Final.readers import open_drawing

    drawing = open_drawing(str(fixture))
    assert drawing is not None
    assert hasattr(packaged_main, "Main")
    assert drawing.layers


if __name__ == "__main__":
    main()
    print("Packaged CADViewer import and DXF smoke test passed")
