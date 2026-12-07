"""Convert DWG to DXF with ODA File Converter, then read the DXF."""
import glob
import os
import shutil
import subprocess
import tempfile

from .dxf_reader import DxfReader

CANDIDATES = [
    r"C:\Program Files\ODA\ODAFileConverter*\ODAFileConverter.exe",
    "/usr/bin/ODAFileConverter",
    "/opt/ODAFileConverter*/ODAFileConverter",
    "/Applications/ODAFileConverter.app/Contents/MacOS/ODAFileConverter",
]


def find_converter():
    env = os.environ.get("ODA_CONVERTER")
    if env and os.path.exists(env):
        return env
    exe = shutil.which("ODAFileConverter")
    if exe:
        return exe
    for pattern in CANDIDATES:
        hits = glob.glob(pattern)
        if hits:
            return hits[0]
    return None


class DwgReader:
    extensions = (".dwg",)

    def read(self, filepath):
        exe = find_converter()
        if not exe:
            raise RuntimeError(
                "Install ODA File Converter or set its path in the ODA_CONVERTER variable.")
        with tempfile.TemporaryDirectory() as tin, tempfile.TemporaryDirectory() as tout:
            name = os.path.basename(filepath)
            shutil.copy(filepath, os.path.join(tin, name))
            # args: in_dir out_dir out_version out_type recurse audit [filter]
            subprocess.run([exe, tin, tout, "ACAD2018", "DXF", "0", "1", name],
                           check=True, timeout=120,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            dxf = os.path.join(tout, os.path.splitext(name)[0] + ".dxf")
            if not os.path.exists(dxf):
                raise RuntimeError("Failed to convert the DWG file.")
            drawing = DxfReader().read(dxf)
            drawing.path = filepath
            return drawing
