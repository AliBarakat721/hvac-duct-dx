"""Canonical, manufacturer-neutral catalog schema.

The schema is a contract, not a database table. It says which fields exist,
what unit each field is expressed in, whether a field is required, optional, or
a manufacturer extension, and what makes a value valid. Storage adapters map it
onto whatever physical tables a catalog family already uses.

Design rules enforced here:

* No invented values. A field the source does not publish is ``None`` and is
  listed in :attr:`CanonicalEquipment.missing`; it is never coerced to ``0``.
* No silent zeros. ``0`` is a real number for a few fields (e.g. a zero ESP
  point) but is physically impossible for capacity, airflow, voltage, weight or
  dimensions, so those are flagged.
* Manufacturer extensions are namespaced (``carrier:rooftop_series``) and never
  collide with canonical names.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Iterable, Mapping

from .errors import CatalogSchemaError
from .normalization import (
    canonical_inch,
    canonical_integer,
    canonical_number,
    canonical_text,
)
from .units import CANONICAL_UNITS


class FieldType(StrEnum):
    """Physical type of a canonical field."""

    STRING = "string"
    NUMBER = "number"
    INTEGER = "integer"
    BOOLEAN = "boolean"


class FieldStatus(StrEnum):
    """Whether a field must be present, may be present, or is vendor-specific."""

    REQUIRED = "required"
    OPTIONAL = "optional"
    EXTENSION = "extension"


class IssueSeverity(StrEnum):
    """Severity of a validation finding."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class FieldSpec:
    """Definition of one canonical field."""

    name: str
    type: FieldType
    status: FieldStatus
    unit: str | None = None
    description: str = ""
    non_negative: bool = False
    zero_is_invalid: bool = False

    def coerce(self, value: Any) -> Any:
        """Convert a raw value to this field's canonical type.

        Returns ``None`` when the value is blank or unparseable, so a caller can
        record it as missing rather than as zero.
        """
        if value is None:
            return None
        if self.type is FieldType.STRING:
            return canonical_text(value)
        if self.type is FieldType.NUMBER:
            return canonical_number(value)
        if self.type is FieldType.INTEGER:
            return canonical_integer(value)
        if self.type is FieldType.BOOLEAN:
            from .normalization import normalize_boolean

            return normalize_boolean(value)
        raise CatalogSchemaError(f"unsupported field type {self.type!r}")


def _f(name, type_, status, unit=None, description="", **kwargs) -> FieldSpec:
    return FieldSpec(
        name=name, type=type_, status=status, unit=unit,
        description=description, **kwargs,
    )


