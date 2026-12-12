"""Typed equipment requirements derived from room engineering results.

Phase 3 connects the room engineering workflow to the Phase 1 selection engine.
The bridge is a single, explicit :class:`EquipmentRequirement`: the engineering
loads and constraints for one room or system, with units stated, validation
status recorded, and its origin (which room, which system, which source) kept
so a confirmed selection can always be traced back.

Capacity and airflow are deliberately **separate** constraints. A catalog unit
that delivers enough Btu/h is not thereby proven to deliver the design airflow,
and a unit that moves enough air is not thereby proven to meet the load. The
requirement keeps both, and the evaluator checks both independently.

The room engineering interface is consumed through a narrow protocol rather than
by importing any Phase 2 parser. The official Phase 2 contract
(``room-engineering/v1``) is adapted explicitly in
:mod:`equipment_selection.room_adapter`, which converts the canonical SI room
values (W, m³/s) into the catalog units used here (Btu/h, CFM) and records the
conversion in the requirement provenance. :class:`RoomEngineeringInput` and
:func:`requirement_from_room` remain the unit-stated, mapping-friendly surface so
legacy system dictionaries and the official Phase 2 model both work without a
second room model.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from calculation_context import CalculationContext
from hap.normalization import parse_number

#: Canonical application labels. A requirement's application decides which
#: catalog categories are eligible; it is never inferred from a model name.
APPLICATION_DUCT_SPLIT = "duct_split"
APPLICATION_ROOFTOP = "rooftop"
APPLICATION_DIFFUSER = "diffuser"
APPLICATION_UNKNOWN = "unknown"

#: Default application -> eligible catalog categories. Configurable through
#: :class:`SelectionPolicy`; documented here so the mapping is reviewable.
DEFAULT_APPLICATION_CATEGORIES: Mapping[str, tuple[str, ...]] = {
    APPLICATION_DUCT_SPLIT: ("duct_split",),
    APPLICATION_ROOFTOP: ("rooftop",),
    APPLICATION_DIFFUSER: ("diffuser",),
    APPLICATION_UNKNOWN: ("duct_split", "rooftop"),
}

#: Unit conversion factors used at the boundary. Kept explicit so no value is
#: silently reinterpreted.
BTUH_PER_KW = 3412.141633
CFM_PER_M3H = 0.588578


class RequirementStatus(StrEnum):
    """Validation state of a requirement."""

    VALID = "valid"
    INCOMPLETE = "incomplete"
    INVALID = "invalid"


class IssueSeverity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True)
class RequirementIssue:
    """One validation finding on a requirement."""

    field: str
    message: str
    severity: IssueSeverity = IssueSeverity.ERROR

    def as_dict(self) -> dict[str, str]:
        return {
            "field": self.field,
            "message": self.message,
            "severity": str(self.severity),
        }


@dataclass(frozen=True)
class SelectionPolicy:
    """Documented, configurable engineering policy.

    Every number here has an engineering basis and is versioned, so a saved
    selection can record the policy it was made under. Nothing in the evaluator
    applies an undocumented safety factor: the margins below are the only
    adjustments, they default to zero, and they are applied once.
    """

    version: str = "phase3-policy-1"
    #: Applied to the design load before comparison. Zero by default: the room
    #: engineering result is already the design value. When a project chooses a
    #: margin it is stated here and recorded on every confirmed selection.
    capacity_margin_percent: float = 0.0
    sensible_margin_percent: float = 0.0
    airflow_margin_percent: float = 0.0
    heating_margin_percent: float = 0.0
    #: A unit whose rated total capacity exceeds the requirement by more than
    #: this ratio is reported as excessive rather than quietly ranked first.
    #: 1.5 is the default review threshold for a discrete catalog step.
    max_oversize_ratio: float = 1.5
    #: Above this ratio the unit is still compatible but carries an oversize
    #: warning and a ranking penalty.
    preferred_oversize_ratio: float = 1.15
    #: Whether a missing sensible/heating/airflow requirement is a hard failure.
    require_sensible: bool = True
    require_heating: bool = False
    require_airflow: bool = True
    #: Missing optional catalog fields are reported, never assumed.
    report_missing_optional: bool = True
    application_categories: Mapping[str, tuple[str, ...]] = field(
        default_factory=lambda: dict(DEFAULT_APPLICATION_CATEGORIES)
    )

    def __post_init__(self) -> None:
        if not isinstance(self.version, str) or not self.version.strip():
            raise ValueError("selection policy version must be a non-empty string")
        margins = (
            "capacity_margin_percent", self.capacity_margin_percent,
            "sensible_margin_percent", self.sensible_margin_percent,
            "airflow_margin_percent", self.airflow_margin_percent,
            "heating_margin_percent", self.heating_margin_percent,
        )
        for field_name, value in zip(margins[::2], margins[1::2]):
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(float(value)) or value < 0):
                raise ValueError(f"{field_name} must be finite and non-negative")
        for field_name, value in (
            ("max_oversize_ratio", self.max_oversize_ratio),
            ("preferred_oversize_ratio", self.preferred_oversize_ratio),
        ):
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(float(value)) or value < 1):
                raise ValueError(f"{field_name} must be finite and at least 1")
        if self.preferred_oversize_ratio > self.max_oversize_ratio:
            raise ValueError("preferred_oversize_ratio cannot exceed max_oversize_ratio")
        for field_name in ("require_sensible", "require_heating", "require_airflow",
                           "report_missing_optional"):
            if not isinstance(getattr(self, field_name), bool):
                raise ValueError(f"{field_name} must be boolean")
        if not isinstance(self.application_categories, Mapping):
            raise ValueError("application_categories must be a mapping")
        for category_key, categories in self.application_categories.items():
            if not isinstance(category_key, str) or not category_key.strip():
                raise ValueError("application category keys must be non-empty strings")
            if (not isinstance(categories, (tuple, list))
                    or any(not isinstance(item, str) or not item.strip() for item in categories)):
                raise ValueError("each application category value must be a sequence of non-empty strings")

    def categories_for(self, application: str) -> tuple[str, ...]:
        return tuple(
            self.application_categories.get(
                application, self.application_categories.get(APPLICATION_UNKNOWN, ())
            )
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "capacity_margin_percent": self.capacity_margin_percent,
            "sensible_margin_percent": self.sensible_margin_percent,
            "airflow_margin_percent": self.airflow_margin_percent,
            "heating_margin_percent": self.heating_margin_percent,
            "max_oversize_ratio": self.max_oversize_ratio,
            "preferred_oversize_ratio": self.preferred_oversize_ratio,
            "require_sensible": self.require_sensible,
            "require_heating": self.require_heating,
            "require_airflow": self.require_airflow,
            "report_missing_optional": self.report_missing_optional,
            "application_categories": {
                key: list(value) for key, value in self.application_categories.items()
            },
        }


@runtime_checkable
class RoomEngineeringResult(Protocol):
    """The minimum room engineering surface Phase 3 consumes.

    This is the adapter boundary. A Phase 2 room result satisfies it by exposing
    these attributes (or by being converted to :class:`RoomEngineeringInput`).
    Units are fixed by :data:`REQUIRED_ROOM_FIELDS`.
    """

    room_id: str
    room_name: str
    system_id: str
    total_btuh: float
    sensible_btuh: float
    heating_btuh: float
    airflow_cfm: float


#: Fields and units this phase requires from room engineering. Documented so the
#: Phase 2 contract can be compared field by field.
REQUIRED_ROOM_FIELDS: Mapping[str, str] = {
    "room_id": "stable identifier",
    "room_name": "display name",
    "system_id": "system/zone grouping identifier",
    "total_btuh": "Btu/h",
    "sensible_btuh": "Btu/h",
    "heating_btuh": "Btu/h",
    "airflow_cfm": "CFM",
}


@dataclass(frozen=True)
class RoomEngineeringInput:
    """A concrete, unit-stated room engineering result."""

    room_id: str
    room_name: str
    system_id: str
    total_btuh: float
    sensible_btuh: float = 0.0
    heating_btuh: float = 0.0
    airflow_cfm: float = 0.0
    design_indoor_db_c: float | None = None
    design_indoor_wb_c: float | None = None
    design_outdoor_db_c: float | None = None
    application: str = APPLICATION_DUCT_SPLIT
    source: str = "room_engineering"
    value_states: Mapping[str, str] = field(default_factory=dict)
    value_raw: Mapping[str, Any] = field(default_factory=dict)
    value_units: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, room: Mapping[str, Any]) -> "RoomEngineeringInput":
        """Build from the legacy room/system mapping.

        Accepts the keys the application already uses (``total_btu``,
        ``sensible_btu``, ``cfm``, ``heating_btu``) as well as the explicit
        ``*_btuh``/``airflow_cfm`` names, so existing system records and a future
        Phase 2 contract both work. Units are read from ``room["units"]`` when
        present; otherwise the documented defaults apply.
        """
        units = dict(room.get("units") or {})
        thermal_unit = str(units.get("thermal_load", "Btu/hr")).strip().lower().replace(" ", "")
        airflow_unit = str(units.get("airflow", "CFM")).strip().lower().replace(" ", "")
        states: dict[str, str] = {}
        raw_values: dict[str, Any] = {}

        def thermal(field_name: str, *keys: str) -> float:
            value, state, raw, _ = _parse_input_number(room, keys)
            states[field_name] = state
            raw_values[field_name] = raw
            factors = {
                "btu/hr": 1.0, "btu/h": 1.0, "btuh": 1.0,
                "mbh": 1000.0, "kw": BTUH_PER_KW, "kilowatt": BTUH_PER_KW,
                "w": BTUH_PER_KW / 1000.0, "ton": 12000.0, "tons": 12000.0,
            }
            factor = factors.get(thermal_unit)
            if factor is None and state == "extracted":
                states[field_name] = "invalid"
                return 0.0
            return (value or 0.0) * (factor or 1.0)

        airflow_value, airflow_state, airflow_raw, _ = _parse_input_number(
            room, ("airflow_cfm", "cfm", "design_cfm")
        )
        states["airflow"] = airflow_state
        raw_values["airflow"] = airflow_raw
        airflow_factors = {
            "cfm": 1.0, "m3/h": CFM_PER_M3H, "m3h": CFM_PER_M3H,
            "m³/h": CFM_PER_M3H, "m3/s": 2118.8800032893,
            "m³/s": 2118.8800032893, "l/s": 2.1188800032893,
        }
        airflow_factor = airflow_factors.get(airflow_unit)
        if airflow_factor is None and airflow_state == "extracted":
            states["airflow"] = "invalid"
        airflow = (airflow_value or 0.0) * (airflow_factor or 1.0)

        name = str(room.get("room_name") or room.get("name") or "").strip()
        room_id = str(room.get("room_id") or room.get("id") or "").strip()
        system_id = str(room.get("system_id") or room.get("system") or "").strip()
        return cls(
            room_id=room_id,
            room_name=name or room_id,
            system_id=system_id,
            total_btuh=thermal("total", "total_capacity_btuh", "total_btuh", "total_btu"),
            sensible_btuh=thermal("sensible", "sensible_capacity_btuh", "sensible_btuh", "sensible_btu"),
            heating_btuh=thermal("heating", "heating_capacity_btuh", "heating_btuh", "heating_btu"),
            airflow_cfm=airflow,
            design_indoor_db_c=_optional_number(room, "design_indoor_db_c"),
            design_indoor_wb_c=_optional_number(room, "design_indoor_wb_c"),
            design_outdoor_db_c=_optional_number(room, "design_outdoor_db_c", "outdoor_db_c", "outdoor"),
            application=str(room.get("application") or APPLICATION_DUCT_SPLIT),
            source=str(room.get("source") or "room_engineering"),
            value_states=states,
            value_raw=raw_values,
            value_units={
                "total": thermal_unit, "sensible": thermal_unit,
                "heating": thermal_unit, "airflow": airflow_unit,
            },
        )


@dataclass(frozen=True)
class EquipmentRequirement:
    """One room or system's equipment requirement, with units and provenance."""

    room_id: str
    room_name: str
    system_id: str
    application: str
    required_total_capacity_btuh: float
    required_sensible_capacity_btuh: float | None = None
    required_heating_capacity_btuh: float | None = None
    required_airflow_cfm: float | None = None
    design_indoor_db_c: float | None = None
    design_indoor_wb_c: float | None = None
    design_outdoor_db_c: float | None = None
    required_esp_inwg: float | None = None
    max_sound_dba: float | None = None
    phase: str = "Any"
    voltage_v: float | None = None
    equipment_type: str | None = None
    quantity: int = 1
    units: Mapping[str, str] = field(
        default_factory=lambda: {
            "thermal_load": "Btu/hr",
            "airflow": "CFM",
            "static_pressure": "in.wg",
        }
    )
    source: str = "room_engineering"
    status: RequirementStatus = RequirementStatus.VALID
    issues: tuple[RequirementIssue, ...] = ()
    policy_version: str = "phase3-policy-1"
    #: Traceability back to the room engineering source. Populated by the Phase 2
    #: adapter with the contract id, source report, source sections, raw values
    #: and units, the conversion factors applied, and the room validation state.
    #: Empty for legacy mapping-based requirements.
    provenance: Mapping[str, Any] = field(default_factory=dict)

    @property
    def is_valid(self) -> bool:
        return self.status is RequirementStatus.VALID

    @property
    def has_errors(self) -> bool:
        return any(issue.severity is IssueSeverity.ERROR for issue in self.issues)

    def with_policy(self, policy: SelectionPolicy) -> "EquipmentRequirement":
        """Return this requirement stamped with the policy version in force."""
        return replace(self, policy_version=policy.version)

    def as_dict(self) -> dict[str, Any]:
        return {
            "room_id": self.room_id,
            "room_name": self.room_name,
            "system_id": self.system_id,
            "application": self.application,
            "required_total_capacity_btuh": self.required_total_capacity_btuh,
            "required_sensible_capacity_btuh": self.required_sensible_capacity_btuh,
            "required_heating_capacity_btuh": self.required_heating_capacity_btuh,
            "required_airflow_cfm": self.required_airflow_cfm,
            "design_indoor_db_c": self.design_indoor_db_c,
            "design_indoor_wb_c": self.design_indoor_wb_c,
            "design_outdoor_db_c": self.design_outdoor_db_c,
            "required_esp_inwg": self.required_esp_inwg,
            "max_sound_dba": self.max_sound_dba,
            "phase": self.phase,
            "voltage_v": self.voltage_v,
            "equipment_type": self.equipment_type,
            "quantity": self.quantity,
            "units": dict(self.units),
            "source": self.source,
            "status": str(self.status),
            "issues": [issue.as_dict() for issue in self.issues],
            "policy_version": self.policy_version,
            "provenance": dict(self.provenance),
        }


