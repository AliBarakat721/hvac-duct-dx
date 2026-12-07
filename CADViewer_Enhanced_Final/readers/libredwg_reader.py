"""Optional automatic DWG fallback through LibreDWG command line tools."""
import os
import shutil
import subprocess
import tempfile

from .dxf_reader import DxfReader


def find_libredwg():
    configured = os.environ.get("LIBREDWG_CONVERTER")
    candidates = [configured, shutil.which("dwg2dxf"), shutil.which("dwgread")]
    return next((p for p in candidates if p and os.path.isfile(p)
                 and os.access(p, os.X_OK)), None)


class LibreDwgReader:
    extensions = (".dwg",)

    def read(self, filepath):
        converter = find_libredwg()
        if not converter:
            raise RuntimeError(
                "LibreDWG is not installed; install dwg2dxf or set LIBREDWG_CONVERTER.")

        with tempfile.TemporaryDirectory(prefix="cadviewer_dwg_") as tmp:
            output = os.path.join(
                tmp, os.path.splitext(os.path.basename(filepath))[0] + ".dxf")
            name = os.path.basename(converter).lower()
            if name == "dwg2dxf":
                commands = [[converter, "-o", output, filepath],
                            [converter, filepath, "-o", output]]
            else:
                commands = [[converter, filepath]]
            last_error = ""
            for command in commands:
                result = subprocess.run(command, text=True,
                                        stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, timeout=180)
                if result.returncode == 0 and os.path.exists(output):
                    break
                last_error = (result.stderr or result.stdout).strip()
            else:
                raise RuntimeError("LibreDWG conversion failed:  " + last_error)

            drawing = DxfReader().read(output)
            drawing.path = filepath
            return drawing