#: The canonical field catalogue. Order is presentation order in previews.
CANONICAL_FIELDS: tuple[FieldSpec, ...] = (
    # -- identity ---------------------------------------------------------
    _f("equipment_id", FieldType.STRING, FieldStatus.REQUIRED,
       description="Stable catalog-scoped identifier for one selectable unit."),
    _f("manufacturer", FieldType.STRING, FieldStatus.REQUIRED,
       description="Manufacturer or brand as printed by the source."),
    _f("model", FieldType.STRING, FieldStatus.REQUIRED,
       description="Model designation used in schedules and on nameplates."),
    _f("category", FieldType.STRING, FieldStatus.REQUIRED,
       description="Equipment family: duct_split, rooftop, diffuser, ..."),
    # -- capacity ---------------------------------------------------------
    _f("nominal_capacity_btuh", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="Btu/h", description="Nominal class capacity.", non_negative=True,
       zero_is_invalid=True),
    _f("total_capacity_btuh", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="Btu/h", description="Rated total cooling capacity.",
       non_negative=True, zero_is_invalid=True),
    _f("sensible_capacity_btuh", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="Btu/h", description="Rated sensible cooling capacity.",
       non_negative=True),
    _f("rated_heating_btuh", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="Btu/h", description="Rated heating capacity.",
       non_negative=True, zero_is_invalid=True),
    _f("nominal_capacity_kbtu", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="kBtu/h", description="Nominal class in thousands of Btu/h.",
       non_negative=True, zero_is_invalid=True),
    # -- air side ---------------------------------------------------------
    _f("airflow_cfm", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="cfm", description="Airflow at the catalog operating point.",
       non_negative=True, zero_is_invalid=True),
    _f("airflow_m3h", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="m3/h", description="Airflow in SI units when published.",
       non_negative=True),
    _f("esp_inwg", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="in.wg", description="External static pressure.", non_negative=True),
    _f("esp_pa", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="Pa", description="External static pressure in pascals.",
       non_negative=True),
    _f("max_esp_inwg", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="in.wg", description="Maximum published external static pressure.",
       non_negative=True),
    # -- published operating-point conditions ----------------------------
    _f("fan_speed", FieldType.STRING, FieldStatus.OPTIONAL,
       description="Fan speed exactly as published by the manufacturer."),
    _f("indoor_db_c", FieldType.NUMBER, FieldStatus.OPTIONAL, unit="°C",
       description="Indoor dry-bulb condition for this performance point."),
    _f("indoor_wb_c", FieldType.NUMBER, FieldStatus.OPTIONAL, unit="°C",
       description="Indoor wet-bulb condition for this performance point."),
    _f("outdoor_db_c", FieldType.NUMBER, FieldStatus.OPTIONAL, unit="°C",
       description="Outdoor dry-bulb condition for this cooling performance point."),
    _f("heating_outdoor_condition", FieldType.STRING, FieldStatus.OPTIONAL,
       description="Exact heating outdoor condition label as printed by the manufacturer."),
    # -- acoustics --------------------------------------------------------
    _f("sound_dba", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="dB(A)", description="Sound pressure or power level.",
       non_negative=True, zero_is_invalid=True),
    _f("sound_lwa_dba", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="dB(A)", description="Sound power level, when published.",
       non_negative=True),
    _f("nc_level", FieldType.STRING, FieldStatus.OPTIONAL,
       description="Noise criteria label, which may be a range like '<20'."),
    # -- electrical -------------------------------------------------------
    _f("voltage_v", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="V", description="Nominal supply voltage.", non_negative=True,
       zero_is_invalid=True),
    _f("voltage_min_v", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="V", description="Lower bound of a printed voltage range.",
       non_negative=True),
    _f("voltage_max_v", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="V", description="Upper bound of a printed voltage range.",
       non_negative=True),
    _f("phase", FieldType.INTEGER, FieldStatus.OPTIONAL,
       description="Supply phase count (1 or 3).", non_negative=True),
    _f("frequency_hz", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="Hz", description="Supply frequency.", non_negative=True),
    _f("power_supply", FieldType.STRING, FieldStatus.OPTIONAL,
       description="Supply string exactly as printed, e.g. '220-240/1/50'."),
    _f("cooling_input_w", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="W", description="Cooling electrical input.", non_negative=True),
    _f("heating_input_w", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="W", description="Heating electrical input.", non_negative=True),
    # -- refrigerant / piping --------------------------------------------
    _f("refrigerant", FieldType.STRING, FieldStatus.OPTIONAL,
       description="Refrigerant designation, e.g. R410A."),
    _f("liquid_line_in", FieldType.STRING, FieldStatus.OPTIONAL,
       unit="in", description="Liquid line size, canonicalized (e.g. '3/8')."),
    _f("gas_line_in", FieldType.STRING, FieldStatus.OPTIONAL,
       unit="in", description="Gas line size, canonicalized (e.g. '5/8')."),
    _f("max_pipe_length_m", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="m", description="Maximum equivalent pipe length.",
       non_negative=True),
    _f("max_height_diff_m", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="m", description="Maximum indoor/outdoor height difference.",
       non_negative=True),
    # -- geometry ---------------------------------------------------------
    _f("width_mm", FieldType.NUMBER, FieldStatus.OPTIONAL, unit="mm",
       description="Unit width.", non_negative=True, zero_is_invalid=True),
    _f("height_mm", FieldType.NUMBER, FieldStatus.OPTIONAL, unit="mm",
       description="Unit height.", non_negative=True, zero_is_invalid=True),
    _f("depth_mm", FieldType.NUMBER, FieldStatus.OPTIONAL, unit="mm",
       description="Unit depth.", non_negative=True, zero_is_invalid=True),
    _f("dimensions_mm", FieldType.STRING, FieldStatus.OPTIONAL,
       description="Dimensions string exactly as printed."),
    _f("weight_kg", FieldType.NUMBER, FieldStatus.OPTIONAL, unit="kg",
       description="Unit weight.", non_negative=True, zero_is_invalid=True),
    # -- performance ratios ----------------------------------------------
    _f("eer_btu_wh", FieldType.NUMBER, FieldStatus.OPTIONAL, unit="Btu/(W.h)",
       description="Energy efficiency ratio.", non_negative=True),
    _f("cop_ww", FieldType.NUMBER, FieldStatus.OPTIONAL, unit="W/W",
       description="Coefficient of performance.", non_negative=True),
    # -- diffuser-specific (optional for other families) ------------------
    _f("neck_size_in", FieldType.STRING, FieldStatus.OPTIONAL, unit="in",
       description="Diffuser neck size."),
    _f("face_size_in", FieldType.STRING, FieldStatus.OPTIONAL, unit="in",
       description="Diffuser face size."),
    _f("throw_ft", FieldType.NUMBER, FieldStatus.OPTIONAL, unit="ft",
       description="Published throw.", non_negative=True),
    _f("pressure_drop_inwg", FieldType.NUMBER, FieldStatus.OPTIONAL,
       unit="in.wg", description="Diffuser total pressure.",
       non_negative=True),
    _f("neck_velocity_fpm", FieldType.NUMBER, FieldStatus.OPTIONAL, unit="fpm",
       description="Neck velocity.", non_negative=True),
    # -- provenance -------------------------------------------------------
    _f("source_document", FieldType.STRING, FieldStatus.REQUIRED,
       description="Human-readable source document name."),
    _f("source_page", FieldType.INTEGER, FieldStatus.OPTIONAL, unit="page",
       description="Printed page number in the source document."),
    _f("source_row", FieldType.INTEGER, FieldStatus.OPTIONAL,
       description="Row index within the source table or file."),
    _f("source_value", FieldType.STRING, FieldStatus.OPTIONAL,
       description="Original, unnormalized source text for the primary value."),
    _f("verification_status", FieldType.STRING, FieldStatus.OPTIONAL,
       description="Transcription/verification state of this record."),
)

