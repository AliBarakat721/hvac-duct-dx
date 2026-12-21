"""Al-Andalosia adapter: circular and square ceiling diffusers.

Diffusers are not air-conditioning units, so their canonical fields differ:
neck size, face size, airflow, neck velocity, total pressure, throw, and NC.
The canonical schema already carries those as optional fields, which is why a
diffuser catalog can live in the same registry as a ducted split catalog
without either one being forced into the other's shape.

The vendor data already exists in :mod:`diffuser_catalog_records`; this adapter
converts those records into canonical form so they can be registered, versioned,
and audited like every other catalog.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from ..normalization import canonical_inch
from ..schema import CanonicalEquipment, IssueSeverity, ValidationIssue
from .base import AdapterContext, ManufacturerAdapter, derive_equipment_id, mapped


class AlAndalosiaAdapter(ManufacturerAdapter):
    """Al-Andalosia diffuser catalog adapter."""

    adapter_id = "al_andalosia"
    manufacturer = "Al-Andalosia"
    categories = ("diffuser",)

    column_aliases = {
        "equipment_id": ("equipment id", "equipment_id", "model id"),
        "model": ("model", "model id", "model_id", "diffuser model"),
        "category": ("category", "product type"),
        "family": ("family", "diffuser family"),
        "neck_size_in": ("neck size", "neck size in", "neck_size", "neck"),
        "face_size_in": ("face size", "face size in", "face_size", "face"),
        "airflow_cfm": ("airflow cfm", "airflow", "cfm"),
        "neck_velocity_fpm": ("neck velocity fpm", "neck velocity", "velocity fpm"),
        "pressure_drop_inwg": ("pressure drop inwg", "total pressure inwg",
                               "pressure drop", "total pressure"),
        "throw_ft": ("throw ft", "throw", "throw max ft"),
        "nc_level": ("nc", "nc level", "noise criteria"),
        "sound_lwa_dba": ("sound power lwa db a", "lwa", "sound power"),
        "source_page": ("source page", "page", "printed page"),
        "source_document": ("source document", "catalog"),
        "verification_status": ("verification status", "status"),
        "throw_data_complete": ("throw data complete", "throw_data_complete"),
        "nc_basis_verified": ("nc basis verified", "nc_basis_verified"),
        "nc_numeric_is_upper_bound": ("nc numeric is upper bound", "nc_numeric_is_upper_bound"),
        "throw_basis_verified": ("throw basis verified", "throw_basis_verified"),
        "source_sha256": ("source sha256", "source_sha256"),
        "directional_flow_cfm_each": ("directional flow cfm each", "directional_flow_cfm_each"),
        "directional_flow_cfm_each_expected": (
            "directional flow cfm each expected", "directional_flow_cfm_each_expected"),
        "directional_flow_balance_ok": (
            "directional flow balance ok", "directional_flow_balance_ok"),
        "catalog_ak_raw_ft2": ("catalog ak raw ft2", "catalog_ak_raw_ft2"),
        "calculator_ak_ft2": ("calculator ak ft2", "calculator_ak_ft2"),
        "throw_min_ft": ("throw min ft", "throw_min_ft"),
        "throw_max_ft": ("throw max ft", "throw_max_ft"),
        "nc_numeric": ("nc numeric", "nc_numeric"),
    }

    supported_fields = tuple(column_aliases)

    def detect(self, columns) -> float:
        score = super().detect(columns)
        available = {str(column).strip().lower() for column in columns}
        if "neck size" in available or "neck_velocity" in available:
            score = min(1.0, score + 0.2)
        return score

    def build_record(
        self,
        row: Mapping[str, Any],
        mapping: Mapping[str, str],
        context: AdapterContext,
        *,
        row_number: int | None = None,
    ) -> CanonicalEquipment:
        model = mapped(row, mapping, "model")
        values: dict[str, Any] = {
            "equipment_id": mapped(row, mapping, "equipment_id")
            or derive_equipment_id(context.catalog_id, model, row_number),
            "manufacturer": context.default_manufacturer or self.manufacturer,
            "model": model,
            "category": mapped(row, mapping, "category")
            or context.default_category or "diffuser",
            "source_document": mapped(row, mapping, "source_document")
            or context.source_document,
            "source_page": mapped(row, mapping, "source_page"),
            "source_row": row_number,
        }
        for field in (
            "airflow_cfm", "neck_velocity_fpm", "pressure_drop_inwg", "throw_ft",
            "nc_level", "sound_lwa_dba", "verification_status",
        ):
            value = mapped(row, mapping, field)
            if value is not None:
                values[field] = value

        extension_fields = (
            "family", "source_sha256", "throw_data_complete",
            "nc_basis_verified", "throw_basis_verified", "nc_numeric_is_upper_bound",
            "directional_flow_cfm_each", "directional_flow_cfm_each_expected",
            "directional_flow_balance_ok", "catalog_ak_raw_ft2",
            "calculator_ak_ft2", "throw_min_ft", "throw_max_ft", "nc_numeric",
        )
        extensions = {}
        for field in extension_fields:
            value = mapped(row, mapping, field)
            if value is not None:
                extensions[f"al_andalosia:{field}"] = value

        original: dict[str, Any] = {}
        for field in ("neck_size_in", "face_size_in"):
            raw = mapped(row, mapping, field)
            if raw is not None:
                values[field] = canonical_inch(raw)
                original[field] = raw

        return CanonicalEquipment(values=values, extensions=extensions, original=original)

    def validate(self, record: CanonicalEquipment) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        values = record.values
        if values.get("category") != "diffuser":
            issues.append(ValidationIssue(
                field="category", severity=IssueSeverity.WARNING,
                message="Al-Andalosia adapter expects category 'diffuser'",
            ))
        for field, strictly_positive in (
            ("airflow_cfm", True),
            ("neck_velocity_fpm", True),
            ("pressure_drop_inwg", False),
            ("throw_ft", False),
            ("sound_lwa_dba", False),
        ):
            raw = values.get(field)
            if raw is None:
                continue
            try:
                number = float(raw)
            except (TypeError, ValueError, OverflowError):
                number = math.nan
            valid = (
                not isinstance(raw, bool)
                and math.isfinite(number)
                and (number > 0 if strictly_positive else number >= 0)
            )
            if not valid:
                requirement = "finite and positive" if strictly_positive else "finite and non-negative"
                issues.append(ValidationIssue(
                    field=field, severity=IssueSeverity.ERROR,
                    message=f"diffuser {field} must be {requirement}, got {raw!r}",
                ))
        balance_flag = record.extensions.get(
            "al_andalosia:directional_flow_balance_ok"
        )
        if balance_flag is not None and not isinstance(balance_flag, bool):
            issues.append(ValidationIssue(
                field="directional_flow_balance_ok", severity=IssueSeverity.ERROR,
                message="directional flow balance status must be boolean",
            ))
        if balance_flag is False:
            issues.append(ValidationIssue(
                field="directional_flow_cfm_each", severity=IssueSeverity.WARNING,
                message=(
                    "printed per-side airflow does not reconcile with total CFM; "
                    "retain raw manufacturer value and require vendor confirmation"
                ),
            ))
        digest = record.extensions.get("al_andalosia:source_sha256")
        if digest is not None and (
                not isinstance(digest, str) or len(digest) != 64
                or any(char not in "0123456789abcdef" for char in digest)):
            issues.append(ValidationIssue(
                field="source_sha256", severity=IssueSeverity.ERROR,
                message="source SHA-256 must be a lowercase 64-character hexadecimal digest",
            ))
        return issues

    # -- existing vendor data -------------------------------------------
    def catalog_rows(self) -> list[dict[str, Any]]:
        """Return the vendor diffuser table as importable rows."""
        from diffuser_catalog_records import operating_points

        rows: list[dict[str, Any]] = []
        for point in operating_points():
            rows.append({
                "model": point.model_id,
                "category": "diffuser",
                "family": point.family,
                "neck_size": point.neck_size,
                "face_size": point.face_size,
                "airflow_cfm": point.airflow_cfm,
                "neck_velocity_fpm": point.neck_velocity_fpm,
                "total_pressure_inwg": point.total_pressure_inwg,
                "throw": point.throw_max_ft,
                "nc": point.nc_label,
                "nc_numeric": point.nc_numeric,
                "nc_numeric_is_upper_bound": point.nc_numeric_is_upper_bound,
                "lwa": point.sound_power_lwa_db_a,
                "page": point.printed_page,
                "directional_flow_cfm_each": point.directional_flow_cfm_each,
                "directional_flow_cfm_each_expected": (
                    point.directional_flow_cfm_each_expected
                ),
                "directional_flow_balance_ok": point.directional_flow_balance_ok,
                "catalog_ak_raw_ft2": point.catalog_ak_raw_ft2,
                "calculator_ak_ft2": point.calculator_ak_ft2,
                "throw_min_ft": point.throw_min_ft,
                "throw_max_ft": point.throw_max_ft,
                "status": point.verification_status,
                "source_document": point.source_document,
                "source_sha256": point.source_sha256,
                "throw_data_complete": point.throw_data_complete,
                "nc_basis_verified": point.nc_basis_verified,
                "nc_numeric_is_upper_bound": point.nc_numeric_is_upper_bound,
                "throw_basis_verified": point.throw_basis_verified,
            })
        return rows

    def canonical_records(self, context: AdapterContext) -> list[CanonicalEquipment]:
        """Build canonical records from the in-repo diffuser table."""
        rows = self.catalog_rows()
        mapping = self.default_mapping(rows[0].keys() if rows else ())
        records = []
        for index, row in enumerate(rows, start=2):
            records.append(self.build_record(row, mapping, context, row_number=index))
        return records


def diffuser_catalog_entry(
    *, catalog_id: str = "al_andalosia_diffusers", version: str = "1",
    table_prefix: str = "al_andalosia_",
) -> dict[str, Any]:
    """Static description of the diffuser catalog for registry bootstrap."""
    return {
        "catalog_id": catalog_id,
        "manufacturer": "Al-Andalosia",
        "name": "Al-Andalosia Circular & Square Ceiling Diffusers",
        "category": "diffuser",
        "version": version,
        "table_prefix": table_prefix,
        "adapter_id": AlAndalosiaAdapter.adapter_id,
        "source_document": "diffuser.pdf",
        "source_sha256": (
            "c480f40b21f2ee589adf47dd92a50c1212ec4214b8de3e284df6e978d9f41d09"
        ),
    }


__all__ = ["AlAndalosiaAdapter", "diffuser_catalog_entry"]
