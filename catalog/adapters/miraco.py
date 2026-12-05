"""Miraco adapter: 50UB / 38BB / 40AB ducted split systems (55-300 MBH).

Miraco publishes a different column vocabulary from Carrier even though the
products are closely related. Keeping the vocabulary in a separate adapter is
what lets both be imported by the same engine.
"""
from __future__ import annotations

from typing import Any, Mapping

from ..normalization import canonical_inch, parse_power_supply
from ..schema import CanonicalEquipment, IssueSeverity, ValidationIssue
from .base import AdapterContext, ManufacturerAdapter, derive_equipment_id, mapped


class MiracoAdapter(ManufacturerAdapter):
    """Miraco ducted split catalog adapter."""

    adapter_id = "miraco"
    manufacturer = "Miraco"
    categories = ("duct_split",)

    column_aliases = {
        "equipment_id": ("equipment id", "equipment_id", "catalog id", "model id"),
        "model": ("model", "system model", "model number", "unit model",
                  "outdoor model"),
        "category": ("category", "product type", "family"),
        "nominal_capacity_kbtu": ("nominal class kbtu", "nominal class",
                                  "capacity kbtu", "nominal kbtu", "mbtu"),
        "total_capacity_btuh": ("rated cooling btuh", "total capacity btuh",
                                "cooling capacity btuh", "capacity btuh"),
        "sensible_capacity_btuh": ("sensible capacity btuh", "sensible btuh"),
        "rated_heating_btuh": ("rated heating btuh", "heating capacity btuh"),
        "airflow_cfm": ("airflow cfm", "nominal airflow cfm", "cfm"),
        "esp_inwg": ("esp inwg", "external static pressure", "esp"),
        "max_esp_inwg": ("max esp inwg", "maximum esp"),
        "sound_dba": ("sound dba", "indoor sound dba", "sound level dba"),
        "power_supply": ("power supply", "electrical supply", "voltage"),
        "refrigerant": ("refrigerant", "refrigerant type"),
        "liquid_line_in": ("liquid line", "liquid line inch", "pipe liquid inch"),
        "gas_line_in": ("gas line", "gas line inch", "pipe gas inch", "suction line"),
        "dimensions_mm": ("dimensions mm", "indoor dimensions mm", "dimensions"),
        "weight_kg": ("weight kg", "indoor weight kg"),
        "eer_btu_wh": ("eer", "eer btu wh"),
        "cop_ww": ("cop", "cop ww"),
        "cooling_input_w": ("cooling input w", "input power w"),
        "source_page": ("source page", "page"),
        "source_document": ("source document", "catalog"),
    }

    supported_fields = tuple(column_aliases)

    def detect(self, columns) -> float:
        score = super().detect(columns)
        available = {str(column).strip().lower() for column in columns}
        # Miraco sheets label capacity in MBH far more often than Carrier does.
        if "mbtu" in available:
            score = min(1.0, score + 0.15)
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
            or context.default_category or "duct_split",
            "source_document": mapped(row, mapping, "source_document")
            or context.source_document,
            "source_page": mapped(row, mapping, "source_page"),
            "source_row": row_number,
        }
        for field in (
            "nominal_capacity_kbtu", "total_capacity_btuh", "sensible_capacity_btuh",
            "rated_heating_btuh", "airflow_cfm", "esp_inwg", "max_esp_inwg",
            "sound_dba", "weight_kg", "eer_btu_wh", "cop_ww", "cooling_input_w",
            "dimensions_mm", "refrigerant",
        ):
            value = mapped(row, mapping, field)
            if value is not None:
                values[field] = value

        supply = mapped(row, mapping, "power_supply")
        if supply is not None:
            values["power_supply"] = supply
            values.update(parse_power_supply(supply))

        original: dict[str, Any] = {}
        for field in ("liquid_line_in", "gas_line_in"):
            raw = mapped(row, mapping, field)
            if raw is not None:
                values[field] = canonical_inch(raw)
                original[field] = raw

        return CanonicalEquipment(values=values, extensions={}, original=original)

    def validate(self, record: CanonicalEquipment) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        kbtu = record.values.get("nominal_capacity_kbtu")
        if isinstance(kbtu, (int, float)) and not 55 <= kbtu <= 300:
            issues.append(ValidationIssue(
                field="nominal_capacity_kbtu", severity=IssueSeverity.WARNING,
                message=f"Miraco nominal capacity {kbtu} kBtu/h is outside 55-300 MBH",
            ))
        return issues
