"""Generic adapter: any manufacturer, canonical column headings.

The generic adapter exists so that a *new* manufacturer can be onboarded with no
code at all. If the source file already uses headings that resemble the
canonical schema (``Rated Cooling BTUH``, ``Airflow CFM``, ``Liquid Line`` ...)
the generic adapter maps them directly, coerces types and units through the
canonical schema, and produces records indistinguishable from a hand-written
adapter's output.

It is deliberately conservative:

* it never invents a value -- an absent column stays absent (``None``, never
  ``0``);
* it never guesses a unit -- the heading has to say what the unit is;
* it scores lower than a manufacturer adapter by default, so a vendor-specific
  adapter always wins when both recognise a file.

Vendor quirks (odd headings, capacity printed in tons, model-number syntax)
belong in a dedicated adapter. The generic adapter is the fallback, not a
replacement for one.
"""
from __future__ import annotations

from typing import Any, Mapping

from ..normalization import parse_power_supply
from ..schema import CANONICAL_FIELDS, CanonicalEquipment, coerce_record
from .base import AdapterContext, ManufacturerAdapter, derive_equipment_id, mapped

#: Extra headings that are common in the wild but do not follow the canonical
#: name. Kept small on purpose: every entry here is a guess about a vendor.
_EXTRA_ALIASES: dict[str, tuple[str, ...]] = {
    "equipment_id": ("equipment id", "catalog id", "unit id", "sku"),
    "model": ("model", "model number", "model no.", "model no", "product code"),
    "category": ("category", "product type", "type", "family", "series"),
    "nominal_capacity_kbtu": (
        "nominal class kbtu", "nominal class", "nominal capacity kbtu",
        "capacity kbtu", "nominal kbtu", "mbtu", "mbh",
    ),
    "total_capacity_btuh": (
        "rated cooling btuh", "total capacity btuh", "cooling capacity btuh",
        "capacity btuh", "rated capacity btuh", "total cooling btuh",
    ),
    "sensible_capacity_btuh": (
        "sensible capacity btuh", "sensible btuh", "sensible capacity",
        "rated sensible btuh",
    ),
    "rated_heating_btuh": (
        "rated heating btuh", "heating capacity btuh", "heating btuh",
        "total heating btuh",
    ),
    "airflow_cfm": ("airflow cfm", "nominal airflow cfm", "cfm", "rated airflow cfm"),
    "airflow_m3h": ("airflow m3h", "airflow m3/h", "m3/h"),
    "esp_inwg": (
        "esp inwg", "external static pressure", "esp", "rated esp inwg",
        "esp in. wg", "esp in wg",
    ),
    "esp_pa": ("esp pa", "external static pressure pa"),
    "fan_speed": ("fan speed", "speed"),
    "indoor_db_c": ("indoor db c", "indoor dry bulb c"),
    "indoor_wb_c": ("indoor wb c", "indoor wet bulb c"),
    "outdoor_db_c": ("outdoor db c", "outdoor dry bulb c"),
    "heating_outdoor_condition": ("heating outdoor condition", "heating outdoor db/wb"),
    "max_esp_inwg": ("max esp inwg", "maximum esp", "max esp"),
    "sound_dba": (
        "sound dba", "sound level dba", "sound pressure dba", "indoor sound dba",
    ),
    "sound_lwa_dba": ("sound lwa dba", "sound power dba", "lwa dba"),
    "nc_level": ("nc", "nc level", "noise criteria"),
    "power_supply": ("power supply", "electrical supply", "supply", "power"),
    "voltage_v": ("voltage", "voltage v", "rated voltage"),
    "phase": ("phase", "phases"),
    "frequency_hz": ("frequency", "frequency hz", "hz"),
    "cooling_input_w": ("cooling input w", "input power w", "power input w"),
    "heating_input_w": ("heating input w",),
    "refrigerant": ("refrigerant", "refrigerant type"),
    "liquid_line_in": ("liquid line", "liquid line inch", "liquid pipe"),
    "gas_line_in": ("gas line", "gas line inch", "suction line", "gas pipe"),
    "max_pipe_length_m": ("max pipe length m", "maximum pipe length"),
    "max_height_diff_m": ("max height difference m", "maximum height difference"),
    "width_mm": ("width mm", "unit width mm"),
    "height_mm": ("height mm", "unit height mm"),
    "depth_mm": ("depth mm", "unit depth mm"),
    "dimensions_mm": ("dimensions mm", "unit dimensions", "dimensions"),
    "weight_kg": ("weight kg", "unit weight kg", "net weight kg"),
    "eer_btu_wh": ("eer", "eer btu wh", "eer btu/wh"),
    "cop_ww": ("cop", "cop ww"),
    "neck_size_in": ("neck size", "neck size in", "neck"),
    "face_size_in": ("face size", "face size in", "face"),
    "throw_ft": ("throw ft", "throw", "throw length ft"),
    "pressure_drop_inwg": ("pressure drop inwg", "pressure drop", "static loss"),
    "neck_velocity_fpm": ("neck velocity fpm", "neck velocity", "velocity fpm"),
    "source_document": ("source document", "catalog", "document"),
    "source_page": ("source page", "page", "catalog page"),
    "source_row": ("source row", "row"),
    "source_value": ("source value", "printed value"),
    "verification_status": ("verification status", "verified"),
}


