import sys
from pathlib import Path

CADVIEWER_ROOT = str(Path(__file__).resolve().parents[1])
if CADVIEWER_ROOT not in sys.path:
    sys.path.append(CADVIEWER_ROOT)
