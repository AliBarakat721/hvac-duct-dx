"""Catalog-driven diffuser selection service for Phase 4.

The service consumes an explicit room allocation, never the room load as an
implicit substitute. Catalog records are supplied through a registry, so adding
or disabling a diffuser catalog does not require changes to this engine.
"""
from __future__ import annotations

import hashlib
import math
import re
import sqlite3
from importlib.resources import files
from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping

from calculation_context import CalculationContext
from catalog.approval import CatalogApprovalLedger, dataset_fingerprint as compute_dataset_fingerprint
from catalog.review_status import OWNER_REVIEWED_FAMILIES
from integration.dependency_invalidation import fingerprint

from .models import (
    DiffuserSelectionRequest,
    DiffuserSelectionResult,
    DiffuserSelectionStatus,
)
from .pressure_policy import (
    PressureBasis,
    PressureLimitMode,
    assess_pressure,
)


@dataclass(frozen=True)
class DiffuserCatalog:
    catalog_id: str
    manufacturer: str
    version: str
    records: tuple[Mapping[str, Any], ...]
    enabled: bool = True
    source_file: str | None = None
    source_sha256: str | None = None
    source_revision: str | None = None
    source_bytes: bytes | None = None
    dataset_fingerprint: str | None = None
    source_dataset: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.source_dataset is not None:
            computed = compute_dataset_fingerprint(self.source_dataset)
            if self.dataset_fingerprint is not None and self.dataset_fingerprint != computed:
                raise ValueError("dataset_fingerprint does not match source_dataset")
            object.__setattr__(self, "dataset_fingerprint", computed)
        if self.source_bytes is not None and (not isinstance(self.source_bytes, bytes) or not self.source_bytes):
            raise ValueError("source_bytes must be the exact non-empty source archive bytes")


class DiffuserCatalogRegistry:
    """Small data-driven registry for diffuser records and versions."""

    def __init__(self, catalogs: Iterable[DiffuserCatalog] = ()) -> None:
        self._catalogs: dict[tuple[str, str], DiffuserCatalog] = {}
        for catalog in catalogs:
            self.register(catalog)

    def register(self, catalog: DiffuserCatalog, *, replace_existing: bool = False) -> None:
        if not catalog.catalog_id.strip() or not catalog.version.strip():
            raise ValueError("catalog_id and version must be non-empty")
        key = (catalog.catalog_id, catalog.version)
        if key in self._catalogs and not replace_existing:
            raise ValueError(f"diffuser catalog {catalog.catalog_id}:{catalog.version} already exists")
        self._catalogs[key] = catalog

    def unregister(self, catalog_id: str, version: str | None = None) -> None:
        keys = [key for key in self._catalogs if key[0] == catalog_id and (version is None or key[1] == version)]
        for key in keys:
            del self._catalogs[key]

    def set_enabled(self, catalog_id: str, enabled: bool, *, version: str | None = None) -> None:
        matches = [key for key in self._catalogs if key[0] == catalog_id and (version is None or key[1] == version)]
        if not matches:
            raise KeyError(f"unknown diffuser catalog {catalog_id!r}")
        for key in matches:
            catalog = self._catalogs[key]
            self._catalogs[key] = replace(catalog, enabled=bool(enabled))

    def get(self, catalog_id: str, version: str | None = None) -> DiffuserCatalog:
        matches = [catalog for (cid, _), catalog in self._catalogs.items() if cid == catalog_id]
        if version is not None:
            try:
                return self._catalogs[(catalog_id, version)]
            except KeyError as exc:
                raise KeyError(f"unknown diffuser catalog {catalog_id}:{version}") from exc
        if not matches:
            raise KeyError(f"unknown diffuser catalog {catalog_id!r}")
        return sorted(matches, key=lambda item: item.version)[-1]

    def list(self, *, enabled_only: bool = True) -> tuple[DiffuserCatalog, ...]:
        values = [catalog for catalog in self._catalogs.values() if not enabled_only or catalog.enabled]
        return tuple(sorted(values, key=lambda item: (item.catalog_id, item.version)))


_SCD12_THROW_FACTOR_RANGES = {
    "1-way": (1.40, 1.50),
    "2-way-opposed": (1.20, 1.30),
    "2-way-corner": (1.20, 1.30),
    "3-way": (1.10, 1.20),
    "4-way": (1.00, 1.00),
}


def _parse_scd3_throw_points(points: Any) -> dict[str, float] | None:
    """Preserve the printed 0.25/0.10 m/s throw points without rounding to 50 FPM."""
    if not isinstance(points, (list, tuple)):
        return None
    parsed: dict[str, float] = {}
    for point in points:
        if not isinstance(point, Mapping):
            continue
        try:
            velocity = float(point.get("terminal_velocity_value"))
            distance = float(point.get("distance_value"))
        except (TypeError, ValueError):
            continue
        if (
            point.get("terminal_velocity_unit") != "m/s"
            or point.get("distance_unit") != "m"
            or not math.isfinite(velocity) or not math.isfinite(distance)
            or distance <= 0
        ):
            continue
        if math.isclose(velocity, 0.25, rel_tol=0.0, abs_tol=1e-9):
            parsed["0.25"] = distance
        elif math.isclose(velocity, 0.10, rel_tol=0.0, abs_tol=1e-9):
            parsed["0.10"] = distance
    return parsed if "0.25" in parsed and "0.10" in parsed else None


def _parse_owner_reviewed_scd12_throw(label: Any) -> dict[str, float] | None:
    """Map the owner-confirmed three-part SCD1/SCD2 label to 150/100/50 FPM."""
    if not isinstance(label, str):
        return None
    match = re.fullmatch(
        r"\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)"
        r"\s*-\s*(\d+(?:\.\d+)?)\s*",
        label,
    )
    if match is None:
        return None
    values = tuple(float(value) for value in match.groups())
    if any(not math.isfinite(value) or value <= 0 for value in values):
        return None
    return {
        "150.0": values[0],
        "100.0": values[1],
        "50.0": values[2],
    }


