"""Carrier adapter: ducted split systems and packaged rooftops.

This adapter understands Carrier's model-level tabular exports -- one row per
selectable model, with capacity, airflow, electrical, refrigerant, and piping
columns. It does not attempt to parse the multi-page performance tables in the
718 catalogue; that transcription is owned by ``build_db.py`` and audited by
``scripts/phase1c_718_reconciliation.py``.

Two Carrier product families are covered:

``duct_split``
    QDMT ceiling-concealed ducted split systems (12-60 kBtu).
``rooftop``
    50TFF / 50TJS / 50TJ packaged rooftops (5-25 ton).
"""
from __future__ import annotations

from typing import Any, Mapping

from ..normalization import canonical_inch, canonical_number, parse_power_supply
from ..schema import CanonicalEquipment, IssueSeverity, ValidationIssue
from .base import AdapterContext, ManufacturerAdapter, derive_equipment_id, mapped

#: Carrier prints rooftop capacity in tons; one ton is 12,000 Btu/h.
BTUH_PER_TON = 12000.0


class CarrierAdapter(ManufacturerAdapter):
    """Carrier ducted split and rooftop catalog adapter."""

    adapter_id = "carrier"
    manufacturer = "Carrier"
    categories = ("duct_split", "rooftop")

    column_aliases = {
        "equipment_id": ("equipment id", "equipment_id", "catalog id", "model id"),
        "model": ("model", "system model", "model number", "system_model",
                  "outdoor model", "model no."),
        "category": ("category", "product type", "type", "family"),
        "nominal_capacity_kbtu": ("nominal class kbtu", "nominal class",
                                  "nominal capacity kbtu", "capacity kbtu",
                                  "nominal kbtu"),
        "nominal_capacity_tons": ("tons", "nominal tons", "capacity tons"),
        "total_capacity_btuh": ("rated cooling btuh", "total capacity btuh",
                                "cooling capacity btuh", "capacity btuh",
                                "rated capacity btuh"),
        "sensible_capacity_btuh": ("sensible capacity btuh", "sensible btuh",
                                   "sensible capacity"),
        "rated_heating_btuh": ("rated heating btuh", "heating capacity btuh",
                               "heating btuh"),
        "airflow_cfm": ("airflow cfm", "nominal airflow cfm", "cfm",
                        "rated airflow cfm"),
        "esp_inwg": ("esp inwg", "external static pressure", "esp",
                     "rated esp inwg"),
        "max_esp_inwg": ("max esp inwg", "maximum esp", "max esp"),
        "sound_dba": ("sound dba", "indoor sound dba", "sound level dba",
                      "sound pressure dba"),
        "power_supply": ("power supply", "electrical supply", "voltage",
                         "power"),
        "refrigerant": ("refrigerant", "refrigerant type"),
        "liquid_line_in": ("liquid line", "liquid line inch", "pipe liquid inch",
                           "liquid pipe"),
        "gas_line_in": ("gas line", "gas line inch", "pipe gas inch",
                        "suction line", "gas pipe"),
        "dimensions_mm": ("dimensions mm", "indoor dimensions mm", "dimensions",
                          "unit dimensions"),
        "weight_kg": ("weight kg", "indoor weight kg", "unit weight kg"),
        "eer_btu_wh": ("eer", "eer btu wh", "eer btu/wh"),
        "cop_ww": ("cop", "cop ww"),
        "cooling_input_w": ("cooling input w", "rated cooling input w",
                            "input power w"),
        "source_page": ("source page", "page", "catalog page"),
        "source_document": ("source document", "catalog", "document"),
    }

    supported_fields = tuple(column_aliases)

    def detect(self, columns) -> float:
        score = super().detect(columns)
        available = {str(column).strip().lower() for column in columns}
        # Carrier exports almost always carry a QDMT/50TJ-style model column.
        if "model" in available or "system model" in available:
            score = min(1.0, score + 0.1)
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
        category = mapped(row, mapping, "category") or context.default_category or "duct_split"
        category = str(category).strip().lower().replace(" ", "_")

        values: dict[str, Any] = {
            "equipment_id": mapped(row, mapping, "equipment_id")
            or derive_equipment_id(context.catalog_id, model, row_number),
            "manufacturer": context.default_manufacturer or self.manufacturer,
            "model": model,
            "category": category,
            "source_document": mapped(row, mapping, "source_document")
            or context.source_document,
            "source_page": mapped(row, mapping, "source_page"),
            "source_row": row_number,
        }

        for field in (
            "total_capacity_btuh", "sensible_capacity_btuh", "rated_heating_btuh",
            "airflow_cfm", "esp_inwg", "max_esp_inwg", "sound_dba",
            "weight_kg", "eer_btu_wh", "cop_ww", "cooling_input_w",
        ):
            value = mapped(row, mapping, field)
            if value is not None:
                values[field] = value

        tons = canonical_number(mapped(row, mapping, "nominal_capacity_tons"))
        if tons is not None:
            values["nominal_capacity_btuh"] = tons * BTUH_PER_TON
            values["nominal_capacity_kbtu"] = tons * 12.0
        kbtu = canonical_number(mapped(row, mapping, "nominal_capacity_kbtu"))
        if kbtu is not None:
            values["nominal_capacity_kbtu"] = kbtu
            values.setdefault("nominal_capacity_btuh", kbtu * 1000.0)

        supply = mapped(row, mapping, "power_supply")
        if supply is not None:
            values["power_supply"] = supply
            values.update(parse_power_supply(supply))

        for field in ("liquid_line_in", "gas_line_in"):
            raw = mapped(row, mapping, field)
            if raw is not None:
                values[field] = canonical_inch(raw)

        for field in ("refrigerant", "dimensions_mm", "category"):
            raw = mapped(row, mapping, field)
            if raw is not None:
                values[field] = raw

        original: dict[str, Any] = {}
        for field in ("liquid_line_in", "gas_line_in"):
            raw = mapped(row, mapping, field)
            if raw is not None:
                original[field] = raw

        return CanonicalEquipment(values=values, extensions={}, original=original)

    def validate(self, record: CanonicalEquipment) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        category = record.values.get("category")
        if category not in self.categories:
            issues.append(ValidationIssue(
                field="category", severity=IssueSeverity.WARNING,
                message=(
                    f"Carrier adapter produced category {category!r}; "
                    f"expected one of {list(self.categories)}"
                ),
            ))
        if category == "rooftop" and record.values.get("nominal_capacity_kbtu"):
            kbtu = record.values["nominal_capacity_kbtu"]
            if not 60 <= kbtu <= 300:
                issues.append(ValidationIssue(
                    field="nominal_capacity_kbtu", severity=IssueSeverity.WARNING,
                    message=f"rooftop nominal capacity {kbtu} kBtu/h is outside 5-25 ton",
                ))
        return issues