FIELD_INDEX: dict[str, FieldSpec] = {spec.name: spec for spec in CANONICAL_FIELDS}

REQUIRED_FIELDS: tuple[str, ...] = tuple(
    spec.name for spec in CANONICAL_FIELDS if spec.status is FieldStatus.REQUIRED
)
OPTIONAL_FIELDS: tuple[str, ...] = tuple(
    spec.name for spec in CANONICAL_FIELDS if spec.status is FieldStatus.OPTIONAL
)

#: Fields whose printed value is an inch fraction and must go through
#: :func:`catalog.normalization.canonical_inch`.
INCH_FIELDS = frozenset({"liquid_line_in", "gas_line_in", "neck_size_in", "face_size_in"})

#: Canonical unit lookup, re-exported for convenience.
FIELD_UNITS: dict[str, str] = dict(CANONICAL_UNITS)


@dataclass(frozen=True)
class ValidationIssue:
    """One concrete problem found in one record."""

    field: str
    severity: IssueSeverity
    message: str
    row_number: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "severity": str(self.severity),
            "message": self.message,
            "row_number": self.row_number,
        }


@dataclass(frozen=True)
class CatalogProvenance:
    """Immutable record of where one catalog row came from."""

    catalog_id: str
    manufacturer: str
    catalog_name: str
    catalog_version: str
    source_path: str
    source_sha256: str
    source_document: str
    imported_at: str
    importer_version: str
    adapter_id: str
    row_number: int | None = None
    import_status: str = "imported"
    validation_status: str = "valid"
    import_run_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "catalog_id": self.catalog_id,
            "manufacturer": self.manufacturer,
            "catalog_name": self.catalog_name,
            "catalog_version": self.catalog_version,
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "source_document": self.source_document,
            "imported_at": self.imported_at,
            "importer_version": self.importer_version,
            "adapter_id": self.adapter_id,
            "row_number": self.row_number,
            "import_status": self.import_status,
            "validation_status": self.validation_status,
            "import_run_id": self.import_run_id,
        }


@dataclass(frozen=True)
class CanonicalEquipment:
    """One equipment record in canonical form.

    ``values`` holds only canonical field names. ``extensions`` holds
    manufacturer-specific fields, namespaced with the adapter id.
    """

    values: Mapping[str, Any]
    extensions: Mapping[str, Any] = field(default_factory=dict)
    provenance: CatalogProvenance | None = None
    original: Mapping[str, Any] = field(default_factory=dict)

    # -- accessors -------------------------------------------------------
    def get(self, name: str, default: Any = None) -> Any:
        return self.values.get(name, default)

    def require(self, name: str) -> Any:
        value = self.values.get(name)
        if value is None:
            raise CatalogSchemaError(f"required canonical field {name!r} is missing")
        return value

    @property
    def missing(self) -> tuple[str, ...]:
        """Optional and required fields that the source did not publish."""
        return tuple(
            name for name in (*REQUIRED_FIELDS, *OPTIONAL_FIELDS)
            if self.values.get(name) is None
        )

    @property
    def missing_required(self) -> tuple[str, ...]:
        return tuple(name for name in REQUIRED_FIELDS if self.values.get(name) is None)

    @property
    def equipment_id(self) -> str | None:
        return self.values.get("equipment_id")

    @property
    def manufacturer(self) -> str | None:
        return self.values.get("manufacturer")

    @property
    def model(self) -> str | None:
        return self.values.get("model")

    @property
    def category(self) -> str | None:
        return self.values.get("category")

    def with_provenance(self, provenance: CatalogProvenance) -> "CanonicalEquipment":
        """Attach provenance, but never replace provenance already present.

        A record that already knows where it came from is authoritative. Later
        stages (reconciliation, manual override, re-import) must add a new
        record or an audit entry rather than silently rewriting history.
        """
        if self.provenance is not None:
            return self
        return CanonicalEquipment(
            values=dict(self.values),
            extensions=dict(self.extensions),
            provenance=provenance,
            original=dict(self.original),
        )

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = dict(self.values)
        payload["extensions"] = dict(self.extensions)
        payload["missing"] = list(self.missing)
        if self.provenance is not None:
            payload["provenance"] = self.provenance.as_dict()
        return payload