def _al_andalosia_2026_selection_records() -> tuple[Mapping[str, Any], ...]:
    """Normalize source fields for review without promoting them to candidates.

    Raw NC/throw labels and source coordinates are retained. Unknown units,
    ambiguous throw labels, and non-numeric NC labels are never guessed.
    """
    from catalog.al_andalosia_2026 import load_packaged_catalog
    from catalog.review_status import OWNER_REVIEWED_FAMILIES

    dataset, _manifest = load_packaged_catalog()
    records: list[Mapping[str, Any]] = []
    for point in dataset.get("operating_points", []):
        airflow = _number(point.get("airflow_value"))
        airflow_unit = point.get("airflow_unit")
        airflow_cfm = (
            airflow if airflow_unit == "CFM"
            else airflow * 0.588577779 if airflow is not None and airflow_unit == "m3/h"
            else None
        )
        pressure = _number(point.get("pressure_value"))
        pressure_unit = point.get("pressure_unit")
        pressure_inwg = (
            pressure if pressure_unit == "in.wg"
            else pressure * 0.0040146307866
            if pressure is not None and pressure_unit == "Pa"
            else None
        )
        sound = point.get("sound_value")
        nc_numeric = _number(sound) if point.get("sound_metric") == "NC" else None
        source = point.get("source") or {}
        family = point.get("family")
        throw_label = point.get("throw_label")
        owner_reviewed_throw = (
            _parse_owner_reviewed_scd12_throw(throw_label)
            if family == "square_scd1_scd2_supply" else None
        )
        throw_points = point.get("throw_points")
        owner_reviewed_scd3_throw = (
            _parse_scd3_throw_points(throw_points)
            if family == "square_scd3" else None
        )
        # Keep the review predicate local and explicit before it is used to
        # qualify pressure-basis provenance below.
        source_data_user_reviewed = family in OWNER_REVIEWED_FAMILIES
        records.append({
            "model_id": point.get("model_id"),
            "family": family,
            "variant": point.get("variant"),
            "neck_size": point.get("size_label"),
            "neck_velocity_fpm": (
                _number(point.get("neck_velocity_value"))
                if point.get("neck_velocity_unit") == "FPM"
                else _number(point.get("neck_velocity_value")) * 196.8503937008
                if point.get("neck_velocity_unit") == "m/s" and _number(point.get("neck_velocity_value")) is not None
                else None
            ),
            "an_ft2": _number(point.get("an_value")) if point.get("an_unit") == "ft2" else None,
            "ak_ft2": _number(point.get("ak_value")) if point.get("ak_unit") == "ft2" else None,
            "velocity_pressure_inwg": (
                _number(point.get("velocity_pressure_value"))
                if point.get("velocity_pressure_unit") == "in.wg"
                else _number(point.get("velocity_pressure_value")) * 0.0040146307866
                if point.get("velocity_pressure_unit") == "Pa" and _number(point.get("velocity_pressure_value")) is not None
                else None
            ),
            "pressure_basis": point.get("pressure_basis"),
            "airflow_cfm": airflow_cfm,
            "airflow_basis": point.get("airflow_basis"),
            "total_pressure_inwg": pressure_inwg
                if point.get("pressure_basis") == "total_pressure" else None,
            "static_pressure_inwg": pressure_inwg
                if point.get("pressure_basis") == "static_pressure" else None,
            "pressure_loss_inwg": pressure_inwg
                if point.get("pressure_basis") == "pressure_loss" else None,
            "pressure_sign_convention": point.get("pressure_sign_convention"),
            "static_pressure_basis_verified": point.get("static_pressure_basis_verified") is True,
            "pressure_loss_basis_verified": (
                point.get("pressure_loss_basis_verified") is True
                or (
                    point.get("pressure_basis") == "pressure_loss"
                    and source_data_user_reviewed
                    and family in OWNER_REVIEWED_FAMILIES
                )
            ),
            "pressure_loss_basis_review_status": (
                "owner_reviewed"
                if point.get("pressure_basis") == "pressure_loss"
                and source_data_user_reviewed
                and family in OWNER_REVIEWED_FAMILIES
                else None
            ),

            "nc_numeric": nc_numeric,
            "nc_label": str(sound) if sound is not None else None,
            "throw_max_ft": None,
            "throw_label": throw_label,
            "throw_profile_points_ft": owner_reviewed_throw,
            "throw_t150_ft": owner_reviewed_throw.get("150.0") if owner_reviewed_throw else None,
            "throw_t100_ft": owner_reviewed_throw.get("100.0") if owner_reviewed_throw else None,
            "throw_t50_ft": owner_reviewed_throw.get("50.0") if owner_reviewed_throw else None,
            "throw_t025_m": owner_reviewed_scd3_throw.get("0.25") if owner_reviewed_scd3_throw else None,
            "throw_t010_m": owner_reviewed_scd3_throw.get("0.10") if owner_reviewed_scd3_throw else None,
            "throw_profile_points_m": owner_reviewed_scd3_throw,
            "throw_direction_factor_ranges": (
                {key: {"min": value[0], "max": value[1]}
                 for key, value in _SCD12_THROW_FACTOR_RANGES.items()}
                if owner_reviewed_throw else None
            ),
            "throw_profile_status": (
                "owner_reviewed"
                if owner_reviewed_throw or owner_reviewed_scd3_throw else "not_verified"
            ),
            "throw_profile_review_basis": (
                "user_confirmed_T150_T100_T50_label_order_and_direction_factor_ranges"
                if owner_reviewed_throw else
                "owner_reviewed_printed_0.25m_s_and_0.10m_s_throw_points"
                if owner_reviewed_scd3_throw else None
            ),
            "source_throw_points": list(throw_points or ()),
            "verification_status": point.get("verification_status"),
            "source_data_user_reviewed": source_data_user_reviewed,
            "family_engine_approved": point.get("family_engine_approved") is True,
            "nc_basis_verified": False,
            "throw_basis_verified": False,
            "catalog_ak_raw_ft2": _number(point.get("ak_value")),
            "calculator_ak_ft2": None,
            "source_pdf": source.get("pdf_filename"),
            "source_pdf_sha256": source.get("pdf_sha256"),
            "source_pdf_page": source.get("pdf_page"),
            "source_printed_page": source.get("printed_page"),
            "source_table_id": source.get("table_id"),
            "source_row_id": source.get("row_id"),
            "automatic_selection_approved": point.get("automatic_selection_approved") is True,
            "raw_values": dict(point.get("raw_values") or {}),
            "source_notes": point.get("notes"),
        })
    return tuple(records)


