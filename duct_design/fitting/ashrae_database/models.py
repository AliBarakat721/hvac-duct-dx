"""Typed records and database path resolution for ASHRAE fittings."""
from __future__ import annotations
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

class AshraeDatabaseError(RuntimeError):
    """Database is missing, malformed, or contains unsupported source syntax."""


class AshraeEvaluationError(AshraeDatabaseError):
    """An ASHRAE equation could not be evaluated safely."""


_REQUIRED_TABLES = {
    "Menu", "Input", "Output", "Equation", "Constants",
    "TblFile", "TblBlock", "TblDataPoint",
}


@dataclass(frozen=True)
class AshraeInput:
    variable: str
    prompt: str
    ip_unit: str | None
    si_unit: str | None
    ip_default: float | None
    si_default: float | None
    ip_minimum: float | None
    ip_maximum: float | None
    si_minimum: float | None
    si_maximum: float | None


@dataclass(frozen=True)
class AshraeOutput:
    variable: str
    prompt: str
    ip_unit: str | None
    si_unit: str | None


@dataclass(frozen=True)
class AshraeFitting:
    key: str
    label: str
    title: str | None
    description: str | None
    path: tuple[str, ...]


@dataclass(frozen=True)
class AshraeEvaluation:
    fitting: AshraeFitting
    inputs: Mapping[str, float]
    outputs: Mapping[str, float]
    units: Mapping[str, str | None]
    coefficient_variable: str | None
    coefficient_value: float | None
    pressure_loss_variable: str | None
    pressure_loss_value: float | None
    source_version: str
    input_units: Mapping[str, str | None] | None = None
    unit_system: str = "IP"
    source_sha256: str | None = None
    source_import_revision: str | None = None


def default_database_path() -> Path | None:
    """Resolve an explicit override strictly, then packaged and user data."""
    override = os.environ.get("HVAC_DX_ASHRAE_FITTING_DB")
    if override:
        # An explicit path is authoritative. Falling back to a different
        # bundled database would silently ignore the operator's configuration.
        return Path(override).expanduser().resolve()

    package_data = Path(__file__).resolve().parent / "data" / "ashrae_duct.sqlite"
    root = Path(__file__).resolve().parents[3]
    candidates = (
        package_data,
        root / "data" / "ashrae_duct.sqlite",  # legacy source-tree install
        Path.home() / ".local" / "share" / "hvac-duct-dx" / "ashrae_duct.sqlite",
    )
    return next((path.resolve() for path in candidates if path.is_file()), None)
