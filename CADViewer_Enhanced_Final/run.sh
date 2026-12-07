#!/usr/bin/env bash
# Launch CADViewer Enhanced, creating/using a local virtual environment.
set -e
cd "$(dirname "$0")"

if [ -d ".venv" ]; then
    # shellcheck disable=SC1091
    source .venv/bin/activate
fi

python -c "import PySide6" 2>/dev/null || {
    echo "PySide6 is not installed. Run: pip install -r requirements.txt" >&2
    exit 1
}

exec python main.py "$@"