def _parse_input_number(source: Mapping[str, Any], keys: tuple[str, ...]) -> tuple[float | None, str, Any, str | None]:
    """Parse engineering numbers with the shared HAP/room normalizer."""
    for key in keys:
        if key not in source:
            continue
        parsed = parse_number(source[key])
        if parsed.state == "missing":
            continue
        if parsed.state == "invalid":
            return None, "invalid", parsed.raw, key
        return parsed.value, "extracted", parsed.raw, key
    return None, "missing", None, None


def _first_number(source: Mapping[str, Any], keys: tuple[str, ...]) -> float:
    value, state, _, _ = _parse_input_number(source, keys)
    return value if state == "extracted" and value is not None else 0.0


def _optional_number(source: Mapping[str, Any], *keys: str) -> float | None:
    value, state, _, _ = _parse_input_number(source, keys)
    return value if state == "extracted" else None


def _require_room_ready_for_calculation(
    room_id: str,
    system_id: str,
    *,
    room_registry: Any | None,
    project_key: str | None,
    calculation_context: CalculationContext | None,
) -> None:
    """Enforce readiness using explicit canonical or legacy authorization."""
    if calculation_context is not None:
        if room_registry is not None or project_key is not None:
            raise ValueError("Use calculation_context instead of separate registry arguments.")
        calculation_context.require_ready(room_id, expected_system_id=system_id or None)
        return
    if room_registry is None:
        return
    if not room_id:
        raise ValueError(
            "Canonical room approval is required before calculation; room identifier is missing."
        )
    room_registry.require_ready_for_calculation(
        room_id,
        expected_system_id=system_id or None,
        expected_project_key=project_key,
    )


