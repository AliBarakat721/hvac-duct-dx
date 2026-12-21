"""Al-Andalosia adapter for manufacturer catalog records.

Legacy diffuser operating points remain sourced from diffuser_catalog_records.
The adapter also preserves the newer 2026 family-specific source fields in
namespaced extensions; it does not promote unverified source rows into the
automatic diffuser selector.
"""
from __future__ import annotations

from typing import Any, Mapping

from ..normalization import canonical_inch
from ..schema import CanonicalEquipment, IssueSeverity, ValidationIssue
from .base import AdapterContext, ManufacturerAdapter, derive_equipment_id, mapped


class AlAndalosiaAdapter(ManufacturerAdapter):
    """Al-Andalosia adapter with lossless manufacturer-specific extensions."""

    adapter_id = "al_andalosia"
    manufacturer = "Al-Andalosia"
    categories = ("diffuser",)

    column_aliases = {
        "equipment_id": ("equipment id", "equipment_id", "model id"),
        "model": ("model", "model id", "model_id", "diffuser model"),
        "category": ("category", "product type", "family"),
        "neck_size_in": ("neck size", "neck size in", "neck_size", "neck"),
        "face_size_in": ("face size", "face size in", "face_size", "face"),
        "airflow_cfm": ("airflow cfm", "airflow", "cfm"),
        "airflow_value": ("airflow value",),
        "airflow_unit": ("airflow unit",),
        "neck_velocity_fpm": ("neck velocity fpm", "neck velocity", "velocity fpm"),
        "neck_velocity_value": ("neck velocity value",),
        "neck_velocity_unit": ("neck velocity unit",),
        "pressure_drop_inwg": ("pressure drop inwg", "total pressure inwg",
                               "pressure drop", "total pressure"),
        "throw_ft": ("throw ft", "throw", "throw max ft"),
        "nc_level": ("nc", "nc level", "noise criteria"),
        "sound_lwa_dba": ("sound power lwa db a", "lwa", "sound power"),
        "source_page": ("source page", "page", "printed page"),
        "source_document": ("source document", "catalog", "pdf filename"),
        "verification_status": ("verification status", "status"),
        # 2026 family-specific source fields. These stay namespaced extensions.
        "family": ("family", "product family", "diffuser family"),
        "variant": ("variant", "throw pattern", "discharge variant"),
        "size_label": ("size label", "source size"),
        "an_value": ("an value", "an"),
        "an_unit": ("an unit",),
        "ak_value": ("ak value", "ak"),
        "ak_unit": ("ak unit",),
        "throw_label": ("throw label", "throw raw"),
        "throw_definition_status": ("throw definition status",),
        "throw_points": ("throw points",),
        "raw_values": ("raw values",),
        "airflow_basis": ("airflow basis",),
        "discharge_pattern": ("discharge pattern",),
        "neck_area_an": ("neck area an", "an", "neck area"),
        "area_factor_ak": ("area factor ak", "ak", "effective outlet area"),
        "effective_area": ("effective area", "aeff", "areaeff"),
        "free_area_ratio": ("free area ratio", "free area"),
        "pressure_value": ("pressure value", "pressure"),
        "pressure_unit": ("pressure unit",),
        "velocity_pressure_value": ("velocity pressure value",),
        "velocity_pressure_unit": ("velocity pressure unit",),
        "pressure_basis": ("pressure basis", "pressure type"),
        "pressure_sign_convention": ("pressure sign convention",),
        "static_pressure_signed_inwg": ("static pressure signed inwg",),
        "static_pressure_magnitude_inwg": ("static pressure magnitude inwg",),
        "static_pressure_sign_convention": ("static pressure sign convention",),
        "static_pressure_basis_verified": ("static pressure basis verified",),
        "throw_min": ("throw min", "minimum throw"),
        "throw_max": ("throw max", "maximum throw"),
        "throw_unit": ("throw unit",),
        "throw_terminal_velocity": ("throw terminal velocity", "terminal velocity"),
        "throw_terminal_velocity_value": ("throw terminal velocity value",),
        "throw_terminal_velocity_unit": ("terminal velocity unit",),
        "throw_direction": ("throw direction", "direction"),
        "direction_count": ("direction count", "number of directions"),
        "directional_airflow": ("directional airflow", "airflow per direction"),
        "sound_value": ("sound value", "sound level"),
        "sound_metric": ("sound metric", "acoustic metric"),
        "sound_basis": ("sound basis",),
        "slot_count": ("slot count", "number of slots"),
        "slot_spacing_mm": ("slot spacing mm", "slot spacing"),
        "slot_width_mm": ("slot width mm", "slot width"),
        "unit_length_mm": ("unit length mm", "length mm"),
        "blade_angle_deg": ("blade angle deg", "blade angle"),
        "plenum_configuration": ("plenum configuration", "plenum type"),
        "source_pdf_sha256": ("source pdf sha256", "pdf sha256"),
        "pdf_page": ("pdf page", "pdf page number"),
        "printed_page": ("printed page", "printed page number"),
        "table_id": ("table id", "source table"),
        "source_row_id": ("source row id", "row id"),
        "source_row_text": ("source row text", "raw source row"),
    }

    supported_fields = tuple(column_aliases)

    def detect(self, columns) -> float:
        score = super().detect(columns)
        available = {str(column).strip().lower() for column in columns}
        if "neck size" in available or "neck_velocity" in available:
            score = min(1.0, score + 0.2)
        return score

    def default_mapping(self, columns):
        """Accept both printed headings and the adapter's snake_case field IDs."""
        column_list = list(columns)
        mapping = super().default_mapping(column_list)
        available = {str(column).strip().lower(): str(column) for column in column_list}
        for field in self.column_aliases:
            if field.lower() in available:
                mapping.setdefault(field, available[field.lower()])
        return mapping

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
            "source_page": mapped(row, mapping, "printed_page")
            or mapped(row, mapping, "source_page"),
            "source_row": row_number,
        }
        for field in (
            "airflow_cfm", "neck_velocity_fpm", "pressure_drop_inwg", "throw_ft",
            "nc_level", "sound_lwa_dba", "verification_status",
        ):
            value = mapped(row, mapping, field)
            if value is not None:
                values[field] = value

        original: dict[str, Any] = {}
        for field in ("neck_size_in", "face_size_in"):
            raw = mapped(row, mapping, field)
            if raw is not None:
                values[field] = canonical_inch(raw)
                original[field] = raw

        # Keep every source-specific field under the adapter namespace. This
        # prevents AK/An, pressure bases, throw endpoints and acoustic metrics
        # from being collapsed into unrelated canonical fields.
        extension_fields = (
            "family", "variant", "size_label", "an_value", "an_unit",
            "ak_value", "ak_unit", "throw_label", "throw_definition_status",
            "throw_points", "raw_values",
            "airflow_basis", "discharge_pattern", "airflow_value", "airflow_unit",
            "neck_velocity_value", "neck_velocity_unit",
            "neck_area_an", "area_factor_ak",
            "effective_area", "free_area_ratio", "pressure_value",
            "pressure_unit", "velocity_pressure_value", "velocity_pressure_unit",
            "pressure_basis", "pressure_sign_convention",
            "static_pressure_signed_inwg", "static_pressure_magnitude_inwg",
            "static_pressure_sign_convention", "static_pressure_basis_verified",
            "throw_min", "throw_max", "throw_unit",
            "throw_terminal_velocity", "throw_terminal_velocity_value",
            "throw_terminal_velocity_unit",
            "throw_direction", "direction_count", "directional_airflow",
            "sound_value", "sound_metric", "sound_basis", "slot_count",
            "slot_spacing_mm", "slot_width_mm", "unit_length_mm",
            "blade_angle_deg", "plenum_configuration", "source_pdf_sha256",
            "pdf_page", "printed_page", "table_id", "source_row_id",
            "source_row_text",
        )
        extensions: dict[str, Any] = {}
        for field in extension_fields:
            value = mapped(row, mapping, field)
            if value is not None:
                extensions[f"{self.adapter_id}:{field}"] = value

        # Retain raw primary values as supplied, without overwriting canonical
        # values or coercing missing values to zero.
        for field in ("airflow_cfm", "neck_velocity_fpm", "pressure_drop_inwg",
                      "throw_ft", "nc_level", "sound_lwa_dba"):
            raw = mapped(row, mapping, field)
            if raw is not None:
                original[field] = raw

        return CanonicalEquipment(
            values=values, extensions=extensions, original=original
        )

    def validate(self, record: CanonicalEquipment) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        if record.values.get("category") != "diffuser":
            issues.append(ValidationIssue(
                field="category", severity=IssueSeverity.WARNING,
                message="Al-Andalosia adapter expects category 'diffuser'",
            ))
        airflow = record.values.get("airflow_cfm")
        if isinstance(airflow, (int, float)) and airflow <= 0:
            issues.append(ValidationIssue(
                field="airflow_cfm", severity=IssueSeverity.ERROR,
                message=f"diffuser airflow must be positive, got {airflow}",
            ))
        pressure_basis = record.extensions.get("al_andalosia:pressure_basis")
        if pressure_basis and pressure_basis not in {
            "total_pressure", "static_pressure", "pressure_loss", "velocity_pressure"
        }:
            issues.append(ValidationIssue(
                field="pressure_basis", severity=IssueSeverity.ERROR,
                message=f"unsupported pressure basis {pressure_basis!r}",
            ))
        pressure_value = record.extensions.get("al_andalosia:pressure_value")
        pressure_sign = record.extensions.get("al_andalosia:pressure_sign_convention")
        if (
            pressure_basis == "static_pressure"
            and isinstance(pressure_value, (int, float))
            and pressure_value < 0
            and pressure_sign != "negative_gauge_magnitude"
        ):
            issues.append(ValidationIssue(
                field="pressure_sign_convention", severity=IssueSeverity.ERROR,
                message="negative static pressure must preserve the negative_gauge_magnitude sign convention",
            ))
        sound_metric = record.extensions.get("al_andalosia:sound_metric")
        if sound_metric and sound_metric not in {
            "NC", "LwA", "sound_power_dBA", "sound_pressure_dBA", "octave_band"
        }:
            issues.append(ValidationIssue(
                field="sound_metric", severity=IssueSeverity.ERROR,
                message=f"unsupported acoustic metric {sound_metric!r}",
            ))
        return issues

    # -- legacy vendor data -------------------------------------------------
    def catalog_rows(self) -> list[dict[str, Any]]:
        """Return the legacy in-repo diffuser table as importable rows."""
        from diffuser_catalog_records import operating_points

        rows: list[dict[str, Any]] = []
        for point in operating_points():
            rows.append({
                "model": point.model_id,
                "category": "diffuser",
                "neck_size": point.neck_size,
                "face_size": point.face_size,
                "airflow_cfm": point.airflow_cfm,
                "neck_velocity_fpm": point.neck_velocity_fpm,
                "total_pressure_inwg": point.total_pressure_inwg,
                "throw": point.throw_max_ft,
                "nc": point.nc_label,
                "lwa": point.sound_power_lwa_db_a,
                "page": point.printed_page,
                "status": point.verification_status,
                "family": point.family,
                "throw_direction": point.throw_direction,
                "pressure_value": (
                    point.static_pressure_signed_inwg
                    if point.pressure_basis == "static"
                    else point.total_pressure_inwg
                ),
                "pressure_unit": "in.wg",
                "pressure_basis": (
                    "static_pressure" if point.pressure_basis == "static"
                    else "total_pressure"
                ),
                "pressure_sign_convention": point.static_pressure_sign_convention,
                "static_pressure_signed_inwg": point.static_pressure_signed_inwg,
                "static_pressure_magnitude_inwg": point.static_pressure_magnitude_inwg,
                "static_pressure_sign_convention": point.static_pressure_sign_convention,
                "static_pressure_basis_verified": point.static_pressure_basis_verified,
            })
        return rows

    def canonical_records(self, context: AdapterContext) -> list[CanonicalEquipment]:
        """Build canonical records from the legacy in-repo diffuser table."""
        rows = self.catalog_rows()
        mapping = self.default_mapping(rows[0].keys() if rows else ())
        return [
            self.build_record(row, mapping, context, row_number=index)
            for index, row in enumerate(rows, start=2)
        ]


    def catalog_rows_2026(self) -> list[dict[str, Any]]:
        """Load 2026 source rows independently from the legacy operating points."""
        from ..al_andalosia_2026 import load_packaged_catalog, validate_dataset

        dataset, manifest = load_packaged_catalog()
        issues = validate_dataset(dataset, manifest)
        if issues:
            raise ValueError("invalid Al-Andalosia 2026 dataset: " + "; ".join(issues))
        return list(dataset.get("operating_points", []))

    def canonical_2026_records(
        self, context: AdapterContext
    ) -> list[CanonicalEquipment]:
        """Build auditable canonical records from 2026 rows without enabling selection."""
        records: list[CanonicalEquipment] = []
        for index, point in enumerate(self.catalog_rows_2026(), start=1):
            source = point["source"]
            row = {
                "model": point["model_id"],
                "category": "diffuser",
                "family": point["family"],
                "variant": point.get("variant"),
                "size_label": point.get("size_label"),
                "an_value": point.get("an_value"),
                "an_unit": point.get("an_unit"),
                "ak_value": point.get("ak_value"),
                "ak_unit": point.get("ak_unit"),
                "throw_label": point.get("throw_label"),
                "throw_definition_status": point.get("throw_definition_status"),
                "throw_points": point.get("throw_points"),
                "raw_values": point.get("raw_values"),
                "airflow_basis": point.get("airflow_basis"),
                "discharge_pattern": point.get("discharge_pattern"),
                "airflow_value": point.get("airflow_value"),
                "airflow_unit": point.get("airflow_unit"),
                "neck_velocity_value": point.get("neck_velocity_value"),
                "neck_velocity_unit": point.get("neck_velocity_unit"),
                "pressure_value": point.get("pressure_value"),
                "pressure_unit": point.get("pressure_unit"),
                "velocity_pressure_value": point.get("velocity_pressure_value"),
                "velocity_pressure_unit": point.get("velocity_pressure_unit"),
                "pressure_basis": point.get("pressure_basis"),
                "throw_min": point.get("throw_min"),
                "throw_max": point.get("throw_max"),
                "throw_unit": point.get("throw_unit"),
                "throw_terminal_velocity_value": point.get(
                    "throw_terminal_velocity_value"
                ),
                "throw_terminal_velocity_unit": point.get(
                    "throw_terminal_velocity_unit"
                ),
                "throw_direction": point.get("throw_direction"),
                "direction_count": point.get("direction_count"),
                "sound_value": point.get("sound_value"),
                "sound_metric": point.get("sound_metric"),
                "sound_basis": point.get("sound_basis"),
                "neck_area_an": point.get("neck_area_an_value"),
                "area_factor_ak": point.get("area_factor_ak_value"),
                "effective_area": point.get("effective_area_value"),
                "verification_status": point["verification_status"],
                "source_document": source["pdf_filename"],
                "source_pdf_sha256": source["pdf_sha256"],
                "pdf_page": source["pdf_page"],
                "printed_page": source.get("printed_page"),
                "table_id": source["table_id"],
                "source_row_id": source["row_id"],
                "source_row_text": point.get("source_row_text"),
            }
            mapping = self.default_mapping(row.keys())
            records.append(
                self.build_record(row, mapping, context, row_number=index)
            )
        return records


def diffuser_catalog_entry(
    *, catalog_id: str = "al_andalosia_diffusers", version: str = "1",
    table_prefix: str = "al_andalosia_",
) -> dict[str, Any]:
    """Static description of the legacy diffuser catalog for registry bootstrap."""
    return {
        "catalog_id": catalog_id,
        "manufacturer": "Al-Andalosia",
        "name": "Al-Andalosia Circular & Square Ceiling Diffusers",
        "category": "diffuser",
        "version": version,
        "table_prefix": table_prefix,
        "adapter_id": AlAndalosiaAdapter.adapter_id,
    }


__all__ = ["AlAndalosiaAdapter", "diffuser_catalog_entry"]