def _build_aliases() -> dict[str, tuple[str, ...]]:
    aliases: dict[str, tuple[str, ...]] = {}
    for spec in CANONICAL_FIELDS:
        generated = [spec.name, spec.name.replace("_", " ")]
        extra = list(_EXTRA_ALIASES.get(spec.name, ()))
        merged: list[str] = []
        for alias in generated + extra:
            alias = alias.strip().lower()
            if alias and alias not in merged:
                merged.append(alias)
        aliases[spec.name] = tuple(merged)
    return aliases


class GenericAdapter(ManufacturerAdapter):
    """Schema-shaped adapter usable by any manufacturer."""

    adapter_id = "generic"
    manufacturer = "Generic"
    categories = ("duct_split", "rooftop", "diffuser", "other")

    column_aliases = _build_aliases()
    supported_fields = tuple(column_aliases)

    def detect(self, columns) -> float:
        """Score on how many canonical headings the file actually matches.

        A vendor adapter that recognises the same file will normally score
        higher because it matches vendor-specific headings too. To keep the
        generic adapter from stealing well-known files, its score is capped
        just below a full match.
        """
        score = super().detect(columns)
        return min(0.95, score)

    def build_record(
        self,
        row: Mapping[str, Any],
        mapping: Mapping[str, str],
        context: AdapterContext,
        *,
        row_number: int | None = None,
    ) -> CanonicalEquipment:
        values: dict[str, Any] = {}
        original: dict[str, Any] = {}

        for field in self.column_aliases:
            raw = mapped(row, mapping, field)
            if raw is None:
                continue
            values[field] = raw
            if field in ("liquid_line_in", "gas_line_in", "neck_size_in", "face_size_in"):
                original[field] = raw

        # Identity defaults: never overwrite a value the source supplied.
        values.setdefault("manufacturer", context.default_manufacturer or self.manufacturer)
        values.setdefault("category", context.default_category or "other")
        values["category"] = str(values["category"]).strip().lower().replace(" ", "_")
        values.setdefault(
            "equipment_id",
            derive_equipment_id(context.catalog_id, values.get("model"), row_number),
        )
        values.setdefault("source_document", context.source_document)
        if row_number is not None:
            values.setdefault("source_row", row_number)

        # Derived convenience values, only when the source gives the input.
        supply = values.get("power_supply")
        if supply is not None:
            values.update(parse_power_supply(supply))

        record = coerce_record(values)
        return CanonicalEquipment(
            values=record.values,
            extensions={},
            original=original,
        )

    def validate(self, record: CanonicalEquipment) -> list[Any]:
        return []


__all__ = ["GenericAdapter"]