def requirement_from_room(
    room: RoomEngineeringResult | Mapping[str, Any],
    *,
    system_id: str | None = None,
    application: str | None = None,
    equipment_type: str | None = None,
    required_esp_inwg: float | None = None,
    required_esp_source_reference: str | None = None,
    required_esp_source_kind: str | None = None,
    max_sound_dba: float | None = None,
    phase: str = "Any",
    voltage_v: float | None = None,
    quantity: int = 1,
    policy: SelectionPolicy | None = None,
    provenance: Mapping[str, Any] | None = None,
    room_registry: Any | None = None,
    project_key: str | None = None,
    calculation_context: CalculationContext | None = None,
) -> EquipmentRequirement:
    """Build and validate a requirement from a room engineering result.

    ``room`` may be a :class:`RoomEngineeringInput`, any object exposing the
    protocol attributes, or a mapping. Nothing is guessed: a missing total load
    produces an ``INCOMPLETE`` requirement rather than a zero-capacity search.
    """
    policy = policy or SelectionPolicy()
    if isinstance(room, Mapping):
        source = RoomEngineeringInput.from_mapping(room)
    elif isinstance(room, RoomEngineeringInput):
        source = room
    else:
        source = RoomEngineeringInput.from_mapping({
            "room_id": getattr(room, "room_id", None),
            "room_name": getattr(room, "room_name", None),
            "system_id": getattr(room, "system_id", None),
            "total_btuh": getattr(room, "total_btuh", None),
            "sensible_btuh": getattr(room, "sensible_btuh", None),
            "heating_btuh": getattr(room, "heating_btuh", None),
            "airflow_cfm": getattr(room, "airflow_cfm", None),
            "design_indoor_db_c": getattr(room, "design_indoor_db_c", None),
            "design_indoor_wb_c": getattr(room, "design_indoor_wb_c", None),
            "design_outdoor_db_c": getattr(room, "design_outdoor_db_c", None),
            "application": getattr(room, "application", APPLICATION_DUCT_SPLIT),
            "source": getattr(room, "source", "room_engineering"),
        })

    resolved_system = (system_id or source.system_id or "").strip()
    _require_room_ready_for_calculation(
        source.room_id.strip(), resolved_system,
        room_registry=room_registry, project_key=project_key,
        calculation_context=calculation_context,
    )

    issues: list[RequirementIssue] = []
    if not source.room_id:
        issues.append(RequirementIssue("room_id", "room identifier is missing"))
    if not source.room_name:
        issues.append(RequirementIssue("room_name", "room name is missing"))
    if not resolved_system:
        issues.append(RequirementIssue("system_id", "system identifier is missing"))

    total = float(source.total_btuh or 0.0)
    sensible = float(source.sensible_btuh or 0.0)
    heating = float(source.heating_btuh or 0.0)
    airflow = float(source.airflow_cfm or 0.0)
    states = dict(source.value_states or {})
    numeric_values = {"total": total, "sensible": sensible, "heating": heating, "airflow": airflow}
    for field_name, number in numeric_values.items():
        if not math.isfinite(number):
            states[field_name] = "invalid"
            issues.append(RequirementIssue(field_name, f"{field_name} engineering value must be finite"))
            numeric_values[field_name] = 0.0
    total, sensible, heating, airflow = (
        numeric_values["total"], numeric_values["sensible"],
        numeric_values["heating"], numeric_values["airflow"],
    )
    for field_name, attribute in (
        ("total", "total_btuh"), ("sensible", "sensible_btuh"),
        ("heating", "heating_btuh"), ("airflow", "airflow_cfm"),
    ):
        states.setdefault(field_name, "missing" if getattr(source, attribute) is None else "extracted")
        required_field = (
            field_name == "total"
            or (field_name == "sensible" and policy.require_sensible)
            or (field_name == "airflow" and policy.require_airflow)
            or (field_name == "heating" and policy.require_heating)
        )
        if states[field_name] == "invalid" and required_field:
            issues.append(RequirementIssue(field_name, f"{field_name} engineering value is invalid"))

    if total <= 0 or states["total"] == "missing":
        issues.append(RequirementIssue(
            "required_total_capacity_btuh",
            "total cooling load is missing or zero; equipment cannot be sized",
            IssueSeverity.WARNING,
        ))
    if policy.require_sensible and (sensible <= 0 or states["sensible"] == "missing"):
        issues.append(RequirementIssue(
            "required_sensible_capacity_btuh",
            "required sensible cooling load is missing or zero",
            IssueSeverity.WARNING,
        ))
    if policy.require_airflow and (airflow <= 0 or states["airflow"] == "missing"):
        issues.append(RequirementIssue(
            "required_airflow_cfm",
            "required supply airflow is missing or zero",
            IssueSeverity.WARNING,
        ))
    if policy.require_heating and (heating <= 0 or states["heating"] == "missing"):
        issues.append(RequirementIssue(
            "required_heating_capacity_btuh",
            "required heating load is missing or zero",
            IssueSeverity.WARNING,
        ))
    if total < 0 or sensible < 0 or heating < 0 or airflow < 0:
        issues.append(
            RequirementIssue(
                "loads", "loads and airflow must not be negative", IssueSeverity.ERROR
            )
        )
    if sensible > total > 0:
        issues.append(
            RequirementIssue(
                "required_sensible_capacity_btuh",
                f"sensible load {sensible:,.0f} exceeds total load {total:,.0f}",
            )
        )
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
        issues.append(RequirementIssue("quantity", "quantity must be a positive integer"))

    def validate_optional_constraint(
        field_name: str, value: float | None, *, strictly_positive: bool = False,
    ) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            issues.append(RequirementIssue(field_name, f"{field_name} must be a finite number"))
            return None
        number = float(value)
        if not math.isfinite(number):
            issues.append(RequirementIssue(field_name, f"{field_name} must be finite"))
            return None
        if number < 0 or (strictly_positive and number <= 0):
            qualifier = "positive" if strictly_positive else "non-negative"
            issues.append(RequirementIssue(field_name, f"{field_name} must be {qualifier}"))
            return None
        return number

    required_esp_inwg = validate_optional_constraint(
        "required_esp_inwg", required_esp_inwg, strictly_positive=True,
    )
    max_sound_dba = validate_optional_constraint("max_sound_dba", max_sound_dba)
    voltage_v = validate_optional_constraint("voltage_v", voltage_v, strictly_positive=True)
    resolved_application = application or source.application or APPLICATION_DUCT_SPLIT
    if resolved_application not in policy.application_categories:
        issues.append(
            RequirementIssue(
                "application",
                f"application {resolved_application!r} has no eligible catalog category",
            )
        )

    if any(issue.severity is IssueSeverity.ERROR for issue in issues):
        status = RequirementStatus.INVALID
    elif any(issue.severity is IssueSeverity.WARNING for issue in issues):
        status = RequirementStatus.INCOMPLETE
    else:
        status = RequirementStatus.VALID

    requirement_provenance = dict(provenance or {})
    requirement_provenance["input_states"] = states
    requirement_provenance["input_raw_values"] = dict(source.value_raw or {})
    requirement_provenance["input_units"] = dict(source.value_units or {})
    if required_esp_source_reference is not None or required_esp_source_kind is not None:
        requirement_provenance["required_esp"] = {
            "status": (
                "SOURCE_RECORDED"
                if isinstance(required_esp_source_reference, str)
                and required_esp_source_reference.strip()
                and required_esp_source_kind in {"HAP_IMPORT", "USER_ENTERED"}
                else "SOURCE_NOT_CAPTURED"
            ),
            "value_inwg": required_esp_inwg,
            "source_reference": required_esp_source_reference,
            "source_kind": required_esp_source_kind,
        }

    return EquipmentRequirement(
        room_id=source.room_id,
        room_name=source.room_name,
        system_id=resolved_system,
        application=resolved_application,
        required_total_capacity_btuh=total,
        required_sensible_capacity_btuh=sensible if sensible > 0 else None,
        required_heating_capacity_btuh=heating if heating > 0 else None,
        required_airflow_cfm=airflow if airflow > 0 else None,
        design_indoor_db_c=source.design_indoor_db_c,
        design_indoor_wb_c=source.design_indoor_wb_c,
        design_outdoor_db_c=source.design_outdoor_db_c,
        required_esp_inwg=required_esp_inwg,
        max_sound_dba=max_sound_dba,
        phase=phase or "Any",
        voltage_v=voltage_v,
        equipment_type=equipment_type,
        quantity=quantity,
        source=source.source,
        status=status,
        issues=tuple(issues),
        policy_version=policy.version,
        provenance=requirement_provenance,
    )


