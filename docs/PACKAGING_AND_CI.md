# Packaging and CI

## Supported environments

HVAC Duct DX supports Python 3.11 and 3.12. Runtime dependencies are declared in `pyproject.toml`; `requirements.txt` mirrors the core runtime and development/test dependencies for a straightforward checkout-based setup. The `dev` extra includes the standards-compliant `build` frontend, pytest, and Ruff.

For local development:

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

For an editable package installation with development tools:

```bash
python -m pip install -e ".[dev]"
```

Optional OCR and room-3D features remain separate extras because of their large dependency footprints.

## Build and verify distributions

Use the normal isolated PEP 517 build path. Do not use `--no-build-isolation` for release verification:

```bash
rm -rf dist build
python -m build --sdist --wheel --outdir dist
```

The wheel and source distribution must contain all Python packages under `duct_design` and `hap`, including any nested package such as `duct_design.network` or `duct_design.cad`, plus `hap/resources/hvac_equipment.sqlite`.

To verify installation independently of the checkout:

```bash
python -m venv /tmp/hvac-duct-dx-wheel-check
/tmp/hvac-duct-dx-wheel-check/bin/python -m pip install dist/*.whl
cd /tmp
/tmp/hvac-duct-dx-wheel-check/bin/python -c \
  "import duct_design, duct_design.network, hap; from importlib.metadata import version; print(version('hvac-duct-dx'))"
```

The release-contract tests build both distributions in an isolated subprocess and inspect their contents. CI additionally installs the wheel into a clean virtual environment and imports the packaged modules outside the source tree.

### Clean-wheel GUI startup smoke test

The CI wheel-import check does not construct the desktop window. From the
repository root, this command builds a fresh environment, installs the wheel,
then launches and closes the actual main window from a temporary directory
outside the checkout:

```bash
REPO=$PWD
WHEEL=$(find "$REPO/dist" -maxdepth 1 -type f -name '*.whl' -print -quit)
WHEEL_ENV=$(mktemp -d /tmp/hvac-duct-dx-gui-venv.XXXXXX)
WORK_DIR=$(mktemp -d /tmp/hvac-duct-dx-gui.XXXXXX)
python -m venv "$WHEEL_ENV"
"$WHEEL_ENV/bin/python" -m pip install "$WHEEL"
cd "$WORK_DIR"
QT_QPA_PLATFORM=offscreen timeout 30s "$WHEEL_ENV/bin/python" -I - <<'PY'
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
import app_meta
import main

app = QApplication([])
window = main.App()
window.show()
app.processEvents()
assert window.isVisible(), "Main window did not show"
print(f"Opened HVAC Duct DX {app_meta.__version__}")
QTimer.singleShot(300, window.close)
result = app.exec()
assert not window.isVisible(), "Main window did not close"
print(f"GUI startup/close passed; QApplication exit={result}")
PY
```

This is an offscreen startup smoke test, not a manual GUI review, a project-data
round trip, or engineering validation.

## Dependency reproducibility proposal

The current dependency declarations use ranges rather than a lock. In
particular, `ezdxf>=1.2,<2` permits later 1.x API changes. A proposed follow-up
is a committed `uv.lock` covering the supported Python 3.11/3.12 range and
platform-specific wheels. It should lock the transitive dependency graph and
artifact hashes, including the exact `ezdxf` release; CI should use
`uv sync --locked --extra dev` on both matrix versions. The current local
environment resolved `ezdxf 1.4.5`, but this review does not change dependency
versions or treat that local resolution as the final lock. Add the lock only
after running the complete Python 3.11/3.12 matrix against it.

## Local quality checks

```bash
QT_QPA_PLATFORM=offscreen python -m pytest -q -rs
python -m compileall -q -x '(^|/)(\.venv|build|dist|\.git)(/|$)' .
ruff check .
git diff --check
```

## GitHub Actions trigger policy

The CI workflow runs on pushes to `main`, all pull-request events (there is no
base-branch filter), and manual dispatch. Pushes to other branches do not run
CI until a pull request is opened or the workflow is manually dispatched. This
is a deliberate policy choice to avoid duplicate push runs on feature branches;
it means a branch push alone is not checked. The Python 3.11 and 3.12 matrix
runs Qt offscreen tests, Ruff, compilation, isolated sdist/wheel builds,
artifact-content checks, clean wheel installation, package imports, and
non-GUI console-script smoke tests. The CI wheel test currently verifies
imports; use the clean-wheel GUI startup smoke test above to verify actual
window construction and shutdown.

A local branch or commit is not evidence that GitHub Actions has run; verify
the completed check run and matrix results for the exact PR head SHA.

This packaging/CI work does not alter HVAC sizing, airflow, supply/return semantics, CAD geometry, pressure calculations, or GUI engineering behavior.