def default_diffuser_registry() -> DiffuserCatalogRegistry:
    """Build the shipped registry; the 2026 source is reviewable but disabled."""
    from diffuser_catalog_records import operating_points
    from catalog.al_andalosia_2026 import load_packaged_catalog

    records = tuple(point.__dict__ for point in operating_points())
    dataset, manifest = load_packaged_catalog()
    source_records = _al_andalosia_2026_selection_records()
    archive = manifest.get("source_archive") or {}
    archive_name = str(archive.get("filename") or "")
    archive_resource = files("catalog").joinpath(
        "manufacturers", "al_andalosia", "2026", archive_name
    ) if archive_name else None
    source_bytes = (
        archive_resource.read_bytes()
        if archive_resource is not None and archive_resource.is_file()
        else None
    )
    source_digest = hashlib.sha256(source_bytes).hexdigest() if source_bytes is not None else None
    declared_digest = str(archive.get("sha256") or "").strip().lower()
    if source_digest is not None and declared_digest and source_digest != declared_digest:
        source_bytes = None
        source_digest = None
    normalized_fingerprint = compute_dataset_fingerprint(dataset)
    return DiffuserCatalogRegistry((
        DiffuserCatalog(
            catalog_id="al_andalosia_diffusers", manufacturer="Al-Andalosia", version="1",
            records=records, source_file="diffuser_catalog_records.py",
        ),
        DiffuserCatalog(
            catalog_id="al_andalosia_air_outlets_2026",
            manufacturer="Al-Andalosia",
            version=str(dataset.get("version") or "2026.12.21"),
            records=source_records,
            enabled=False,
            source_file="catalog/manufacturers/al_andalosia/2026/operating_points.json",
            source_sha256=source_digest,
            source_revision=str(manifest.get("catalog_version") or dataset.get("version") or ""),
            source_bytes=source_bytes,
            dataset_fingerprint=normalized_fingerprint,
            source_dataset=dataset,
        ),
    ))


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _neck_number(value: Any) -> float | None:
    match = re.search(r"\d+(?:\.\d+)?", str(value or ""))
    return float(match.group()) if match else None


def _catalog_pressure_basis(record: Mapping[str, Any]) -> str | None:
    """Resolve the pressure field from the catalog's declared source basis."""
    source_basis = str(record.get("pressure_basis") or "").strip().casefold()
    mapping = {
        "total_pressure": PressureBasis.TOTAL.value,
        "total": PressureBasis.TOTAL.value,
        "static_pressure": PressureBasis.STATIC.value,
        "static": PressureBasis.STATIC.value,
        "pressure_loss": PressureBasis.PRESSURE_LOSS.value,
    }
    if source_basis in mapping:
        return mapping[source_basis]
    if not source_basis and record.get("total_pressure_inwg") is not None:
        return PressureBasis.TOTAL.value
    return None


def _operating_point_quality_issues(
    record: Mapping[str, Any], request: DiffuserSelectionRequest,
    *, pressure_basis: str | None = None, require_pressure: bool = True,
    allow_owner_reviewed_preliminary: bool = False,
) -> tuple[str, ...]:
    """Return fail-closed quality blockers for an automatically used point."""
    issues: list[str] = []
    status = str(record.get("verification_status") or "").strip().casefold()
    owner_reviewed_preliminary = bool(
        allow_owner_reviewed_preliminary
        and status == "owner_reviewed"
        and record.get("preliminary_selection_eligible") is True
        and record.get("source_data_user_reviewed") is True
    )
    if not owner_reviewed_preliminary:
        if status != "verified":
            issues.append(
                f"verification_status={status or 'missing'!r} is not approved for automatic selection"
            )
        if record.get("automatic_selection_approved") is not True:
            issues.append("automatic_selection_approved is not explicitly true")
        if record.get("family_engine_approved") is not True:
            issues.append("family_engine_approved is not explicitly true")
    flow = _number(record.get("airflow_cfm"))
    if flow is None or flow <= 0:
        issues.append("catalog airflow is missing or invalid")
    if require_pressure:
        from .pressure_policy import pressure_value_for_basis
        resolved_basis = pressure_basis or _catalog_pressure_basis(record)
        if resolved_basis is None or pressure_value_for_basis(record, resolved_basis) is None:
            basis_label = resolved_basis or "requested"
            issues.append(
                f"{basis_label.replace('_', ' ')} pressure is missing, invalid, or unverified"
            )
    if request.max_nc is not None:
        nc = _number(record.get("nc_numeric"))
        if nc is None:
            issues.append("a numeric NC value is required by the requested NC limit")
        if record.get("nc_basis_verified") is not True:
            issues.append("the catalog NC basis is not verified for automatic filtering")
    if request.required_throw_ft is not None:
        throw = _number(record.get("throw_max_ft"))
        if throw is None:
            issues.append("catalog throw is missing or invalid")
        if record.get("throw_basis_verified") is not True:
            issues.append("the catalog throw definition is not verified for automatic filtering")
    raw_ak = _number(record.get("catalog_ak_raw_ft2"))
    calculator_ak = _number(record.get("calculator_ak_ft2"))
    if (raw_ak is not None and calculator_ak is not None
            and not math.isclose(raw_ak, calculator_ak, rel_tol=0.0, abs_tol=1e-9)):
        issues.append("catalog AK conflicts with legacy metadata and must be reconciled")
    family = str(record.get("family") or "")
    if family in {"3SCD", "4SCD"} and record.get("directional_flow_cfm_each") is None:
        issues.append("directional airflow data required for this square diffuser are missing")
    return tuple(issues)