def aggregate_system_requirement(
    requirements: list[EquipmentRequirement],
    *,
    system_id: str,
    policy: SelectionPolicy | None = None,
    room_registry=None,
    project_key: str | None = None,
) -> EquipmentRequirement:
    """Combine several rooms into one system requirement, without double-counting.

    Only call this when the rooms genuinely share one unit (a common system).
    Each room's load is added once; the result keeps the room ids in
    ``units["served_rooms"]`` so the individual requirements are not lost.
    """
    policy = policy or SelectionPolicy()
    if not requirements:
        raise ValueError("at least one room requirement is required")
    system_id = str(system_id or "").strip()
    if not system_id:
        raise ValueError("system_id is required for system aggregation")
    mismatched = [
        item.room_id for item in requirements
        if str(item.system_id or "").strip() != system_id
    ]
    if mismatched:
        raise ValueError(
            f"all requirements must belong to system {system_id!r}; "
            f"mismatched room(s): {', '.join(mismatched)}"
        )
    served = [item.room_id for item in requirements]
    if len(set(served)) != len(served):
        raise ValueError("duplicate room requirements would double-count the load")
    if room_registry is not None:
        if any(item.system_id != system_id for item in requirements):
            raise ValueError("room requirements must belong to the selected system")
        room_registry.require_rooms_ready_for_calculation(
            served, expected_system_id=system_id,
            expected_project_key=project_key)
    total = sum(item.required_total_capacity_btuh for item in requirements)
    sensible = sum(item.required_sensible_capacity_btuh or 0.0 for item in requirements)
    heating = sum(item.required_heating_capacity_btuh or 0.0 for item in requirements)
    airflow = sum(item.required_airflow_cfm or 0.0 for item in requirements)
    esp_values = [item.required_esp_inwg for item in requirements
                  if item.required_esp_inwg is not None]
    required_esp = max(esp_values) if esp_values else None
    limiting_esp_requirement = next(
        (
            item for item in requirements
            if item.required_esp_inwg == required_esp
        ),
        None,
    )
    required_esp_source = (
        dict(
            (limiting_esp_requirement.provenance.get("required_esp") or {})
        )
        if limiting_esp_requirement is not None
        else {}
    )
    sound_values = [item.max_sound_dba for item in requirements
                    if item.max_sound_dba is not None]
    names = ", ".join(item.room_name for item in requirements)
    return EquipmentRequirement(
        room_id=f"system:{system_id}",
        room_name=names,
        system_id=system_id,
        application=requirements[0].application,
        required_total_capacity_btuh=total,
        required_sensible_capacity_btuh=sensible or None,
        required_heating_capacity_btuh=heating or None,
        required_airflow_cfm=airflow or None,
        design_indoor_db_c=requirements[0].design_indoor_db_c,
        design_indoor_wb_c=requirements[0].design_indoor_wb_c,
        design_outdoor_db_c=requirements[0].design_outdoor_db_c,
        required_esp_inwg=required_esp,
        max_sound_dba=min(sound_values) if sound_values else None,
        phase=requirements[0].phase,
        voltage_v=requirements[0].voltage_v,
        equipment_type=requirements[0].equipment_type,
        quantity=1,
        units={
            "thermal_load": "Btu/hr",
            "airflow": "CFM",
            "static_pressure": "in.wg",
            "served_rooms": served,
            "aggregation": "sum_of_room_loads",
        },
        source=f"system_aggregation:{system_id}",
        provenance={
            "required_esp": required_esp_source,
            "required_esp_by_room": {
                item.room_id: dict(item.provenance.get("required_esp") or {})
                for item in requirements
            },
            "input_states": {
                field_name: (
                    "invalid" if any(item.provenance.get("input_states", {}).get(field_name) == "invalid" for item in requirements)
                    else "missing" if any(item.provenance.get("input_states", {}).get(field_name) == "missing" for item in requirements)
                    else "extracted"
                )
                for field_name in ("total", "sensible", "heating", "airflow")
            },
            "input_states_by_room": {
                item.room_id: dict(item.provenance.get("input_states") or {})
                for item in requirements
            },
            "input_units_by_room": {
                item.room_id: dict(item.provenance.get("input_units") or {})
                for item in requirements
            },
        },
        status=(
            RequirementStatus.INVALID
            if any(item.status is RequirementStatus.INVALID for item in requirements)
            else RequirementStatus.INCOMPLETE
            if any(item.status is RequirementStatus.INCOMPLETE for item in requirements)
            else RequirementStatus.VALID
        ),
        issues=tuple(issue for item in requirements for issue in item.issues),
        policy_version=policy.version,
    )