def coerce_record(
    raw: Mapping[str, Any],
    *,
    extensions: Iterable[str] = (),
) -> CanonicalEquipment:
    """Coerce a raw mapping of canonical names into a :class:`CanonicalEquipment`.

    Unknown keys raise :class:`CatalogSchemaError` unless they are declared as
    extensions, which keeps typos from silently disappearing.
    """
    extension_names = set(extensions)
    values: dict[str, Any] = {}
    extension_values: dict[str, Any] = {}
    for key, value in raw.items():
        if key in FIELD_INDEX:
            spec = FIELD_INDEX[key]
            if spec.name in INCH_FIELDS:
                values[key] = canonical_inch(value)
            else:
                values[key] = spec.coerce(value)
        elif key in extension_names:
            extension_values[key] = value
        else:
            raise CatalogSchemaError(f"unknown canonical field {key!r}")
    return CanonicalEquipment(values=values, extensions=extension_values)


def validate_record(
    record: CanonicalEquipment,
    *,
    row_number: int | None = None,
) -> list[ValidationIssue]:
    """Validate one canonical record and return every finding.

    An empty list means the record is storable. ``ERROR`` findings block storage;
    ``WARNING`` findings are recorded but do not block.
    """
    issues: list[ValidationIssue] = []

    for name in REQUIRED_FIELDS:
        value = record.values.get(name)
        if value is None or (isinstance(value, str) and not value.strip()):
            issues.append(ValidationIssue(
                field=name, severity=IssueSeverity.ERROR,
                message=f"required field {name!r} is missing", row_number=row_number,
            ))

    for name, value in record.values.items():
        spec = FIELD_INDEX.get(name)
        if spec is None or value is None:
            continue
        if spec.type in (FieldType.NUMBER, FieldType.INTEGER) and not isinstance(
            value, (int, float)
        ):
            issues.append(ValidationIssue(
                field=name, severity=IssueSeverity.ERROR,
                message=f"{name!r} is not numeric: {value!r}", row_number=row_number,
            ))
            continue
        if spec.non_negative and isinstance(value, (int, float)) and value < 0:
            issues.append(ValidationIssue(
                field=name, severity=IssueSeverity.ERROR,
                message=f"{name!r} must be non-negative, got {value!r}",
                row_number=row_number,
            ))
        if spec.zero_is_invalid and isinstance(value, (int, float)) and value == 0:
            issues.append(ValidationIssue(
                field=name, severity=IssueSeverity.WARNING,
                message=(
                    f"{name!r} is 0, which is physically implausible; "
                    "verify the source cell rather than treating it as measured"
                ),
                row_number=row_number,
            ))

    if record.values.get("phase") not in (None, 1, 3):
        issues.append(ValidationIssue(
            field="phase", severity=IssueSeverity.WARNING,
            message=f"unexpected phase value {record.values.get('phase')!r}",
            row_number=row_number,
        ))

    total = record.values.get("total_capacity_btuh")
    sensible = record.values.get("sensible_capacity_btuh")
    if isinstance(total, (int, float)) and isinstance(sensible, (int, float)):
        if sensible > total + 1e-6:
            issues.append(ValidationIssue(
                field="sensible_capacity_btuh", severity=IssueSeverity.ERROR,
                message=(
                    f"sensible capacity {sensible} exceeds total capacity {total}"
                ),
                row_number=row_number,
            ))

    return issues


def has_errors(issues: Iterable[ValidationIssue]) -> bool:
    """True when any finding blocks storage."""
    return any(issue.severity is IssueSeverity.ERROR for issue in issues)


def describe_schema() -> list[dict[str, Any]]:
    """Machine-readable schema description for docs and the UI."""
    return [
        {
            "name": spec.name,
            "type": str(spec.type),
            "status": str(spec.status),
            "unit": spec.unit,
            "description": spec.description,
            "non_negative": spec.non_negative,
            "zero_is_invalid": spec.zero_is_invalid,
        }
        for spec in CANONICAL_FIELDS
    ]