def _has_duplicate_operating_flows(records: Iterable[Mapping[str, Any]]) -> bool:
    """Reject a curve whose same-flow rows are ambiguous after curve partitioning."""
    flows = sorted(
        flow for record in records
        if (flow := _number(record.get("airflow_cfm"))) is not None and flow > 0
    )
    return any(
        math.isclose(left, right, rel_tol=0.0, abs_tol=1e-9)
        for left, right in zip(flows, flows[1:])
    )


def _operating_point_at_flow(
    records: Iterable[Mapping[str, Any]], target_cfm: float,
) -> tuple[dict[str, Any], float, float, float, tuple[Mapping[str, Any], ...]] | None:
    """Return an exact/interpolated point and its catalog bracket/rated capacity.

    Numeric performance fields are linearly interpolated only between adjacent
    points for the same model curve. Requests outside the curve are not
    extrapolated. The upper bracket remains the rated catalog capacity.
    """
    points = sorted(
        ((flow, record) for record in records
         if (flow := _number(record.get("airflow_cfm"))) is not None and flow > 0),
        key=lambda item: item[0],
    )
    if not points:
        return None
    for flow, record in points:
        if math.isclose(flow, target_cfm, rel_tol=0.0, abs_tol=1e-9):
            exact = dict(record)
            exact["airflow_cfm"] = target_cfm
            return exact, flow, flow, flow, (record,)
    for (low_flow, low), (high_flow, high) in zip(points, points[1:]):
        if low_flow < target_cfm < high_flow:
            fraction = (target_cfm - low_flow) / (high_flow - low_flow)
            point = dict(low)
            for field in (
                "total_pressure_inwg", "static_pressure_inwg", "pressure_loss_inwg",
                "throw_min_ft", "throw_max_ft", "throw_t150_ft", "throw_t100_ft",
                "throw_t50_ft", "throw_t025_m", "throw_t010_m",
                "neck_velocity_fpm", "calculator_airflow_cfm",
            ):
                low_value = _number(low.get(field))
                high_value = _number(high.get(field))
                point[field] = (
                    low_value + fraction * (high_value - low_value)
                    if low_value is not None and high_value is not None else None
                )
            point["airflow_cfm"] = target_cfm
            # An interpolated point is only as trustworthy as both endpoints.
            # Never inherit approval/verification from the lower endpoint alone.
            point["automatic_selection_approved"] = (
                low.get("automatic_selection_approved") is True
                and high.get("automatic_selection_approved") is True
            )
            point["family_engine_approved"] = (
                low.get("family_engine_approved") is True
                and high.get("family_engine_approved") is True
            )
            point["verification_status"] = (
                "verified"
                if str(low.get("verification_status") or "").strip().casefold() == "verified"
                and str(high.get("verification_status") or "").strip().casefold() == "verified"
                else "unverified"
            )
            point["nc_basis_verified"] = (
                low.get("nc_basis_verified") is True
                and high.get("nc_basis_verified") is True
            )
            point["throw_basis_verified"] = (
                low.get("throw_basis_verified") is True
                and high.get("throw_basis_verified") is True
            )
            point["throw_profile_status"] = (
                "owner_reviewed"
                if low.get("throw_profile_status") == "owner_reviewed"
                and high.get("throw_profile_status") == "owner_reviewed"
                else "not_verified"
            )
            point["throw_profile_points_ft"] = (
                {
                    "150.0": point.get("throw_t150_ft"),
                    "100.0": point.get("throw_t100_ft"),
                    "50.0": point.get("throw_t50_ft"),
                }
                if point.get("throw_profile_status") == "owner_reviewed" else None
            )
            point["throw_profile_points_m"] = (
                {
                    "0.25": point.get("throw_t025_m"),
                    "0.10": point.get("throw_t010_m"),
                }
                if point.get("throw_profile_status") == "owner_reviewed"
                and point.get("throw_t025_m") is not None
                else None
            )
            point["throw_profile_source_bracket"] = tuple(
                {
                    "airflow_cfm": source_point.get("airflow_cfm"),
                    "source_pdf": source_point.get("source_pdf"),
                    "source_pdf_sha256": source_point.get("source_pdf_sha256"),
                    "source_pdf_page": source_point.get("source_pdf_page"),
                    "source_printed_page": source_point.get("source_printed_page"),
                    "source_table_id": source_point.get("source_table_id"),
                    "source_row_id": source_point.get("source_row_id"),
                    "throw_label": source_point.get("throw_label"),
                    "throw_points": source_point.get("source_throw_points"),
                }
                for source_point in (low, high)
            )
            point["interpolation_approval_policy"] = "both_bracketing_operating_points_must_be_approved"
            # NC is not linearly interpolated: it is logarithmic/acoustic and
            # vendor ratings are reported as bands. Use the worse (higher)
            # verified endpoint as a conservative screening value.
            low_nc = _number(low.get("nc_numeric"))
            high_nc = _number(high.get("nc_numeric"))
            point["nc_numeric"] = (
                max(low_nc, high_nc)
                if low_nc is not None and high_nc is not None else None
            )
            point["nc_label"] = high.get("nc_label", low.get("nc_label"))
            point["nc_interpolation_policy"] = "maximum_verified_bracket_endpoint"
            point["static_pressure_basis_verified"] = (
                low.get("static_pressure_basis_verified") is True
                and high.get("static_pressure_basis_verified") is True
            )
            point["pressure_loss_basis_verified"] = (
                low.get("pressure_loss_basis_verified") is True
                and high.get("pressure_loss_basis_verified") is True
            )
            point["nc_bracket_values"] = [low_nc, high_nc]
            point["curve_bracket_cfm"] = [low_flow, high_flow]
            point["interpolation_fraction"] = fraction
            return point, high_flow, low_flow, high_flow, (low, high)
    return None


