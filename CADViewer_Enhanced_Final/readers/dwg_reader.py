"""DWG: بنحوله لـ DXF بـ ODA File Converter (مجاني للاستخدام الداخلي) وبعدين نقراه."""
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
                "لازم تنزّل ODA File Converter وتثبته (أو تحط مساره في متغير ODA_CONVERTER).")
        with tempfile.TemporaryDirectory() as tin, tempfile.TemporaryDirectory() as tout:
            name = os.path.basename(filepath)
            shutil.copy(filepath, os.path.join(tin, name))
            # args: in_dir out_dir out_version out_type recurse audit [filter]
            subprocess.run([exe, tin, tout, "ACAD2018", "DXF", "0", "1", name],
                           check=True, timeout=120,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            dxf = os.path.join(tout, os.path.splitext(name)[0] + ".dxf")
            if not os.path.exists(dxf):
                raise RuntimeError("فشل تحويل ملف DWG.")
            drawing = DxfReader().read(dxf)
            drawing.path = filepath
            return drawing
