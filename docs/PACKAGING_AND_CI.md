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

## Local quality checks

```bash
QT_QPA_PLATFORM=offscreen python -m pytest -q -rs
python -m compileall -q .
ruff check .
git diff --check
```

## GitHub Actions and stacked PRs

The CI workflow runs for pushes to `main`, the three active feature branches, corrective branches, and manual dispatch. Pull requests targeting `main`, `feature/duct-network-engine-implementation`, or `feature/supply-return-network-engine` are supported. It runs the Python 3.11 and 3.12 matrix, Qt offscreen tests, Ruff, compilation, isolated sdist/wheel builds, artifact-content checks, clean wheel installation, package imports, and non-GUI console-script smoke tests.

For the current stack, the bootstrap sequence is important: the workflow change must first be included in the PR #3 head branch so that PR #3 receives checks and PR #7 can inherit the workflow from its base branch. PR #8 then needs the same corrective commit propagated into the PR #7 branch before its checks can run. A local branch or commit is not evidence that GitHub Actions has run; verify actual check runs on each PR head after publishing the authorized branch updates.

This packaging/CI work does not alter HVAC sizing, airflow, supply/return semantics, CAD geometry, pressure calculations, or GUI engineering behavior.