def request_from_equipment(
    *, room_id: str, equipment: Mapping[str, Any], room_airflow_cfm: float,
    equipment_id: str | None = None, **kwargs: Any,
) -> DiffuserSelectionRequest:
    """Create a request from a confirmed-equipment/downstream contract."""
    rated = equipment.get("rated_airflow_cfm", equipment.get("equipment_airflow_cfm"))
    selected_id = equipment_id or equipment.get("selected_equipment_id", equipment.get("equipment_id"))
    if _number(rated) is None:
        raise ValueError("equipment contract must include a finite positive airflow")
    if _number(room_airflow_cfm) is None:
        raise ValueError("room_airflow_cfm must be finite")
    return DiffuserSelectionRequest(
        room_id=room_id, equipment_id=str(selected_id or ""),
        room_airflow_cfm=float(room_airflow_cfm), equipment_airflow_cfm=float(rated), **kwargs,
    )


class DiffuserSelectionService:
    """Pure selection engine over registered diffuser operating points."""

    def __init__(
        self, registry: DiffuserCatalogRegistry | None = None, *,
        approval_connection: sqlite3.Connection | None = None,
        approval_ledger: CatalogApprovalLedger | None = None,
    ) -> None:
        if approval_connection is not None and approval_ledger is not None:
            raise ValueError("Pass approval_connection or approval_ledger, not both.")
        self.registry = registry or default_diffuser_registry()
        self.approval_ledger = (
            approval_ledger if approval_ledger is not None
            else CatalogApprovalLedger(approval_connection) if approval_connection is not None
            else None
        )

    def select(
        self,
        request: DiffuserSelectionRequest,
        *,
        room_registry: Any | None = None,
        project_key: str | None = None,
        calculation_context: CalculationContext | None = None,
        expected_system_id: str | None = None,
    ) -> DiffuserSelectionResult:
        """Select a diffuser only after canonical-room readiness validation."""
        invalid = self._validate_request(request)
        if invalid:
            status = (
                DiffuserSelectionStatus.AIRFLOW_MISMATCH
                if any("room airflow allocation exceeds equipment airflow" in item
                       for item in invalid)
                else DiffuserSelectionStatus.INVALID_REQUEST
            )
            return self._rejected(request, status, invalid)

        pressure_mode = request.pressure_limit_mode or (
            PressureLimitMode.HARD_LIMIT.value
            if request.max_pressure_drop_inwg is not None
            else PressureLimitMode.UNSPECIFIED.value
        )
        request_system_id = request.metadata.get("system_id")
        if expected_system_id is not None and (
                str(request_system_id or "").strip() != str(expected_system_id).strip()):
            raise ValueError(
                "diffuser request system_id does not match expected_system_id")
        if calculation_context is not None:
            if room_registry is not None or project_key is not None:
                raise ValueError("Use calculation_context instead of separate registry arguments.")
            calculation_context.require_ready(
                request.room_id,
                expected_system_id=str(request_system_id) if request_system_id else None,
            )
        elif room_registry is not None:
            # Supplying a registry is an explicit canonical-project boundary.
            # An empty registry must fail closed rather than silently authorize
            # a legacy/unregistered room calculation.
            room_registry.require_ready_for_calculation(
                request.room_id,
                expected_system_id=str(request_system_id) if request_system_id else None,
                expected_project_key=project_key,
            )
        catalogs = self.registry.list(enabled_only=False)
        catalogs = tuple(
            catalog for catalog in catalogs
            if catalog.enabled or (
                catalog.catalog_id == "al_andalosia_air_outlets_2026"
                and self.approval_ledger is not None
            )
        )
        if request.catalog_id:
            catalogs = tuple(catalog for catalog in catalogs if catalog.catalog_id == request.catalog_id)
        if not catalogs:
            return self._rejected(request, DiffuserSelectionStatus.NO_CANDIDATE,
                                  ["no enabled diffuser catalog matches the request"])

        rejected: list[str] = []
        pressure_rejections: set[str] = set()
        candidates: list[
            tuple[tuple[float, ...], DiffuserCatalog, Mapping[str, Any], int, float]
        ] = []
        outside_curve = False
        quality_rejections: set[str] = set()
        max_quantity = max(request.quantity, request.max_quantity if request.allow_additional_diffusers else request.quantity)
        for catalog in catalogs:
            curves: dict[tuple[str, str, str, str], list[Mapping[str, Any]]] = {}
            for record in catalog.records:
                if request.family and str(record.get("family")) != request.family:
                    continue
                if request.diffuser_type == "return" and "return" not in str(record.get("family", "")).lower():
                    continue
                if request.diffuser_type != "return" and "return" in str(record.get("family", "")).lower():
                    continue
                if request.neck_size and str(record.get("neck_size")) != request.neck_size:
                    continue
                source_value = record.get("source")
                source = source_value if isinstance(source_value, Mapping) else {}
                key = (
                    str(record.get("model_id") or ""),
                    str(record.get("family") or ""),
                    str(record.get("variant") or ""),
                    str(record.get("neck_size") or ""),
                    str(record.get("throw_direction") or ""),
                    str(record.get("pressure_basis") or ""),
                    str(record.get("airflow_basis") or ""),
                    str(record.get("operating_condition") or ""),
                    str(source.get("table_id") or record.get("source_table_id") or ""),
                    str(source.get("pdf_sha256") or record.get("source_pdf_sha256") or ""),
                )
                curves.setdefault(key, []).append(record)
            for curve in curves.values():
                if _has_duplicate_operating_flows(curve):
                    model = str(curve[0].get("model_id") or "unknown model")
                    quality_rejections.add(
                        f"{model}: duplicate airflow operating points remain "
                        "ambiguous within one source/variant curve"
                    )
                    continue
                for quantity in range(request.quantity, max_quantity + 1):
                    per_diffuser = request.room_airflow_cfm / quantity
                    operating_point = _operating_point_at_flow(curve, per_diffuser)
                    if operating_point is None:
                        outside_curve = True
                        continue
                    record, catalog_capacity, low_flow, high_flow, source_points = operating_point
                    if catalog.catalog_id == "al_andalosia_air_outlets_2026":
                        source_registered = bool(
                            self.approval_ledger is not None
                            and catalog.source_revision
                            and catalog.dataset_fingerprint
                            and catalog.source_dataset is not None
                            and compute_dataset_fingerprint(catalog.source_dataset) == catalog.dataset_fingerprint
                            and self.approval_ledger.is_source_registered(
                                catalog_id=catalog.catalog_id,
                                source_revision=catalog.source_revision,
                                source_bytes=None,
                                dataset=catalog.source_dataset,
                            )
                        )
                        ledger_approved = bool(
                            source_registered
                            and self.approval_ledger is not None
                            and self.approval_ledger.is_approved_for_selection(
                                catalog_id=catalog.catalog_id,
                                family=str(record.get("family") or ""),
                                source_revision=catalog.source_revision,
                                source_bytes=None,
                                dataset=catalog.source_dataset,
                            )
                        )
                        if ledger_approved:
                            def apply_ledger_state(item: Mapping[str, Any]) -> dict[str, Any]:
                                return {
                                    **dict(item),
                                    "source_verification_status": item.get("verification_status"),
                                    "verification_status": "verified",
                                    "automatic_selection_approved": True,
                                    "family_engine_approved": True,
                                    "pressure_loss_basis_verified": (
                                        item.get("pressure_basis") == "pressure_loss"
                                        or item.get("pressure_loss_basis_verified") is True
                                    ),
                                    "preliminary_selection_eligible": False,
                                    "approval_status": "ENGINEERING_APPROVED",
                                    "selection_authority": "source_bound_manufacturer_verified",
                                }
                            record = apply_ledger_state(record)
                            source_points = tuple(apply_ledger_state(point) for point in source_points)
                        elif (
                            source_registered
                            and str(record.get("family") or "") in OWNER_REVIEWED_FAMILIES
                            and record.get("source_data_user_reviewed") is True
                        ):
                            def apply_preliminary_state(item: Mapping[str, Any]) -> dict[str, Any]:
                                return {
                                    **dict(item),
                                    "source_verification_status": item.get("verification_status"),
                                    "verification_status": "owner_reviewed",
                                    "automatic_selection_approved": False,
                                    "family_engine_approved": False,
                                    "pressure_loss_basis_verified": (
                                        item.get("pressure_loss_basis_verified") is True
                                        or (
                                            item.get("pressure_basis") == "pressure_loss"
                                            and item.get("source_data_user_reviewed") is True
                                        )
                                    ),
                                    "pressure_loss_basis_review_status": (
                                        "owner_reviewed"
                                        if item.get("pressure_basis") == "pressure_loss"
                                        and item.get("source_data_user_reviewed") is True
                                        else item.get("pressure_loss_basis_review_status")
                                    ),
                                    "preliminary_selection_eligible": True,
                                    "approval_status": "PRELIMINARY",
                                    "selection_authority": "owner_reviewed_preliminary",
                                }
                            record = apply_preliminary_state(record)
                            source_points = tuple(
                                apply_preliminary_state(point) for point in source_points
                            )
                        else:
                            quality_rejections.add(
                                f"{record.get('model_id', 'unknown model')}: "
                                "the exact source archive is not registered, or this family "
                                "has no owner-reviewed preliminary-use authority and no "
                                "independent supplier/engineering approval"
                            )
                            continue
                    assessment_basis = (
                        request.pressure_basis
                        if pressure_mode != PressureLimitMode.UNSPECIFIED.value
                        else _catalog_pressure_basis(record)
                    )
                    quality_records = (record, *source_points)
                    quality_issues = tuple(dict.fromkeys(
                        issue
                        for quality_record in quality_records
                        for issue in _operating_point_quality_issues(
                            quality_record, request,
                            pressure_basis=(
                                request.pressure_basis
                                if pressure_mode != PressureLimitMode.UNSPECIFIED.value
                                else _catalog_pressure_basis(quality_record)
                            ),
                            require_pressure=pressure_mode != PressureLimitMode.PREFERENCE.value,
                            allow_owner_reviewed_preliminary=True,
                        )
                    ))
                    if quality_issues:
                        model = str(record.get("model_id") or "unknown model")
                        quality_rejections.add(
                            f"{model} at {per_diffuser:g} CFM: "
                            + "; ".join(dict.fromkeys(quality_issues))
                        )
                        continue
                    pressure_assessment = assess_pressure(
                        record,
                        basis=assessment_basis or request.pressure_basis,
                        mode=pressure_mode,
                        limit_inwg=request.max_pressure_drop_inwg,
                    )
                    if pressure_assessment.rejection_reason:
                        pressure_rejections.add(
                            f"{record.get('model_id', 'unknown model')} at "
                            f"{per_diffuser:g} CFM: {pressure_assessment.rejection_reason}"
                        )
                        continue
                    nc = _number(record.get("nc_numeric"))
                    throw_max = _number(record.get("throw_max_ft"))
                    if request.max_nc is not None and (nc is None or nc > request.max_nc):
                        continue
                    if request.required_throw_ft is not None and (
                            throw_max is None or throw_max < request.required_throw_ft):
                        continue
                    neck = _neck_number(record.get("neck_size"))
                    score = (
                        float(quantity),
                        max(0.0, catalog_capacity - per_diffuser),
                        pressure_assessment.ranking_value,
                        nc if nc is not None else float("inf"),
                        neck if neck is not None else float("inf"),
                    )
                    record = dict(record)
                    record["pressure_assessment"] = {
                        "basis": pressure_assessment.basis.value,
                        "mode": pressure_assessment.mode.value,
                        "value_inwg": pressure_assessment.value_inwg,
                        "limit_inwg": pressure_assessment.limit_inwg,
                        "comparable": pressure_assessment.comparable,
                        "compliant": pressure_assessment.compliant,
                        "warning": pressure_assessment.warning,
                    }
                    record["catalog_rated_airflow_cfm"] = catalog_capacity
                    if low_flow != high_flow:
                        record["curve_bracket_cfm"] = [low_flow, high_flow]
                    candidates.append((score, catalog, record, quantity, catalog_capacity))
                    break
        if not candidates:
            rejected.extend(sorted(quality_rejections)[:8])
            rejected.extend(sorted(pressure_rejections)[:8])
            if outside_curve:
                rejected.append(
                    "requested per-diffuser airflow is outside the available catalog curve; "
                    "extrapolation is not allowed"
                )
            if request.max_nc is not None:
                rejected.append("no candidate satisfies the requested NC limit")
            if (request.max_pressure_drop_inwg is not None
                    and pressure_mode == PressureLimitMode.HARD_LIMIT.value
                    and not pressure_rejections):
                rejected.append("no candidate satisfies the requested pressure limit")
            if request.required_throw_ft is not None:
                rejected.append("no candidate satisfies the requested throw")
            if not rejected:
                rejected.append("no enabled diffuser operating point can carry the allocated room airflow")
            return self._rejected(request, DiffuserSelectionStatus.NO_CANDIDATE, rejected)

        ranked_candidates = sorted(candidates, key=lambda item: item[0])
        _, catalog, record, quantity, catalog_capacity = ranked_candidates[0]
        from air_distribution.selection import evaluate_selected_diffuser_screening

        room_dimensions_m = request.metadata.get("room_dimensions_m")
        mounting_height_m = request.metadata.get("mounting_height_m")
        screening_alternatives = []
        for _, alt_catalog, alt_record, alt_quantity, alt_capacity in ranked_candidates[:8]:
            alt_flow = request.room_airflow_cfm / alt_quantity
            alt_screening = evaluate_selected_diffuser_screening(
                alt_record,
                airflow_per_diffuser_cfm=alt_flow,
                quantity=alt_quantity,
                room_dimensions_m=room_dimensions_m,
                mounting_height_m=mounting_height_m,
            )
            screening_alternatives.append({
                "model_id": str(alt_record.get("model_id") or "unknown"),
                "family": str(alt_record.get("family") or ""),
                "catalog_id": alt_catalog.catalog_id,
                "catalog_version": alt_catalog.version,
                "quantity": alt_quantity,
                "airflow_per_diffuser_cfm": alt_flow,
                "catalog_rated_airflow_cfm": alt_capacity,
                "screening": alt_screening,
                "selection_rank_basis": (
                    "existing catalog score (quantity, capacity margin, pressure, NC, neck); "
                    "ASHRAE screening is informational and does not alter selection ranking"
                ),
            })
        in_fp = fingerprint({
            "room_id": request.room_id,
            "equipment_id": request.equipment_id,
            "room_airflow_cfm": request.room_airflow_cfm,
            "equipment_airflow_cfm": request.equipment_airflow_cfm,
            "diffuser_type": request.diffuser_type,
            "catalog_id": request.catalog_id,
            "family": request.family,
            "quantity": request.quantity,
            "max_nc": request.max_nc,
            "max_pressure_drop_inwg": request.max_pressure_drop_inwg,
            "pressure_basis": request.pressure_basis,
            "pressure_limit_mode": pressure_mode,
            "required_throw_ft": request.required_throw_ft,
            "neck_size": request.neck_size,
            "allow_additional_diffusers": request.allow_additional_diffusers,
            "max_quantity": request.max_quantity,
            "tolerance_cfm": request.tolerance_cfm,
            # Allocation revision, system identity, confirmed equipment and
            # other caller-owned engineering inputs are part of the decision.
            "metadata": dict(request.metadata),
        })
        out_fp = fingerprint({
            "air_distribution_screening_alternatives": screening_alternatives,
            "status": DiffuserSelectionStatus.SELECTED.value,
            "catalog_id": catalog.catalog_id,
            "catalog_version": catalog.version,
            "model_id": str(record.get("model_id")),
            "family": str(record.get("family")) if record.get("family") is not None else None,
            "quantity": quantity,
            "airflow_per_diffuser_cfm": request.room_airflow_cfm / quantity,
            "catalog_airflow_cfm": catalog_capacity,
            "interpolated_performance": bool(record.get("curve_bracket_cfm")),
            "curve_bracket_cfm": record.get("curve_bracket_cfm"),
            "pressure_value_inwg": pressure_assessment.value_inwg,
            "pressure_value_basis": pressure_assessment.basis.value,
            "pressure_assessment": record.get("pressure_assessment"),
            "throw_max_ft": _number(record.get("throw_max_ft")),
            "nc_numeric": _number(record.get("nc_numeric")),
            "approval_status": record.get("approval_status", "NOT_VERIFIED"),
            "selection_authority": record.get("selection_authority", "not_verified"),
            "preliminary_selection_eligible": record.get("preliminary_selection_eligible") is True,
        })
        return DiffuserSelectionResult(
            status=DiffuserSelectionStatus.SELECTED, room_id=request.room_id,
            equipment_id=request.equipment_id, catalog_id=catalog.catalog_id,
            catalog_version=catalog.version, model_id=str(record.get("model_id")),
            family=str(record.get("family")) if record.get("family") is not None else None,
            quantity=quantity, room_airflow_cfm=request.room_airflow_cfm,
            equipment_airflow_cfm=request.equipment_airflow_cfm,
            airflow_per_diffuser_cfm=request.room_airflow_cfm / quantity,
            catalog_airflow_cfm=catalog_capacity,
            neck_size=record.get("neck_size"), throw_max_ft=_number(record.get("throw_max_ft")),
            # Legacy pressure_drop_inwg is retained only for total-pressure
            # results. Static pressure and pressure loss use the explicit typed
            # pressure_value_inwg / pressure_value_basis fields.
            pressure_drop_inwg=(
                pressure_assessment.value_inwg
                if pressure_assessment.basis is PressureBasis.TOTAL
                else None
            ),
            nc_numeric=_number(record.get("nc_numeric")),
            warnings=(
                tuple(self._warnings(record))
                + (("Performance values linearly interpolated between catalog airflow points; estimate only.",)
                   if record.get("curve_bracket_cfm") else ())
                + (("NC screening uses the worse verified endpoint of the catalog airflow bracket; it is not linearly interpolated.",)
                   if record.get("nc_interpolation_policy")
                   == "maximum_verified_bracket_endpoint" else ())
                + ((str(record["pressure_assessment"]["warning"]),)
                   if record.get("pressure_assessment", {}).get("warning") else ())
                + (("Owner-reviewed source data: preliminary use only; manufacturer verification and independent engineering approval are not active.",)
                   if record.get("approval_status") == "PRELIMINARY" else ())
            ),
            provenance={
                "catalog_id": catalog.catalog_id, "catalog_version": catalog.version,
                "manufacturer": catalog.manufacturer, "source_file": catalog.source_file,
                "source_sha256": catalog.source_sha256,
                "printed_page": record.get("printed_page"),
                "verification_status": record.get("verification_status"),
                "pressure_value_basis": pressure_assessment.basis.value,
                "pressure_source_field": {
                    "total": "total_pressure_inwg",
                    "static": "static_pressure_inwg",
                    "pressure_loss": "pressure_loss_inwg",
                }[pressure_assessment.basis.value],
                "pressure_constraint_basis": (
                    request.pressure_basis
                    if pressure_mode != PressureLimitMode.UNSPECIFIED.value else None
                ),
                "pressure_limit_mode": pressure_mode,
            },
            candidate={
                **dict(record),
                "air_distribution_screening_alternatives": screening_alternatives,
            },
            input_fingerprint=in_fp,
            result_fingerprint=out_fp,
        )

    @staticmethod
    def _validate_request(request: DiffuserSelectionRequest) -> list[str]:
        errors: list[str] = []

        if not isinstance(request.room_id, str) or not request.room_id.strip():
            errors.append("room_id is required")
        if not isinstance(request.equipment_id, str) or not request.equipment_id.strip():
            errors.append("equipment_id is required")

        numeric_fields = (
            ("room airflow", request.room_airflow_cfm, True),
            ("equipment airflow", request.equipment_airflow_cfm, True),
            ("airflow tolerance", request.tolerance_cfm, False),
            ("maximum NC", request.max_nc, False),
            ("maximum pressure drop", request.max_pressure_drop_inwg, False),
            ("required throw", request.required_throw_ft, False),
        )
        normalized: dict[str, float] = {}
        for label, value, strictly_positive in numeric_fields:
            if value is None and label in {
                    "maximum NC", "maximum pressure drop", "required throw"}:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                errors.append(f"{label} must be a finite number")
                continue
            number = float(value)
            if not math.isfinite(number) or number < 0 or (
                    strictly_positive and number <= 0):
                qualifier = "positive" if strictly_positive else "finite and non-negative"
                errors.append(f"{label} must be {qualifier}")
                continue
            normalized[label] = number

        if ("room airflow" in normalized and "equipment airflow" in normalized
                and "airflow tolerance" in normalized
                and normalized["room airflow"] >
                normalized["equipment airflow"] + normalized["airflow tolerance"]):
            errors.append("room airflow allocation exceeds equipment airflow")

        if (isinstance(request.quantity, bool)
                or not isinstance(request.quantity, int)
                or isinstance(request.max_quantity, bool)
                or not isinstance(request.max_quantity, int)
                or request.quantity < 1
                or request.max_quantity < request.quantity):
            errors.append("quantity bounds are invalid")
        if not isinstance(request.allow_additional_diffusers, bool):
            errors.append("allow_additional_diffusers must be boolean")
        if (not isinstance(request.diffuser_type, str)
                or request.diffuser_type not in {"supply", "return"}):
            errors.append("diffuser_type must be 'supply' or 'return'")
        try:
            PressureBasis(request.pressure_basis)
        except (TypeError, ValueError):
            errors.append("pressure_basis must be 'total', 'static', or 'pressure_loss'")
        if request.pressure_limit_mode is not None:
            try:
                PressureLimitMode(request.pressure_limit_mode)
            except (TypeError, ValueError):
                errors.append(
                    "pressure_limit_mode must be 'hard_limit', 'preference', or 'unspecified'"
                )
        if (request.pressure_limit_mode is not None
                and request.pressure_limit_mode != PressureLimitMode.UNSPECIFIED.value
                and request.max_pressure_drop_inwg is None):
            errors.append("a pressure limit is required for hard_limit or preference mode")
        if not isinstance(request.metadata, Mapping):
            errors.append("metadata must be a mapping")
        for label, value in (
                ("catalog_id", request.catalog_id),
                ("family", request.family),
                ("neck_size", request.neck_size)):
            if value is not None and (not isinstance(value, str) or not value.strip()):
                errors.append(f"{label} must be a non-empty string when supplied")
        return errors

    @staticmethod
    def _warnings(record: Mapping[str, Any]) -> list[str]:
        warnings: list[str] = []
        status = str(record.get("verification_status") or "")
        if status and status != "verified":
            warnings.append(f"catalog point status: {status}")
        if record.get("notes"):
            warnings.append(str(record["notes"]))
        return warnings

    @staticmethod
    def _rejected(request: DiffuserSelectionRequest, status: DiffuserSelectionStatus,
                  reasons: Iterable[str]) -> DiffuserSelectionResult:
        return DiffuserSelectionResult(
            status=status, room_id=request.room_id, equipment_id=request.equipment_id,
            catalog_id=request.catalog_id, catalog_version=None, model_id=None, family=None,
            quantity=0, room_airflow_cfm=request.room_airflow_cfm,
            equipment_airflow_cfm=request.equipment_airflow_cfm, airflow_per_diffuser_cfm=None,
            catalog_airflow_cfm=None, neck_size=None, throw_max_ft=None,
            pressure_drop_inwg=None, nc_numeric=None, rejection_reasons=tuple(reasons),
        )


__all__ = [
    "DiffuserCatalog", "DiffuserCatalogRegistry", "DiffuserSelectionService",
    "default_diffuser_registry", "request_from_equipment",
]
