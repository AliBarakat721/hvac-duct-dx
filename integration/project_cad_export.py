"""Immutable data models and read-only snapshot builder for Unified Project CAD Export.

This module provides pure-Python, Qt-independent, ezdxf-independent data
contracts and the P5.2-C snapshot builder.

Validation, readiness assessment, geometry generation, and DXF writing are
implemented in separate modules. Snapshots do not retain live mutable
application containers or P1-P4 registries.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from hashlib import sha256
import json
import math
from pathlib import Path
from types import MappingProxyType
from typing import Any, Protocol, TypeAlias, runtime_checkable

from equipment_selection.persistence import available_esp_evidence_is_valid

ScalarValue: TypeAlias = str | int | float | bool | None
FrozenValue: TypeAlias = (
    ScalarValue | tuple["FrozenValue", ...] | Mapping[str, "FrozenValue"]
)
Point2D: TypeAlias = tuple[float, float]
PointND: TypeAlias = tuple[float, ...]


_FORBIDDEN_LIVE_ATTRS = frozenset({
    "create_snapshot",
    "restore_snapshot",
    "project_room_service",
    "project_relationships",
    "unified_dependencies",
    "confirmed_selections",
})


class DataAvailability(StrEnum):
    """Explicit state when project geometry, identity, or metadata is absent."""

    AVAILABLE = "available"
    COORDINATE_UNAVAILABLE = "coordinate_unavailable"
    IDENTITY_UNAVAILABLE = "persistent_identity_unavailable"
    CAD_GEOMETRY_UNAVAILABLE = "cad_geometry_unavailable"
    PLACEMENT_NOT_CONFIRMED = "placement_not_confirmed"
    METADATA_UNSUPPORTED = "metadata_unsupported"
    UNSUPPORTED_GEOMETRY = "unsupported_geometry"
    UNIT_CONVERSION_UNVERIFIED = "unit_conversion_unverified"


class ExportValidationCode(StrEnum):
    """Canonical validation finding codes established for P5 project CAD export."""

    MISSING_ROOM_GEOMETRY = "MISSING_ROOM_GEOMETRY"
    INVALID_ROOM_GEOMETRY = "INVALID_ROOM_GEOMETRY"
    MISSING_PERSISTENT_IDENTITY = "MISSING_PERSISTENT_IDENTITY"
    INVALID_RELATIONSHIP_REFERENCE = "INVALID_RELATIONSHIP_REFERENCE"
    STALE_DEPENDENCY = "STALE_DEPENDENCY"
    UNCONFIRMED_EQUIPMENT_SELECTION = "UNCONFIRMED_EQUIPMENT_SELECTION"
    MISSING_SPATIAL_NETWORK_GEOMETRY = "MISSING_SPATIAL_NETWORK_GEOMETRY"
    UNSUPPORTED_EXPORT_METADATA = "UNSUPPORTED_EXPORT_METADATA"
    DUPLICATE_IDENTITY = "DUPLICATE_IDENTITY"
    INVALID_UNITS = "INVALID_UNITS"
    INVALID_PLACEMENT = "INVALID_PLACEMENT"
    INVALID_COORDINATES = "INVALID_COORDINATES"
    INVALID_NETWORK_TOPOLOGY = "INVALID_NETWORK_TOPOLOGY"
    INVALID_RELATIONSHIP_STATUS = "INVALID_RELATIONSHIP_STATUS"
    MISSING_CAD_CONTEXT = "MISSING_CAD_CONTEXT"
    INVALID_CAD_CONVERSION = "INVALID_CAD_CONVERSION"
    UNSUPPORTED_GEOMETRY = "UNSUPPORTED_GEOMETRY"
    MISSING_EXPORT_GEOMETRY = "MISSING_EXPORT_GEOMETRY"
    PROJECT_IDENTITY_CONFLICT = "PROJECT_IDENTITY_CONFLICT"


class ExportValidationSeverity(StrEnum):
    """Diagnostic severity for P5 export readiness findings."""

    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"


class ExportReadiness(StrEnum):
    """Validation readiness only; never implies DXF output or engineering approval."""

    READY = "ready"
    READY_WITH_WARNINGS = "ready_with_warnings"
    NOT_READY = "not_ready"


class NetworkSpatialAvailability(StrEnum):
    """Aggregate spatial coverage of a duct network, derived from its segments.

    This is the only authority for ``DuctNetworkExportSnapshot.spatial_availability``.
    It describes CAD segment geometry already stored on the snapshot. It does not
    describe node placements and it does not convert coordinates.
    """

    UNAVAILABLE = "unavailable"
    PARTIAL = "partial"
    AVAILABLE = "available"


# Drawing-unit names recognized as already-metre or as a known linear unit.
# Classification does not convert coordinates. Unknown and unitless names are
# unresolved: available metre geometry cannot be claimed for them.
_METRE_SOURCE_UNITS = frozenset({"m", "meter", "meters", "metre", "metres"})
_KNOWN_NON_METRE_SOURCE_UNITS = frozenset({
    "in",
    "inch",
    "inches",
    "ft",
    "foot",
    "feet",
    "mm",
    "millimeter",
    "millimeters",
    "millimetre",
    "millimetres",
    "cm",
    "centimeter",
    "centimeters",
    "centimetre",
    "centimetres",
})


def _reject_live_container(value: object, label: str) -> None:
    if any(hasattr(value, attr) for attr in _FORBIDDEN_LIVE_ATTRS):
        raise TypeError(
            f"{label} must not retain a live application service, context, or registry."
        )


def _frozen_sort_key(value: FrozenValue) -> tuple[str, str]:
    if isinstance(value, Mapping):
        return ("mapping", repr(tuple(
            (key, _frozen_sort_key(item)) for key, item in sorted(value.items())
        )))
    if isinstance(value, tuple):
        return ("tuple", repr(tuple(_frozen_sort_key(item) for item in value)))
    return (type(value).__name__, repr(value))


def _freeze_value(value: object, label: str = "value") -> FrozenValue:
    """Recursively copy and freeze nested containers into read-only structures."""
    _reject_live_container(value, label)
    if value is None or isinstance(value, (bool, int, float, str)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"{label} contains non-finite float value.")
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, StrEnum):
        return str(value.value)
    if isinstance(value, Mapping):
        frozen_dict: dict[str, FrozenValue] = {}
        for k, v in value.items():
            if not isinstance(k, str):
                raise TypeError(f"{label} mapping keys must be strings.")
            if not k.strip():
                raise ValueError(f"{label} mapping keys must be non-empty strings.")
            frozen_dict[k] = _freeze_value(v, f"{label}.{k}")
        return MappingProxyType(frozen_dict)
    if isinstance(value, (set, frozenset)):
        frozen_items = tuple(_freeze_value(item, f"{label}[]") for item in value)
        return tuple(sorted(frozen_items, key=_frozen_sort_key))
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_value(item, f"{label}[]") for item in value)
    raise TypeError(
        f"{label} contains unsupported mutable/live object of type {type(value).__name__}."
    )


def _freeze_mapping(
    mapping: Mapping[str, object] | None,
    label: str = "metadata",
) -> Mapping[str, FrozenValue]:
    if mapping is None:
        return MappingProxyType({})
    _reject_live_container(mapping, label)
    if not isinstance(mapping, Mapping):
        raise TypeError(f"{label} must be a mapping.")
    frozen: dict[str, FrozenValue] = {}
    for k, v in mapping.items():
        if not isinstance(k, str):
            raise TypeError(f"{label} keys must be strings.")
        if not k.strip():
            raise ValueError(f"{label} keys must be non-empty strings.")
        frozen[k] = _freeze_value(v, f"{label}.{k}")
    return MappingProxyType(frozen)


def _freeze_str_mapping(
    mapping: Mapping[str, str] | None,
    label: str = "source_identifiers",
) -> Mapping[str, str]:
    if mapping is None:
        return MappingProxyType({})
    if not isinstance(mapping, Mapping):
        raise TypeError(f"{label} must be a mapping.")
    frozen: dict[str, str] = {}
    for key, item in mapping.items():
        if not isinstance(key, str):
            raise TypeError(f"{label} keys must be strings.")
        if not isinstance(item, str):
            raise TypeError(f"{label} values must be strings.")
        if not key.strip():
            raise ValueError(f"{label} keys must be non-empty strings.")
        if not item.strip():
            raise ValueError(f"{label} values must be non-empty strings.")
        frozen[key] = item
    return MappingProxyType(frozen)


def _freeze_str_tuple(values: Iterable[str] | None, label: str) -> tuple[str, ...]:
    if values is None:
        return ()
    if isinstance(values, (str, bytes)):
        raise TypeError(f"{label} must be an iterable of strings, not a single string.")
    frozen: list[str] = []
    for item in values:
        if not isinstance(item, str):
            raise TypeError(f"{label} must contain strings.")
        if not item.strip():
            raise ValueError(f"{label} must not contain blank strings.")
        frozen.append(item)
    return tuple(frozen)


def _coerce_enum(value: object, enum_cls: type, label: str):
    """Accept an enum member or its exact string value. Do not stringify objects."""
    if isinstance(value, enum_cls):
        return value
    if isinstance(value, str):
        try:
            return enum_cls(value)
        except ValueError as exc:
            raise ValueError(f"{label} has unsupported value {value!r}.") from exc
    raise TypeError(f"{label} must be a {enum_cls.__name__} or its string value.")


def _require_text(value: object, label: str) -> str:
    """Require a real string and preserve it exactly, including surrounding spaces."""
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string.")
    if not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value


def _optional_text(value: object, label: str) -> str | None:
    """Accept None or an exact non-blank string. Reject every other object."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string or None.")
    if not value.strip():
        raise ValueError(f"{label} must be a non-empty string when provided.")
    return value


def _source_unit_kind(source_units: str) -> str:
    """Classify a drawing-unit label. This does not produce a scale factor."""
    key = source_units.casefold().strip()
    if key in _METRE_SOURCE_UNITS:
        return "metre"
    if key in _KNOWN_NON_METRE_SOURCE_UNITS:
        return "linear"
    return "unresolved"


def _positive_scale(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} must be a positive number.")
    numeric = float(value)
    if not math.isfinite(numeric) or numeric <= 0.0:
        raise ValueError(f"{label} must be finite and strictly positive.")
    return numeric


def _finite_float(value: float | int, label: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{label} must be numeric, not bool.")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{label} must be finite.")
    return numeric


def _optional_finite_float(value: float | int | None, label: str) -> float | None:
    if value is None:
        return None
    return _finite_float(value, label)


def _freeze_point2d_ring(
    points: Sequence[Sequence[float]] | None,
    label: str,
) -> tuple[Point2D, ...]:
    if points is None:
        return ()
    frozen: list[Point2D] = []
    for index, pt in enumerate(points):
        if isinstance(pt, (str, bytes)) or len(pt) != 2:
            raise ValueError(f"{label}[{index}] must contain exactly two coordinates (x, y).")
        frozen.append((
            _finite_float(pt[0], f"{label}[{index}][0]"),
            _finite_float(pt[1], f"{label}[{index}][1]"),
        ))
    return tuple(frozen)


def _freeze_holes_m(
    holes: Sequence[Sequence[Sequence[float]]] | None,
    label: str,
) -> tuple[tuple[Point2D, ...], ...]:
    if holes is None:
        return ()
    return tuple(
        _freeze_point2d_ring(ring, f"{label}[{idx}]")
        for idx, ring in enumerate(holes)
    )


def _freeze_point_nd_seq(
    points: Sequence[Sequence[float]] | None,
    label: str,
) -> tuple[PointND, ...]:
    if points is None:
        return ()
    frozen: list[PointND] = []
    for index, pt in enumerate(points):
        if isinstance(pt, (str, bytes)) or len(pt) < 2:
            raise ValueError(f"{label}[{index}] must contain at least 2 numeric coordinates.")
        frozen.append(
            tuple(_finite_float(coord, f"{label}[{index}][{ci}]") for ci, coord in enumerate(pt))
        )
    return tuple(frozen)


@dataclass(frozen=True)
class ProjectCadExportRequest:
    """Explicit request parameters for Unified Project CAD Export."""

    destination_path: Path
    project_key: str | None = None
    overwrite: bool = False

    def __post_init__(self) -> None:
        _reject_live_container(self.destination_path, "destination_path")
        if isinstance(self.destination_path, str):
            if not self.destination_path.strip():
                raise ValueError("destination_path must be non-empty.")
            object.__setattr__(self, "destination_path", Path(self.destination_path))
        elif isinstance(self.destination_path, Path):
            if not str(self.destination_path).strip():
                raise ValueError("destination_path must be non-empty.")
        else:
            raise TypeError("destination_path must be a str or pathlib.Path.")
        object.__setattr__(self, "project_key", _optional_text(self.project_key, "project_key"))
        if not isinstance(self.overwrite, bool):
            raise TypeError("overwrite must be a bool.")


@dataclass(frozen=True)
class SpatialPlacement:
    """Explicit 2D coordinate/rotation placement preserving availability vs valid zero."""

    availability: DataAvailability
    x_m: float | None = None
    y_m: float | None = None
    rotation_deg: float | None = None
    anchor: str | None = None
    source: str | None = None
    detail: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "availability",
            _coerce_enum(self.availability, DataAvailability, "availability"),
        )
        x = _optional_finite_float(self.x_m, "x_m")
        y = _optional_finite_float(self.y_m, "y_m")
        rot = _optional_finite_float(self.rotation_deg, "rotation_deg")
        object.__setattr__(self, "x_m", x)
        object.__setattr__(self, "y_m", y)
        object.__setattr__(self, "rotation_deg", rot % 360.0 if rot is not None else None)
        object.__setattr__(self, "anchor", _optional_text(self.anchor, "anchor"))
        object.__setattr__(self, "source", _optional_text(self.source, "source"))
        object.__setattr__(self, "detail", _optional_text(self.detail, "detail"))

        if self.availability is DataAvailability.AVAILABLE:
            if x is None or y is None:
                raise ValueError(
                    "SpatialPlacement with AVAILABLE status must provide explicit x_m and y_m."
                )
        elif x is not None or y is not None:
            raise ValueError(
                f"SpatialPlacement with {self.availability.value!r} status must leave "
                "x_m and y_m as None rather than guessing coordinates."
            )

    @property
    def has_coordinates(self) -> bool:
        return (
            self.availability is DataAvailability.AVAILABLE
            and self.x_m is not None
            and self.y_m is not None
        )

    @classmethod
    def unavailable(
        cls,
        availability: DataAvailability = DataAvailability.COORDINATE_UNAVAILABLE,
        *,
        source: str | None = None,
        detail: str | None = None,
    ) -> "SpatialPlacement":
        if availability is DataAvailability.AVAILABLE:
            raise ValueError("unavailable() cannot be called with DataAvailability.AVAILABLE.")
        return cls(availability=availability, source=source, detail=detail)


@dataclass(frozen=True)
class EquipmentDimensions:
    """Physical equipment envelope in metres when known from catalog/components."""

    availability: DataAvailability = DataAvailability.METADATA_UNSUPPORTED
    width_m: float | None = None
    depth_m: float | None = None
    height_m: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "availability",
            _coerce_enum(self.availability, DataAvailability, "availability"),
        )
        for field_name in ("width_m", "depth_m", "height_m"):
            val = _optional_finite_float(getattr(self, field_name), field_name)
            if val is not None and val <= 0:
                raise ValueError(f"{field_name} must be positive when supplied.")
            object.__setattr__(self, field_name, val)
        if self.availability is DataAvailability.AVAILABLE and (
            self.width_m is None or self.depth_m is None
        ):
            raise ValueError(
                "EquipmentDimensions marked AVAILABLE must specify at least width_m and depth_m."
            )


@dataclass(frozen=True)
class CadSpatialGeometryRef:
    """Caller-converted CAD geometry. This model does not convert coordinates.

    ``points_m`` stores coordinates that the caller has already expressed in
    metres. ``source_units`` is the original drawing-unit label, not the unit
    of ``points_m``. ``source_to_m_scale`` is the positive factor the caller
    used to produce those metre coordinates (source unit times scale equals
    metres). A known metre drawing uses scale ``1.0``. A known non-metre
    drawing must supply the factor that was already applied. Unknown or
    unitless drawings cannot carry available geometry, and this model will
    not invent a scale for them. The stored ``points_m`` sequence is never
    multiplied by the scale.
    """

    cad_handle: str
    entity_kind: str
    layer: str
    availability: DataAvailability = DataAvailability.AVAILABLE
    points_m: tuple[PointND, ...] = ()
    bulges: tuple[float, ...] = ()
    closed: bool = False
    source_units: str = "unitless"
    source_to_m_scale: float | None = None
    drawing_id: str | None = None
    drawing_session_id: str | None = None
    drawing_revision: str | None = None
    import_fingerprint: str | None = None
    geometry_signature: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "cad_handle", _require_text(self.cad_handle, "cad_handle"))
        object.__setattr__(self, "entity_kind", _require_text(self.entity_kind, "entity_kind"))
        object.__setattr__(self, "layer", _require_text(self.layer, "layer"))
        availability = _coerce_enum(self.availability, DataAvailability, "availability")
        object.__setattr__(self, "availability", availability)
        points_m = _freeze_point_nd_seq(self.points_m, "points_m")
        object.__setattr__(self, "points_m", points_m)
        object.__setattr__(
            self,
            "bulges",
            tuple(_finite_float(b, f"bulges[{i}]") for i, b in enumerate(self.bulges or ())),
        )
        if not isinstance(self.closed, bool):
            raise TypeError("closed must be a bool.")
        source_units = _require_text(self.source_units, "source_units")
        object.__setattr__(self, "source_units", source_units)
        unit_kind = _source_unit_kind(source_units)
        raw_scale = self.source_to_m_scale
        validated_scale = (
            _positive_scale(raw_scale, "source_to_m_scale")
            if raw_scale is not None
            else None
        )
        if unit_kind == "metre":
            if validated_scale is None:
                validated_scale = 1.0
            elif not math.isclose(validated_scale, 1.0, rel_tol=0.0, abs_tol=1e-12):
                raise ValueError(
                    "CadSpatialGeometryRef with metre source_units must use source_to_m_scale=1.0."
                )
        elif unit_kind == "linear" and validated_scale is not None:
            if math.isclose(validated_scale, 1.0, rel_tol=0.0, abs_tol=1e-12):
                raise ValueError(
                    "CadSpatialGeometryRef with non-metre source_units cannot use identity "
                    "source_to_m_scale=1.0; provide the actual metre conversion factor."
                )

        object.__setattr__(self, "source_to_m_scale", validated_scale)
        object.__setattr__(self, "drawing_id", _optional_text(self.drawing_id, "drawing_id"))
        object.__setattr__(
            self,
            "drawing_session_id",
            _optional_text(self.drawing_session_id, "drawing_session_id"),
        )
        object.__setattr__(
            self,
            "drawing_revision",
            _optional_text(self.drawing_revision, "drawing_revision"),
        )
        object.__setattr__(
            self,
            "import_fingerprint",
            _optional_text(self.import_fingerprint, "import_fingerprint"),
        )
        object.__setattr__(
            self,
            "geometry_signature",
            _optional_text(self.geometry_signature, "geometry_signature"),
        )
        if availability is DataAvailability.AVAILABLE:
            if not points_m:
                raise ValueError(
                    "CadSpatialGeometryRef with AVAILABLE status must contain non-empty points_m."
                )
            if unit_kind == "linear" and validated_scale is None:
                raise ValueError(
                    "CadSpatialGeometryRef with non-metre source_units requires an explicit "
                    "source_to_m_scale."
                )
            if unit_kind == "unresolved" and validated_scale is None:
                raise ValueError(
                    "CadSpatialGeometryRef with unknown or unitless source_units cannot mark "
                    "geometry AVAILABLE without an explicit verified source_to_m_scale."
                )
        elif points_m:
            raise ValueError(
                f"CadSpatialGeometryRef with {availability.value!r} status must not carry points_m."
            )


@dataclass(frozen=True)
class RoomExportSnapshot:
    """Immutable snapshot of one canonical P3 ProjectRoom (geometry in metres)."""

    project_room_id: str
    system_id: str
    name: str
    exterior_polygon_m: tuple[Point2D, ...] = ()
    interior_holes_m: tuple[tuple[Point2D, ...], ...] = ()
    area_m2: float | None = None
    perimeter_m: float | None = None
    ceiling_height_m: float | None = None
    geometry_revision: int = 0
    validation_status: str = "valid"
    downstream_placement_supported: bool = True
    geometry_availability: DataAvailability = DataAvailability.AVAILABLE
    dependency_status: str = "NOT_CHECKED"
    source: str | None = None
    source_drawing: str | None = None
    source_identifiers: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    source_layers: tuple[str, ...] = ()
    metadata: Mapping[str, FrozenValue] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "project_room_id",
            _require_text(self.project_room_id, "project_room_id"),
        )
        object.__setattr__(self, "system_id", _require_text(self.system_id, "system_id"))
        object.__setattr__(self, "name", _require_text(self.name, "name"))
        geometry_availability = _coerce_enum(
            self.geometry_availability, DataAvailability, "geometry_availability"
        )
        object.__setattr__(self, "geometry_availability", geometry_availability)
        exterior = _freeze_point2d_ring(self.exterior_polygon_m, "exterior_polygon_m")
        holes = _freeze_holes_m(self.interior_holes_m, "interior_holes_m")
        object.__setattr__(self, "exterior_polygon_m", exterior)
        object.__setattr__(self, "interior_holes_m", holes)
        if geometry_availability is DataAvailability.AVAILABLE:
            if len(exterior) < 3:
                raise ValueError(
                    "RoomExportSnapshot with AVAILABLE geometry must have at least 3 valid vertices."
                )
        elif exterior or holes:
            raise ValueError(
                f"RoomExportSnapshot with {geometry_availability.value!r} must not carry "
                "available boundary or hole polygons."
            )
        object.__setattr__(self, "area_m2", _optional_finite_float(self.area_m2, "area_m2"))
        object.__setattr__(self, "perimeter_m", _optional_finite_float(self.perimeter_m, "perimeter_m"))
        object.__setattr__(
            self,
            "ceiling_height_m",
            _optional_finite_float(self.ceiling_height_m, "ceiling_height_m"),
        )
        if isinstance(self.geometry_revision, bool) or not isinstance(self.geometry_revision, int):
            raise TypeError("geometry_revision must be an int.")
        if self.geometry_revision < 0:
            raise ValueError("geometry_revision must be non-negative.")
        object.__setattr__(
            self,
            "validation_status",
            _require_text(self.validation_status, "validation_status"),
        )
        if not isinstance(self.downstream_placement_supported, bool):
            raise TypeError("downstream_placement_supported must be a bool.")
        object.__setattr__(
            self,
            "dependency_status",
            _require_text(self.dependency_status, "dependency_status"),
        )
        object.__setattr__(self, "source", _optional_text(self.source, "source"))
        object.__setattr__(self, "source_drawing", _optional_text(self.source_drawing, "source_drawing"))
        object.__setattr__(
            self,
            "source_identifiers",
            _freeze_str_mapping(self.source_identifiers, "source_identifiers"),
        )
        object.__setattr__(self, "source_layers", _freeze_str_tuple(self.source_layers, "source_layers"))
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata, "room.metadata"))


@dataclass(frozen=True)
class ConfirmedSelectionSummary:
    """Detached engineering/catalog confirmation summary separate from spatial placement."""

    selection_id: str | None
    equipment_id: str | None
    system_id: str
    room_id: str | None
    catalog_id: str | None = None
    catalog_version: str | None = None
    catalog_sha256: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    category: str | None = None
    quantity: int = 1
    catalog_airflow_cfm: float | None = None
    selected_operating_airflow_cfm: float | None = None
    available_esp_inwg: float | None = None
    available_esp_provenance: Mapping[str, Any] = field(default_factory=dict)
    catalog_max_esp_inwg: float | None = None
    required_esp_inwg: float | None = None
    required_esp_provenance: Mapping[str, Any] = field(default_factory=dict)
    airflow_unit: str = "CFM"
    selection_confirmed: bool = False
    confirmation_status: str = "unconfirmed"
    dependency_status: str = "NOT_CHECKED"
    input_fingerprint: str | None = None
    result_fingerprint: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "selection_id", _optional_text(self.selection_id, "selection_id"))
        object.__setattr__(self, "equipment_id", _optional_text(self.equipment_id, "equipment_id"))
        object.__setattr__(self, "system_id", _require_text(self.system_id, "system_id"))
        object.__setattr__(self, "room_id", _optional_text(self.room_id, "room_id"))
        for name in (
            "catalog_id",
            "catalog_version",
            "catalog_sha256",
            "manufacturer",
            "model",
            "category",
            "input_fingerprint",
            "result_fingerprint",
        ):
            object.__setattr__(self, name, _optional_text(getattr(self, name), name))
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, int) or self.quantity < 1:
            raise ValueError("quantity must be an integer >= 1.")
        object.__setattr__(
            self,
            "catalog_airflow_cfm",
            _optional_finite_float(self.catalog_airflow_cfm, "catalog_airflow_cfm"),
        )
        object.__setattr__(
            self,
            "selected_operating_airflow_cfm",
            _optional_finite_float(
                self.selected_operating_airflow_cfm, "selected_operating_airflow_cfm"
            ),
        )
        object.__setattr__(
            self,
            "available_esp_inwg",
            _optional_finite_float(self.available_esp_inwg, "available_esp_inwg"),
        )
        object.__setattr__(
            self,
            "available_esp_provenance",
            _freeze_mapping(
                self.available_esp_provenance,
                "selection.available_esp_provenance",
            ),
        )
        for field_name in ("catalog_max_esp_inwg", "required_esp_inwg"):
            object.__setattr__(
                self,
                field_name,
                _optional_finite_float(getattr(self, field_name), field_name),
            )
        object.__setattr__(
            self,
            "required_esp_provenance",
            _freeze_mapping(
                self.required_esp_provenance,
                "selection.required_esp_provenance",
            ),
        )
        object.__setattr__(self, "airflow_unit", _require_text(self.airflow_unit, "airflow_unit"))
        if not isinstance(self.selection_confirmed, bool):
            raise TypeError("selection_confirmed must be a bool.")
        object.__setattr__(
            self,
            "confirmation_status",
            _require_text(self.confirmation_status, "confirmation_status"),
        )
        object.__setattr__(
            self,
            "dependency_status",
            _require_text(self.dependency_status, "dependency_status"),
        )


@dataclass(frozen=True)
class EquipmentPlacementSnapshot:
    """Immutable snapshot combining persistent equipment identity, selection, and placement."""

    equipment_role: str  # e.g. "indoor_unit" or "outdoor_unit"
    persistent_id: str | None
    identity_availability: DataAvailability
    system_id: str | None = None
    room_id: str | None = None
    served_room_ids: tuple[str, ...] = ()
    connected_indoor_unit_ids: tuple[str, ...] = ()
    placement: SpatialPlacement = field(
        default_factory=lambda: SpatialPlacement.unavailable()
    )
    dimensions: EquipmentDimensions = field(default_factory=EquipmentDimensions)
    confirmed_selection: ConfirmedSelectionSummary | None = None
    cad_ref: CadSpatialGeometryRef | None = None
    metadata: Mapping[str, FrozenValue] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "equipment_role",
            _require_text(self.equipment_role, "equipment_role"),
        )
        object.__setattr__(
            self,
            "identity_availability",
            _coerce_enum(self.identity_availability, DataAvailability, "identity_availability"),
        )
        pid = _optional_text(self.persistent_id, "persistent_id")
        object.__setattr__(self, "persistent_id", pid)
        if self.identity_availability is DataAvailability.AVAILABLE and pid is None:
            raise ValueError(
                "EquipmentPlacementSnapshot with AVAILABLE identity must specify persistent_id."
            )
        if self.identity_availability is DataAvailability.IDENTITY_UNAVAILABLE and pid is not None:
            raise ValueError(
                "EquipmentPlacementSnapshot marked IDENTITY_UNAVAILABLE must leave persistent_id=None."
            )
        object.__setattr__(self, "system_id", _optional_text(self.system_id, "system_id"))
        object.__setattr__(self, "room_id", _optional_text(self.room_id, "room_id"))
        object.__setattr__(
            self,
            "served_room_ids",
            _freeze_str_tuple(self.served_room_ids, "served_room_ids"),
        )
        object.__setattr__(
            self,
            "connected_indoor_unit_ids",
            _freeze_str_tuple(self.connected_indoor_unit_ids, "connected_indoor_unit_ids"),
        )
        if not isinstance(self.placement, SpatialPlacement):
            raise TypeError("placement must be a SpatialPlacement.")
        if not isinstance(self.dimensions, EquipmentDimensions):
            raise TypeError("dimensions must be an EquipmentDimensions.")
        if self.confirmed_selection is not None and not isinstance(
            self.confirmed_selection, ConfirmedSelectionSummary
        ):
            raise TypeError("confirmed_selection must be a ConfirmedSelectionSummary or None.")
        if self.cad_ref is not None and not isinstance(self.cad_ref, CadSpatialGeometryRef):
            raise TypeError("cad_ref must be a CadSpatialGeometryRef or None.")
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata, "equipment.metadata"))


@dataclass(frozen=True)
class TerminalPlacementSnapshot:
    """Immutable snapshot of a supply diffuser or independent return terminal placement."""

    air_terminal_id: str | None
    identity_availability: DataAvailability
    air_terminal_kind: str  # "diffuser" | "return_grille"
    project_room_id: str
    system_id: str
    terminal_id: str | None = None
    network_id: str | None = None
    node_id: str | None = None
    equipment_id: str | None = None
    indoor_unit_id: str | None = None
    tag: str | None = None
    airflow_cfm: float | None = None
    airflow_unit: str = "CFM"
    face_half_extent_m: float | None = None
    size_in: float | None = None
    pattern: str | None = None
    blank_side_deg: float | None = None
    placement: SpatialPlacement = field(
        default_factory=lambda: SpatialPlacement.unavailable()
    )
    cad_ref: CadSpatialGeometryRef | None = None
    dependency_status: str = "NOT_CHECKED"
    input_fingerprint: str | None = None
    result_fingerprint: str | None = None
    metadata: Mapping[str, FrozenValue] = field(default_factory=lambda: MappingProxyType({}))
    pressure_loss_inwg: float | None = None
    pressure_loss_provenance: Mapping[str, FrozenValue] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "identity_availability",
            _coerce_enum(self.identity_availability, DataAvailability, "identity_availability"),
        )
        aid = _optional_text(self.air_terminal_id, "air_terminal_id")
        object.__setattr__(self, "air_terminal_id", aid)
        if self.identity_availability is DataAvailability.AVAILABLE and aid is None:
            raise ValueError(
                "TerminalPlacementSnapshot with AVAILABLE identity must specify air_terminal_id."
            )
        if self.identity_availability is DataAvailability.IDENTITY_UNAVAILABLE and aid is not None:
            raise ValueError(
                "TerminalPlacementSnapshot marked IDENTITY_UNAVAILABLE must leave air_terminal_id=None."
            )
        object.__setattr__(
            self,
            "air_terminal_kind",
            _require_text(self.air_terminal_kind, "air_terminal_kind"),
        )
        object.__setattr__(
            self,
            "project_room_id",
            _require_text(self.project_room_id, "project_room_id"),
        )
        object.__setattr__(self, "system_id", _require_text(self.system_id, "system_id"))
        for opt_name in (
            "terminal_id",
            "network_id",
            "node_id",
            "equipment_id",
            "indoor_unit_id",
            "tag",
            "pattern",
            "input_fingerprint",
            "result_fingerprint",
        ):
            object.__setattr__(self, opt_name, _optional_text(getattr(self, opt_name), opt_name))
        object.__setattr__(self, "airflow_cfm", _optional_finite_float(self.airflow_cfm, "airflow_cfm"))
        object.__setattr__(self, "airflow_unit", _require_text(self.airflow_unit, "airflow_unit"))
        object.__setattr__(
            self,
            "face_half_extent_m",
            _optional_finite_float(self.face_half_extent_m, "face_half_extent_m"),
        )
        object.__setattr__(self, "size_in", _optional_finite_float(self.size_in, "size_in"))
        object.__setattr__(
            self,
            "blank_side_deg",
            _optional_finite_float(self.blank_side_deg, "blank_side_deg"),
        )
        if not isinstance(self.placement, SpatialPlacement):
            raise TypeError("placement must be a SpatialPlacement.")
        if self.cad_ref is not None and not isinstance(self.cad_ref, CadSpatialGeometryRef):
            raise TypeError("cad_ref must be a CadSpatialGeometryRef or None.")
        object.__setattr__(
            self,
            "dependency_status",
            _require_text(self.dependency_status, "dependency_status"),
        )
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata, "terminal.metadata"))
        pressure_loss = _optional_finite_float(self.pressure_loss_inwg, "pressure_loss_inwg")
        if pressure_loss is not None and pressure_loss < 0:
            raise ValueError("pressure_loss_inwg must be non-negative.")
        object.__setattr__(self, "pressure_loss_inwg", pressure_loss)
        object.__setattr__(
            self, "pressure_loss_provenance",
            _freeze_mapping(self.pressure_loss_provenance, "terminal.pressure_loss_provenance"),
        )


@dataclass(frozen=True)
class RelationshipExportSnapshot:
    """Immutable snapshot of one P2 ProjectRelationship record."""

    relationship_id: str
    relationship_type: str
    status: str
    source: str
    room_id: str | None = None
    indoor_unit_id: str | None = None
    component_id: str | None = None
    cad_handle: str | None = None
    imported_room_id: str | None = None
    source_system_id: str | None = None
    system_id: str | None = None
    network_id: str | None = None
    terminal_id: str | None = None
    air_terminal_id: str | None = None
    air_terminal_kind: str | None = None
    node_id: str | None = None
    segment_ids: tuple[str, ...] = ()
    geometry_signature: str | None = None
    room_geometry_revision: int | None = None
    mapping_revision: int | None = None
    import_fingerprint: str | None = None
    stale_reasons: tuple[str, ...] = ()
    metadata: Mapping[str, FrozenValue] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        for req_name in ("relationship_id", "relationship_type", "status", "source"):
            raw = getattr(self, req_name)
            val = str(raw.value) if isinstance(raw, StrEnum) else raw
            object.__setattr__(
                self,
                req_name,
                _require_text(val, req_name),
            )
        for opt_name in (
            "room_id",
            "indoor_unit_id",
            "component_id",
            "cad_handle",
            "imported_room_id",
            "source_system_id",
            "system_id",
            "network_id",
            "terminal_id",
            "air_terminal_id",
            "air_terminal_kind",
            "node_id",
            "geometry_signature",
            "import_fingerprint",
        ):
            raw = getattr(self, opt_name)
            val = str(raw.value) if isinstance(raw, StrEnum) else raw
            object.__setattr__(self, opt_name, _optional_text(val, opt_name))
        for int_name in ("room_geometry_revision", "mapping_revision"):
            val = getattr(self, int_name)
            if val is not None:
                if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                    raise ValueError(f"{int_name} must be a non-negative integer or None.")
        object.__setattr__(self, "segment_ids", _freeze_str_tuple(self.segment_ids, "segment_ids"))
        object.__setattr__(self, "stale_reasons", _freeze_str_tuple(self.stale_reasons, "stale_reasons"))
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata, "relationship.metadata"))


@dataclass(frozen=True)
class DuctNodeSnapshot:
    """Immutable snapshot of a DuctNode with optional explicit spatial placement."""

    node_id: str
    node_type: str
    name: str | None = None
    placement: SpatialPlacement = field(
        default_factory=lambda: SpatialPlacement.unavailable()
    )
    cad_ref: CadSpatialGeometryRef | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "node_id", _require_text(self.node_id, "node_id"))
        raw_nt = self.node_type.value if isinstance(self.node_type, StrEnum) else self.node_type
        object.__setattr__(
            self,
            "node_type",
            _require_text(raw_nt, "node_type"),
        )
        object.__setattr__(self, "name", _optional_text(self.name, "name"))
        if not isinstance(self.placement, SpatialPlacement):
            raise TypeError("placement must be a SpatialPlacement.")
        if self.cad_ref is not None and not isinstance(self.cad_ref, CadSpatialGeometryRef):
            raise TypeError("cad_ref must be a CadSpatialGeometryRef or None.")


@dataclass(frozen=True)
class DuctSegmentSnapshot:
    """Immutable snapshot of a DuctNetworkSegment and optional CAD spatial geometry."""

    segment_id: str
    start_node_id: str
    end_node_id: str
    length_ft: float
    airflow_cfm: float | None = None
    width_in: float | None = None
    height_in: float | None = None
    fitting_k: float = 0.0
    cad_ref: CadSpatialGeometryRef | None = None
    geometry_availability: DataAvailability = DataAvailability.CAD_GEOMETRY_UNAVAILABLE
    duct_shape: str = "RECTANGULAR"
    diameter_in: float | None = None

    def __post_init__(self) -> None:
        for req_name in ("segment_id", "start_node_id", "end_node_id"):
            object.__setattr__(self, req_name, _require_text(getattr(self, req_name), req_name))
        object.__setattr__(self, "length_ft", _finite_float(self.length_ft, "length_ft"))
        object.__setattr__(self, "airflow_cfm", _optional_finite_float(self.airflow_cfm, "airflow_cfm"))
        object.__setattr__(self, "width_in", _optional_finite_float(self.width_in, "width_in"))
        object.__setattr__(self, "height_in", _optional_finite_float(self.height_in, "height_in"))
        object.__setattr__(self, "fitting_k", _finite_float(self.fitting_k, "fitting_k"))
        shape = _require_text(self.duct_shape, "duct_shape").upper()
        if shape not in {"RECTANGULAR", "ROUND"}:
            raise ValueError("duct_shape must be RECTANGULAR or ROUND.")
        object.__setattr__(self, "duct_shape", shape)
        object.__setattr__(self, "diameter_in", _optional_finite_float(self.diameter_in, "diameter_in"))
        if shape == "ROUND":
            if self.width_in is not None or self.height_in is not None:
                raise ValueError("ROUND duct snapshots cannot define rectangular width/height.")
            if self.diameter_in is not None and self.diameter_in <= 0:
                raise ValueError("Round duct diameter must be positive.")
        elif self.diameter_in is not None:
            raise ValueError("RECTANGULAR duct snapshots cannot define a round diameter.")
        geometry_availability = _coerce_enum(
            self.geometry_availability, DataAvailability, "geometry_availability"
        )
        object.__setattr__(self, "geometry_availability", geometry_availability)
        if self.cad_ref is not None and not isinstance(self.cad_ref, CadSpatialGeometryRef):
            raise TypeError("cad_ref must be a CadSpatialGeometryRef or None.")
        if geometry_availability is DataAvailability.AVAILABLE:
            if (
                self.cad_ref is None
                or self.cad_ref.availability is not DataAvailability.AVAILABLE
                or len(self.cad_ref.points_m) < 2
            ):
                raise ValueError(
                    "DuctSegmentSnapshot with AVAILABLE geometry requires an AVAILABLE cad_ref "
                    "with at least 2 points."
                )
        elif self.cad_ref is not None and self.cad_ref.availability is DataAvailability.AVAILABLE:
            raise ValueError(
                f"DuctSegmentSnapshot with {geometry_availability.value!r} cannot reference "
                "an AVAILABLE cad_ref."
            )


@dataclass(frozen=True)
class DuctNetworkExportSnapshot:
    """Immutable snapshot of one P4 supply or return duct network."""

    network_id: str
    network_type: str  # "SUPPLY" | "RETURN"
    source_node_id: str
    sink_node_id: str | None = None
    system_id: str | None = None
    source_airflow_cfm: float | None = None
    mapped_room_ids: tuple[str, ...] = ()
    nodes: tuple[DuctNodeSnapshot, ...] = ()
    segments: tuple[DuctSegmentSnapshot, ...] = ()
    spatial_availability: NetworkSpatialAvailability | None = None
    dependency_status: str = "NOT_CHECKED"
    input_fingerprint: str | None = None
    result_fingerprint: str | None = None
    stale_reason: str | None = None
    metadata: Mapping[str, FrozenValue] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "network_id", _require_text(self.network_id, "network_id"))
        raw_nt = (
            self.network_type.value
            if isinstance(self.network_type, StrEnum)
            else self.network_type
        )
        object.__setattr__(
            self,
            "network_type",
            _require_text(raw_nt, "network_type"),
        )
        object.__setattr__(
            self,
            "source_node_id",
            _require_text(self.source_node_id, "source_node_id"),
        )
        for opt_name in (
            "sink_node_id",
            "system_id",
            "input_fingerprint",
            "result_fingerprint",
            "stale_reason",
        ):
            object.__setattr__(self, opt_name, _optional_text(getattr(self, opt_name), opt_name))
        object.__setattr__(
            self,
            "source_airflow_cfm",
            _optional_finite_float(self.source_airflow_cfm, "source_airflow_cfm"),
        )
        object.__setattr__(
            self,
            "mapped_room_ids",
            _freeze_str_tuple(self.mapped_room_ids, "mapped_room_ids"),
        )
        nodes = tuple(self.nodes or ())
        if any(not isinstance(n, DuctNodeSnapshot) for n in nodes):
            raise TypeError("nodes must contain only DuctNodeSnapshot items.")
        object.__setattr__(self, "nodes", nodes)
        segments = tuple(self.segments or ())
        if any(not isinstance(s, DuctSegmentSnapshot) for s in segments):
            raise TypeError("segments must contain only DuctSegmentSnapshot items.")
        object.__setattr__(self, "segments", segments)

        available_segments = sum(
            1 for seg in segments if seg.geometry_availability is DataAvailability.AVAILABLE
        )
        total_segments = len(segments)
        if total_segments == 0 or available_segments == 0:
            derived_spatial = NetworkSpatialAvailability.UNAVAILABLE
        elif available_segments == total_segments:
            derived_spatial = NetworkSpatialAvailability.AVAILABLE
        else:
            derived_spatial = NetworkSpatialAvailability.PARTIAL

        if self.spatial_availability is None:
            spatial_avail = derived_spatial
        else:
            spatial_avail = _coerce_enum(
                self.spatial_availability,
                NetworkSpatialAvailability,
                "spatial_availability",
            )
            if spatial_avail is NetworkSpatialAvailability.UNAVAILABLE and available_segments > 0:
                raise ValueError(
                    "DuctNetworkExportSnapshot marked UNAVAILABLE cannot contain segments "
                    "claiming available CAD geometry."
                )
            if spatial_avail is NetworkSpatialAvailability.AVAILABLE and (
                total_segments == 0 or available_segments < total_segments
            ):
                raise ValueError(
                    "DuctNetworkExportSnapshot marked AVAILABLE requires non-empty segments "
                    "all having AVAILABLE CAD geometry."
                )
            if spatial_avail is NetworkSpatialAvailability.PARTIAL and (
                available_segments == 0 or available_segments == total_segments
            ):
                raise ValueError(
                    "DuctNetworkExportSnapshot marked PARTIAL requires a strict subset "
                    "(some, but not all) of its segments to have AVAILABLE CAD geometry."
                )
        object.__setattr__(self, "spatial_availability", spatial_avail)
        object.__setattr__(
            self,
            "dependency_status",
            _require_text(self.dependency_status, "dependency_status"),
        )
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata, "network.metadata"))


@dataclass(frozen=True)
class ExportUnsupportedEntry:
    """Explicit record of project data or metadata omitted/unsupported by CAD export."""

    entity_type: str
    entity_id: str | None
    field_name: str
    reason: str
    availability: DataAvailability = DataAvailability.METADATA_UNSUPPORTED

    def __post_init__(self) -> None:
        object.__setattr__(self, "entity_type", _require_text(self.entity_type, "entity_type"))
        object.__setattr__(self, "entity_id", _optional_text(self.entity_id, "entity_id"))
        object.__setattr__(self, "field_name", _require_text(self.field_name, "field_name"))
        object.__setattr__(self, "reason", _require_text(self.reason, "reason"))
        object.__setattr__(
            self,
            "availability",
            _coerce_enum(self.availability, DataAvailability, "availability"),
        )


@dataclass(frozen=True)
class ProjectCadExportSnapshot:
    """Complete immutable project export snapshot detached from live application state."""

    project_key: str | None = None
    project_name: str | None = None
    schema_version: int | None = None
    units: str = "meters"
    dependency_status: str = "NOT_CHECKED"
    rooms: tuple[RoomExportSnapshot, ...] = ()
    equipment: tuple[EquipmentPlacementSnapshot, ...] = ()
    terminals: tuple[TerminalPlacementSnapshot, ...] = ()
    relationships: tuple[RelationshipExportSnapshot, ...] = ()
    networks: tuple[DuctNetworkExportSnapshot, ...] = ()
    cad_references: tuple[CadSpatialGeometryRef, ...] = ()
    unsupported_items: tuple[ExportUnsupportedEntry, ...] = ()
    metadata: Mapping[str, FrozenValue] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "project_key", _optional_text(self.project_key, "project_key"))
        object.__setattr__(self, "project_name", _optional_text(self.project_name, "project_name"))
        if self.schema_version is not None:
            if isinstance(self.schema_version, bool) or not isinstance(self.schema_version, int):
                raise TypeError("schema_version must be an int or None.")
        object.__setattr__(self, "units", _require_text(self.units, "units"))
        object.__setattr__(
            self,
            "dependency_status",
            _require_text(self.dependency_status, "dependency_status"),
        )
        checks: tuple[tuple[str, type[object]], ...] = (
            ("rooms", RoomExportSnapshot),
            ("equipment", EquipmentPlacementSnapshot),
            ("terminals", TerminalPlacementSnapshot),
            ("relationships", RelationshipExportSnapshot),
            ("networks", DuctNetworkExportSnapshot),
            ("cad_references", CadSpatialGeometryRef),
            ("unsupported_items", ExportUnsupportedEntry),
        )
        for attr_name, expected_cls in checks:
            items = tuple(getattr(self, attr_name) or ())
            if any(not isinstance(item, expected_cls) for item in items):
                raise TypeError(f"{attr_name} must contain only {expected_cls.__name__} instances.")
            object.__setattr__(self, attr_name, items)
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata, "snapshot.metadata"))


@dataclass(frozen=True)
class ExportValidationFinding:
    """Validation finding identifying why export is blocked or carrying warnings."""

    code: ExportValidationCode
    severity: ExportValidationSeverity
    entity_type: str
    entity_id: str | None
    message: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", _coerce_enum(self.code, ExportValidationCode, "code"))
        object.__setattr__(
            self, "severity", _coerce_enum(self.severity, ExportValidationSeverity, "severity")
        )
        object.__setattr__(self, "entity_type", _require_text(self.entity_type, "entity_type"))
        object.__setattr__(self, "entity_id", _optional_text(self.entity_id, "entity_id"))
        object.__setattr__(self, "message", _require_text(self.message, "message"))


@dataclass(frozen=True)
class ProjectCadExportResult:
    """Validation readiness result for Unified Project CAD Export."""

    request: ProjectCadExportRequest
    snapshot: ProjectCadExportSnapshot | None = None
    findings: tuple[ExportValidationFinding, ...] = ()
    readiness: ExportReadiness | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.request, ProjectCadExportRequest):
            raise TypeError("request must be a ProjectCadExportRequest.")
        if self.snapshot is not None and not isinstance(self.snapshot, ProjectCadExportSnapshot):
            raise TypeError("snapshot must be a ProjectCadExportSnapshot or None.")
        findings = tuple(self.findings or ())
        if any(not isinstance(f, ExportValidationFinding) for f in findings):
            raise TypeError("findings must contain only ExportValidationFinding instances.")
        object.__setattr__(self, "findings", findings)

        has_error = any(f.severity is ExportValidationSeverity.ERROR for f in findings)
        has_warning = any(f.severity is ExportValidationSeverity.WARNING for f in findings)
        if self.readiness is None:
            if self.snapshot is None or has_error:
                resolved = ExportReadiness.NOT_READY
            elif has_warning:
                resolved = ExportReadiness.READY_WITH_WARNINGS
            else:
                resolved = ExportReadiness.READY
        else:
            resolved = _coerce_enum(self.readiness, ExportReadiness, "readiness")
            if resolved in {ExportReadiness.READY, ExportReadiness.READY_WITH_WARNINGS}:
                if self.snapshot is None:
                    raise ValueError(
                        "ExportResult cannot be ready without a ProjectCadExportSnapshot."
                    )
                if has_error:
                    raise ValueError(
                        "ExportResult cannot be ready when ERROR findings exist."
                    )
            if resolved is ExportReadiness.READY and has_warning:
                raise ValueError(
                    "ExportResult cannot be READY when WARNING findings exist."
                )
            if resolved is ExportReadiness.READY_WITH_WARNINGS and not has_warning:
                raise ValueError(
                    "ExportResult cannot be READY_WITH_WARNINGS without at least one WARNING finding."
                )
        object.__setattr__(self, "readiness", resolved)

    @property
    def is_ready(self) -> bool:
        return self.readiness in {ExportReadiness.READY, ExportReadiness.READY_WITH_WARNINGS}


@dataclass(frozen=True)
class VerifiedSpatialPlacement:
    """Explicit, metre-based placement evidence tied to canonical entity IDs."""

    entity_type: str
    entity_id: str
    system_id: str
    x_m: float
    y_m: float
    room_id: str | None = None
    rotation_deg: float | None = None
    anchor: str | None = None
    source: str = "explicit_project_placement"

    def __post_init__(self) -> None:
        if self.entity_type not in {"indoor_unit", "air_terminal", "duct_node"}:
            raise ValueError(
                "entity_type must be 'indoor_unit', 'air_terminal', or 'duct_node'."
            )
        object.__setattr__(self, "entity_id", _require_text(self.entity_id, "entity_id"))
        object.__setattr__(self, "system_id", _require_text(self.system_id, "system_id"))
        object.__setattr__(self, "room_id", _optional_text(self.room_id, "room_id"))
        object.__setattr__(self, "x_m", _finite_float(self.x_m, "x_m"))
        object.__setattr__(self, "y_m", _finite_float(self.y_m, "y_m"))
        object.__setattr__(
            self, "rotation_deg", _optional_finite_float(self.rotation_deg, "rotation_deg")
        )
        object.__setattr__(self, "anchor", _optional_text(self.anchor, "anchor"))
        object.__setattr__(self, "source", _require_text(self.source, "source"))


@runtime_checkable
class _ProjectRoomSource(Protocol):
    project_room_id: str
    system_id: str
    name: str
    exterior_polygon_m: Sequence[Sequence[float]]
    interior_holes_m: Sequence[Sequence[Sequence[float]]]
    area_m2: float
    perimeter_m: float
    ceiling_height_m: float | None
    geometry_revision: int
    validation_status: str
    downstream_placement_supported: bool
    source: str
    source_drawing: str
    source_identifiers: Mapping[str, str]
    source_layers: Sequence[str]
    metadata: Mapping[str, object]


@runtime_checkable
class _ProjectRoomServiceSource(Protocol):
    project_key: str | None

    def list_all_rooms(self) -> Sequence[_ProjectRoomSource]: ...

    def dependency_state(self, room_id: str) -> Mapping[str, Mapping[str, object]]: ...


@runtime_checkable
class _RelationshipSource(Protocol):
    relationship_id: str
    relationship_type: object
    status: object
    source: object
    room_id: str | None
    indoor_unit_id: str | None
    component_id: str | None
    cad_handle: str | None
    imported_room_id: str | None
    source_system_id: str | None
    system_id: str | None
    network_id: str | None
    terminal_id: str | None
    air_terminal_id: str | None
    air_terminal_kind: object | None
    node_id: str | None
    segment_ids: Sequence[str]
    geometry_signature: str | None
    room_geometry_revision: int | None
    mapping_revision: int | None
    import_fingerprint: str | None
    actor: str | None
    reason: str | None
    status_history: Sequence[object]
    stale_reasons: Sequence[str]
    metadata: Mapping[str, object]


@runtime_checkable
class _RelationshipRegistrySource(Protocol):
    project_key: str | None
    relationships: Sequence[_RelationshipSource]


@runtime_checkable
class _ConfirmedSelectionSource(Protocol):
    selection_id: str
    room_id: str
    system_id: str
    quantity: int
    catalog_id: str
    catalog_version: str
    catalog_sha256: str
    manufacturer: str | None
    model: str
    equipment_id: str
    category: str | None
    catalog_airflow_cfm: float | None
    available_esp_inwg: float | None
    dependency_status: str
    input_fingerprint: str | None
    result_fingerprint: str | None

    def to_dict(self) -> Mapping[str, object]: ...


@runtime_checkable
class _CadEntitySource(Protocol):
    handle: str
    kind: object
    layer: str
    geometry: Sequence[Sequence[float]]
    source_units: str
    bulges: Sequence[float]
    closed: bool
    rotation_deg: float
    text: str | None
    block_name: str | None


@runtime_checkable
class _CadImportSource(Protocol):
    path: str
    version: str
    units: str
    target_units: str
    scale_to_target: float
    entities: Sequence[_CadEntitySource]


@runtime_checkable
class _CadDrawingContextSource(Protocol):
    drawing_id: str
    session_id: str | None
    cad_import: _CadImportSource


@runtime_checkable
class _RevisionedCadDrawingContextSource(_CadDrawingContextSource, Protocol):
    drawing_revision: str
    import_fingerprint: str | None


@dataclass(frozen=True)
class VerifiedCadDrawingContext:
    """CAD drawing source with explicit revision and optional content fingerprint."""

    drawing_id: str
    session_id: str | None
    drawing_revision: str
    import_fingerprint: str | None
    cad_import: _CadImportSource

    def __post_init__(self) -> None:
        object.__setattr__(self, "drawing_id", _require_text(self.drawing_id, "drawing_id"))
        object.__setattr__(
            self,
            "session_id",
            _optional_text(self.session_id, "session_id"),
        )
        object.__setattr__(
            self,
            "drawing_revision",
            _require_text(self.drawing_revision, "drawing_revision"),
        )
        object.__setattr__(
            self,
            "import_fingerprint",
            _optional_text(self.import_fingerprint, "import_fingerprint"),
        )
        if not isinstance(self.cad_import, _CadImportSource):
            raise TypeError("cad_import must satisfy the CAD import source contract.")


_TARGET_UNIT_TO_M = {
    "m": 1.0,
    "meter": 1.0,
    "meters": 1.0,
    "metre": 1.0,
    "metres": 1.0,
    "ft": 0.3048,
    "foot": 0.3048,
    "feet": 0.3048,
    "in": 0.0254,
    "inch": 0.0254,
    "inches": 0.0254,
    "mm": 0.001,
    "millimeter": 0.001,
    "millimeters": 0.001,
    "millimetre": 0.001,
    "millimetres": 0.001,
    "cm": 0.01,
    "centimeter": 0.01,
    "centimeters": 0.01,
    "centimetre": 0.01,
    "centimetres": 0.01,
}


def _enum_text(value: object, label: str) -> str:
    if isinstance(value, StrEnum):
        value = value.value
    return _require_text(value, label)


def _source_value(mapping: Mapping[str, object], key: str, default: object = None) -> object:
    return mapping[key] if key in mapping else default


def _record_unverified_rotation(
    unsupported: list[ExportUnsupportedEntry],
    *,
    entity_type: str,
    entity_id: str | None,
    placement: SpatialPlacement,
) -> None:
    if placement.has_coordinates and placement.rotation_deg is None:
        unsupported.append(ExportUnsupportedEntry(
            entity_type=entity_type,
            entity_id=entity_id,
            field_name="rotation_deg",
            reason="No verified rotation source is available; rotation metadata is omitted.",
            availability=DataAvailability.METADATA_UNSUPPORTED,
        ))


def _dependency_status(graph: Mapping[str, Mapping[str, object]] | None) -> str:
    if not graph:
        return "NOT_CHECKED"
    statuses: dict[str, str] = {}
    records: dict[str, Mapping[str, object]] = {}
    for kind, record in graph.items():
        if not isinstance(kind, str) or not isinstance(record, Mapping):
            continue
        records[kind] = record
        raw_status = record.get("status", "NOT_CHECKED")
        status = raw_status if isinstance(raw_status, str) else "INVALID"
        statuses[kind] = status if status in {
            "CURRENT", "STALE", "INVALID", "BLOCKED", "NOT_CHECKED",
            "REVALIDATION_FAILED",
        } else "INVALID"
    if not statuses:
        return "NOT_CHECKED"
    changed = True
    while changed:
        changed = False
        for kind, record in records.items():
            if statuses[kind] != "CURRENT":
                continue
            if not record.get("input_fingerprint") or not record.get("result_fingerprint"):
                statuses[kind] = "BLOCKED"
                changed = True
                continue
            upstream = record.get("upstream", {})
            if not isinstance(upstream, Mapping):
                statuses[kind] = "INVALID"
                changed = True
                continue
            for upstream_kind, revision in upstream.items():
                source = records.get(upstream_kind)
                if source is None:
                    statuses[kind] = "INVALID"
                    changed = True
                    break
                source_revision = source.get("revision")
                if (
                    not isinstance(revision, int)
                    or isinstance(revision, bool)
                    or not isinstance(source_revision, int)
                    or isinstance(source_revision, bool)
                ):
                    statuses[kind] = "INVALID"
                    changed = True
                    break
                if statuses.get(upstream_kind) != "CURRENT" or source_revision != revision:
                    statuses[kind] = "BLOCKED"
                    changed = True
                    break
    for status in ("INVALID", "REVALIDATION_FAILED", "STALE", "BLOCKED"):
        if status in statuses.values():
            return status
    if all(status == "CURRENT" for status in statuses.values()):
        return "CURRENT"
    return "NOT_CHECKED"


def _relationship_snapshot(rel: _RelationshipSource) -> RelationshipExportSnapshot:
    if not isinstance(rel, _RelationshipSource):
        raise TypeError("relationships must contain ProjectRelationship contract values.")
    return RelationshipExportSnapshot(
        relationship_id=rel.relationship_id,
        relationship_type=_enum_text(rel.relationship_type, "relationship_type"),
        status=_enum_text(rel.status, "relationship_status"),
        source=_enum_text(rel.source, "relationship_source"),
        room_id=rel.room_id,
        indoor_unit_id=rel.indoor_unit_id,
        component_id=rel.component_id,
        cad_handle=rel.cad_handle,
        imported_room_id=rel.imported_room_id,
        source_system_id=rel.source_system_id,
        system_id=rel.system_id,
        network_id=rel.network_id,
        terminal_id=rel.terminal_id,
        air_terminal_id=rel.air_terminal_id,
        air_terminal_kind=(
            _enum_text(rel.air_terminal_kind, "air_terminal_kind")
            if rel.air_terminal_kind is not None
            else None
        ),
        node_id=rel.node_id,
        segment_ids=tuple(rel.segment_ids),
        geometry_signature=rel.geometry_signature,
        room_geometry_revision=rel.room_geometry_revision,
        mapping_revision=rel.mapping_revision,
        import_fingerprint=rel.import_fingerprint,
        stale_reasons=tuple(rel.stale_reasons),
        metadata={
            "source_metadata": rel.metadata,
            "actor": rel.actor,
            "reason": rel.reason,
            "status_history": tuple(event.to_dict() for event in rel.status_history),
        },
    )


@dataclass(frozen=True)
class _PreparedCadDrawing:
    drawing_id: str
    session_id: str | None
    drawing_revision: str | None
    import_fingerprint: str | None
    path: str
    version: str
    source_units: str
    source_to_m_scale: float | None
    target_to_m_scale: float | None
    entities: Mapping[str, _CadEntitySource]


def _prepare_cad_drawings(
    cad_drawings: Sequence[_CadDrawingContextSource],
) -> dict[str, _PreparedCadDrawing]:
    prepared: dict[str, _PreparedCadDrawing] = {}
    for context in cad_drawings:
        if not isinstance(context, _CadDrawingContextSource):
            raise TypeError("cad_drawings must contain verified CAD drawing contexts.")
        drawing_id = _require_text(context.drawing_id, "drawing_id")
        session_id = _optional_text(context.session_id, "session_id")
        if isinstance(context, _RevisionedCadDrawingContextSource):
            drawing_revision = _require_text(context.drawing_revision, "drawing_revision")
            import_fingerprint = _optional_text(
                context.import_fingerprint, "import_fingerprint"
            )
        else:
            drawing_revision = None
            import_fingerprint = None
        cad = context.cad_import
        if not isinstance(cad, _CadImportSource):
            raise TypeError("cad_import must satisfy the CAD import source contract.")
        source_units = _require_text(cad.units, "cad_import.units")
        target_units = _require_text(cad.target_units, "cad_import.target_units")
        raw_scale = cad.scale_to_target
        scale_to_target = _positive_scale(raw_scale, "cad_import.scale_to_target")
        target_factor = _TARGET_UNIT_TO_M.get(target_units.casefold().strip())
        source_kind = _source_unit_kind(source_units)
        source_scale: float | None = None
        if target_factor is not None and source_kind != "unresolved":
            source_scale = scale_to_target * target_factor
            expected_source_scale = _TARGET_UNIT_TO_M.get(source_units.casefold().strip())
            if expected_source_scale is None or not math.isclose(
                source_scale, expected_source_scale, rel_tol=1e-9, abs_tol=1e-12
            ):
                source_scale = None
        entities: dict[str, _CadEntitySource] = {}
        for entity in cad.entities:
            if not isinstance(entity, _CadEntitySource):
                raise TypeError("CAD import entities must satisfy the CAD entity source contract.")
            handle = _require_text(entity.handle, "cad_entity.handle")
            if entity.source_units != source_units:
                raise ValueError(
                    f"CAD entity {handle!r} source units do not match its drawing."
                )
            if handle in entities:
                raise ValueError(f"CAD drawing {drawing_id!r} contains duplicate handle {handle!r}.")
            entities[handle] = entity
        if drawing_id in prepared:
            raise ValueError(f"Duplicate CAD drawing context {drawing_id!r}.")
        prepared[drawing_id] = _PreparedCadDrawing(
            drawing_id=drawing_id,
            session_id=session_id,
            drawing_revision=drawing_revision,
            import_fingerprint=import_fingerprint,
            path=_require_text(cad.path, "cad_import.path"),
            version=_require_text(cad.version, "cad_import.version"),
            source_units=source_units,
            source_to_m_scale=source_scale,
            target_to_m_scale=target_factor if source_scale is not None else None,
            entities=MappingProxyType(entities),
        )
    return prepared


def _cad_ref_for(
    drawing: _PreparedCadDrawing,
    entity: _CadEntitySource,
    *,
    geometry_signature: str | None = None,
) -> CadSpatialGeometryRef:
    entity_kind = _enum_text(entity.kind, "cad_entity.kind")
    layer = _require_text(entity.layer, "cad_entity.layer")
    geometry = tuple(entity.geometry)
    if entity_kind == "UNSUPPORTED":
        return CadSpatialGeometryRef(
            cad_handle=entity.handle,
            entity_kind=entity_kind,
            layer=layer,
            availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
            source_units=drawing.source_units,
            drawing_id=drawing.drawing_id,
            drawing_session_id=drawing.session_id,
            drawing_revision=drawing.drawing_revision,
            import_fingerprint=drawing.import_fingerprint,
            geometry_signature=geometry_signature,
        )
    if drawing.target_to_m_scale is None or not geometry:
        return CadSpatialGeometryRef(
            cad_handle=entity.handle,
            entity_kind=entity_kind,
            layer=layer,
            availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
            source_units=drawing.source_units,
            drawing_id=drawing.drawing_id,
            drawing_session_id=drawing.session_id,
            drawing_revision=drawing.drawing_revision,
            import_fingerprint=drawing.import_fingerprint,
            geometry_signature=geometry_signature,
        )
    points_m = tuple(
        tuple(_finite_float(coord, f"cad_entity.{entity.handle}.geometry") * drawing.target_to_m_scale
              for coord in point)
        for point in geometry
    )
    return CadSpatialGeometryRef(
        cad_handle=entity.handle,
        entity_kind=entity_kind,
        layer=layer,
        availability=DataAvailability.AVAILABLE,
        points_m=points_m,
        bulges=tuple(entity.bulges),
        closed=entity.closed,
        source_units=drawing.source_units,
        source_to_m_scale=drawing.source_to_m_scale,
        drawing_id=drawing.drawing_id,
        drawing_session_id=drawing.session_id,
        drawing_revision=drawing.drawing_revision,
        import_fingerprint=drawing.import_fingerprint,
        geometry_signature=geometry_signature,
    )


def _scoped_cad_entity(
    rel: _RelationshipSource,
    drawings: Mapping[str, _PreparedCadDrawing],
) -> tuple[_PreparedCadDrawing, _CadEntitySource] | None:
    if rel.cad_handle is None:
        return None
    drawing_id = rel.metadata.get("cad_drawing_id")
    session_id = rel.metadata.get("cad_session_id")
    if (
        not isinstance(drawing_id, str) or not drawing_id.strip()
        or not isinstance(session_id, str) or not session_id.strip()
    ):
        return None
    drawing = drawings.get(drawing_id)
    if drawing is None or drawing.session_id != session_id:
        return None
    entity = drawing.entities.get(rel.cad_handle)
    if entity is None:
        return None
    return drawing, entity


def _cad_entity_signature(entity: _CadEntitySource) -> str:
    payload = {
        "handle": entity.handle,
        "kind": _enum_text(entity.kind, "cad_entity.kind"),
        "layer": entity.layer,
        "geometry": entity.geometry,
        "closed": entity.closed,
        "text": entity.text,
        "block_name": entity.block_name,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(encoded.encode("utf-8")).hexdigest()


def _supported_cad_geometry(
    ref: CadSpatialGeometryRef | None, *, polyline_only: bool = False
) -> bool:
    if ref is None or ref.availability is not DataAvailability.AVAILABLE:
        return False
    polyline_shape = (
        ref.entity_kind in {"LWPOLYLINE", "POLYLINE"}
        and len(ref.points_m) >= (3 if ref.closed else 2)
        and (not ref.bulges or len(ref.bulges) == len(ref.points_m))
    )
    supported_shape = (
        polyline_shape
        if polyline_only
        else (
            ref.entity_kind == "LINE" and len(ref.points_m) == 2 and not ref.bulges
        ) or polyline_shape
    )
    return supported_shape and all(
        len(point) == 2 or all(value == 0.0 for value in point[2:])
        for point in ref.points_m
    )


def _relationship_matches_cad_ref(
    relationship: RelationshipExportSnapshot,
    ref: CadSpatialGeometryRef,
) -> bool:
    if (
        _enum_text(relationship.status, "relationship_status") != "resolved"
        or relationship.cad_handle != ref.cad_handle
    ):
        return False
    source_metadata = relationship.metadata.get("source_metadata")
    if not isinstance(source_metadata, Mapping):
        return False
    drawing_id = (
        source_metadata.get("cad_drawing_id")
    )
    session_id = (
        source_metadata.get("cad_session_id")
    )
    drawing_revision = (
        source_metadata.get("cad_revision")
    )
    source_import_fingerprint = (
        source_metadata.get("cad_import_fingerprint")
    )
    if not isinstance(drawing_id, str) or not drawing_id.strip():
        return False
    return (
        drawing_id == ref.drawing_id
        and session_id == ref.drawing_session_id
        and drawing_revision == ref.drawing_revision
        and relationship.import_fingerprint == ref.import_fingerprint
        and source_import_fingerprint == relationship.import_fingerprint
        and (
            relationship.geometry_signature is None
            or relationship.geometry_signature == ref.geometry_signature
        )
    )


def _relationship_cad_ref(
    rel: _RelationshipSource,
    drawings: Mapping[str, _PreparedCadDrawing],
    unsupported: list[ExportUnsupportedEntry],
    *,
    minimum_points: int = 1,
) -> CadSpatialGeometryRef | None:
    if rel.cad_handle is None:
        return None
    status = _enum_text(rel.status, "relationship_status")
    scoped = _scoped_cad_entity(rel, drawings)
    if status != "resolved":
        unsupported.append(ExportUnsupportedEntry(
            entity_type="cad_relationship",
            entity_id=rel.relationship_id,
            field_name="geometry",
            reason=f"CAD geometry is not used because relationship status is {status!r}.",
            availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
        ))
        return None
    if scoped is None:
        unsupported.append(ExportUnsupportedEntry(
            entity_type="cad_relationship",
            entity_id=rel.relationship_id,
            field_name="geometry",
            reason="No matching CAD handle exists in its explicit drawing/session context.",
            availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
        ))
        return None
    drawing, entity = scoped
    source_metadata = rel.metadata
    if (
        source_metadata.get("cad_revision") != drawing.drawing_revision
        or source_metadata.get("cad_import_fingerprint") != rel.import_fingerprint
        or rel.import_fingerprint != drawing.import_fingerprint
    ):
        unsupported.append(ExportUnsupportedEntry(
            entity_type="cad_relationship",
            entity_id=rel.relationship_id,
            field_name="source_revision",
            reason=(
                "The supplied CAD drawing context does not expose a revision or import "
                "fingerprint for provenance matching."
            ),
            availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
        ))
        return None
    if rel.geometry_signature is not None:
        current_signature = _cad_entity_signature(entity)
        if current_signature != rel.geometry_signature:
            unsupported.append(ExportUnsupportedEntry(
                entity_type="cad_entity",
                entity_id=entity.handle,
                field_name="geometry_signature",
                reason="Current CAD entity geometry does not match the relationship signature.",
                availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
            ))
            return None
    ref = _cad_ref_for(drawing, entity, geometry_signature=rel.geometry_signature)
    if ref.availability is not DataAvailability.AVAILABLE:
        unsupported.append(ExportUnsupportedEntry(
            entity_type="cad_entity",
            entity_id=entity.handle,
            field_name="geometry",
            reason=(
                "CAD source geometry is unsupported or lacks verified source-to-metre "
                "conversion."
            ),
            availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
        ))
        return ref
    if any(value != 0.0 for value in ref.bulges) and (
        drawing.drawing_revision is None and drawing.import_fingerprint is None
    ):
        unsupported.append(ExportUnsupportedEntry(
            entity_type="cad_entity",
            entity_id=entity.handle,
            field_name="geometry_signature",
            reason=(
                "The P2 geometry signature does not cover polyline bulges, and no verified "
                "drawing revision or import fingerprint is available."
            ),
            availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
        ))
        return CadSpatialGeometryRef(
            cad_handle=ref.cad_handle,
            entity_kind=ref.entity_kind,
            layer=ref.layer,
            availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
            bulges=ref.bulges,
            closed=ref.closed,
            source_units=ref.source_units,
            source_to_m_scale=ref.source_to_m_scale,
            drawing_id=ref.drawing_id,
            drawing_session_id=ref.drawing_session_id,
            drawing_revision=ref.drawing_revision,
            import_fingerprint=ref.import_fingerprint,
            geometry_signature=ref.geometry_signature,
        )
    if len(ref.points_m) < minimum_points:
        unsupported.append(ExportUnsupportedEntry(
            entity_type="cad_entity",
            entity_id=entity.handle,
            field_name="geometry",
            reason=f"CAD geometry requires at least {minimum_points} points.",
            availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
        ))
        return CadSpatialGeometryRef(
            cad_handle=ref.cad_handle,
            entity_kind=ref.entity_kind,
            layer=ref.layer,
            availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
            source_units=ref.source_units,
            source_to_m_scale=ref.source_to_m_scale,
            drawing_id=ref.drawing_id,
            drawing_session_id=ref.drawing_session_id,
            geometry_signature=ref.geometry_signature,
        )
    return ref


def _cad_point_placement(
    rel: _RelationshipSource,
    drawings: Mapping[str, _PreparedCadDrawing],
    unsupported: list[ExportUnsupportedEntry],
) -> tuple[SpatialPlacement, CadSpatialGeometryRef | None]:
    ref = _relationship_cad_ref(rel, drawings, unsupported)
    if ref is None or ref.availability is not DataAvailability.AVAILABLE:
        return SpatialPlacement.unavailable(
            DataAvailability.COORDINATE_UNAVAILABLE,
            source="cad_relationship",
            detail="No verified CAD point placement is available.",
        ), ref
    scoped = _scoped_cad_entity(rel, drawings)
    if scoped is None:
        return SpatialPlacement.unavailable(), ref
    _, entity = scoped
    if (
        _enum_text(entity.kind, "cad_entity.kind") not in {"INSERT", "CIRCLE", "TEXT", "MTEXT"}
        or len(ref.points_m) != 1
        or len(ref.points_m[0]) < 2
    ):
        unsupported.append(ExportUnsupportedEntry(
            entity_type="cad_entity",
            entity_id=entity.handle,
            field_name="placement",
            reason="The explicitly assigned CAD entity is not a single-point terminal symbol.",
            availability=DataAvailability.COORDINATE_UNAVAILABLE,
        ))
        return SpatialPlacement.unavailable(
            DataAvailability.COORDINATE_UNAVAILABLE,
            source="cad_relationship",
            detail="Assigned CAD geometry does not define one terminal point.",
        ), ref
    return SpatialPlacement(
        availability=DataAvailability.AVAILABLE,
        x_m=ref.points_m[0][0],
        y_m=ref.points_m[0][1],
        rotation_deg=(
            entity.rotation_deg
            if getattr(entity, "rotation_verified", False)
            else None
        ),
        anchor="insert",
        source="verified_cad_relationship",
    ), ref


def _verified_placement(
    evidence: Sequence[VerifiedSpatialPlacement],
    *,
    entity_type: str,
    entity_id: str,
    system_id: str,
    room_id: str | None,
    room_ids: set[str],
    unsupported: list[ExportUnsupportedEntry],
) -> SpatialPlacement:
    matches = [
        item for item in evidence
        if item.entity_type == entity_type and item.entity_id == entity_id
    ]
    exact = [
        item for item in matches
        if item.system_id == system_id and item.room_id == room_id
    ]
    if len(exact) == 1 and (room_id is None or room_id in room_ids):
        item = exact[0]
        return SpatialPlacement(
            availability=DataAvailability.AVAILABLE,
            x_m=item.x_m,
            y_m=item.y_m,
            rotation_deg=item.rotation_deg,
            anchor=item.anchor,
            source=item.source,
        )
    if matches:
        unsupported.append(ExportUnsupportedEntry(
            entity_type=entity_type,
            entity_id=entity_id,
            field_name="placement",
            reason="Placement identity, system, or canonical room reference did not match.",
            availability=DataAvailability.COORDINATE_UNAVAILABLE,
        ))
    return SpatialPlacement.unavailable(
        DataAvailability.COORDINATE_UNAVAILABLE,
        source="project_source",
        detail="No verified placement evidence matched this persistent identity.",
    )


def build_project_cad_export_snapshot(
    *,
    project_room_service: _ProjectRoomServiceSource,
    project_relationships: _RelationshipRegistrySource,
    confirmed_selections: Mapping[tuple[str, str], _ConfirmedSelectionSource] | None = None,
    cart: Mapping[str, Mapping[str, object]] | None = None,
    project_components: Mapping[str, object] | None = None,
    p4_state: Mapping[str, object] | None = None,
    unified_dependencies: Mapping[str, Mapping[str, object]] | None = None,
    project_key: str | None = None,
    project_name: str | None = None,
    schema_version: int | None = None,
    units: str = "meters",
    cad_drawings: Sequence[_CadDrawingContextSource] = (),
    verified_placements: Sequence[VerifiedSpatialPlacement] = (),
    cad_layer_categories: Mapping[str, Mapping[str, str]] | None = None,
    metadata: Mapping[str, object] | None = None,
) -> ProjectCadExportSnapshot:
    """Build a deterministic detached snapshot from explicit project source contracts.

    CAD coordinates are used only when a relationship identifies both a CAD
    handle and drawing/session scope. CAD import geometry is already expressed
    in its declared target units; verified target-unit conversion is applied
    once here. No location is inferred from room geometry or network topology.
    """
    if not isinstance(project_room_service, _ProjectRoomServiceSource):
        raise TypeError("project_room_service must provide the canonical room service contract.")
    if not isinstance(project_relationships, _RelationshipRegistrySource):
        raise TypeError("project_relationships must provide the relationship registry contract.")
    if project_key is not None:
        project_key = _optional_text(project_key, "project_key")
    project_name = _optional_text(project_name, "project_name")
    units = _require_text(units, "units")
    source_metadata = _freeze_mapping(metadata, "snapshot.metadata")
    source_cart = cart if cart is not None else {}
    source_components = project_components if project_components is not None else {}
    source_p4 = p4_state if p4_state is not None else {}
    selections = confirmed_selections if confirmed_selections is not None else {}
    if not isinstance(source_cart, Mapping):
        raise TypeError("cart must be a mapping.")
    if not isinstance(source_components, Mapping):
        raise TypeError("project_components must be a mapping.")
    if not isinstance(source_p4, Mapping):
        raise TypeError("p4_state must be a mapping.")
    if not isinstance(selections, Mapping):
        raise TypeError("confirmed_selections must be a mapping.")
    evidence = tuple(verified_placements)
    if any(not isinstance(item, VerifiedSpatialPlacement) for item in evidence):
        raise TypeError("verified_placements must contain VerifiedSpatialPlacement values.")
    drawings = _prepare_cad_drawings(cad_drawings)
    unsupported: list[ExportUnsupportedEntry] = []
    cad_references: dict[tuple[str | None, str], CadSpatialGeometryRef] = {}
    cad_relationships_consumed: set[str] = set()
    identity_candidates = {
        "explicit": project_key,
        "room_service": project_room_service.project_key,
        "relationship_registry": project_relationships.project_key,
        "project_metadata": source_metadata.get("project_key"),
    }
    p4_allocations_for_identity = source_p4.get("airflow_allocations", ())
    p4_returns_for_identity = source_p4.get("return_terminals", ())
    if not isinstance(p4_allocations_for_identity, (list, tuple)):
        raise TypeError("p4_state.airflow_allocations must be an array.")
    if not isinstance(p4_returns_for_identity, (list, tuple)):
        raise TypeError("p4_state.return_terminals must be an array.")
    for index, allocation in enumerate(p4_allocations_for_identity):
        if isinstance(allocation, Mapping) and allocation.get("project_key") is not None:
            identity_candidates[f"p4.airflow_allocations[{index}]"] = allocation["project_key"]
    for index, return_record in enumerate(p4_returns_for_identity):
        if isinstance(return_record, Mapping) and return_record.get("project_key") is not None:
            identity_candidates[f"p4.return_terminals[{index}]"] = return_record["project_key"]
    normalized_candidates: dict[str, str] = {}
    for origin, value in identity_candidates.items():
        if value is not None:
            normalized_candidates[origin] = _require_text(value, f"{origin}.project_key")
    unique_keys = set(normalized_candidates.values())
    resolved_key = next(iter(unique_keys)) if len(unique_keys) == 1 else None
    if len(unique_keys) > 1:
        unsupported.append(ExportUnsupportedEntry(
            entity_type="project",
            entity_id=None,
            field_name="project_key",
            reason="Conflicting project keys: "
                   + ", ".join(f"{key}={value!r}" for key, value in sorted(normalized_candidates.items())),
        ))
    elif not unique_keys:
        unsupported.append(ExportUnsupportedEntry(
            entity_type="project",
            entity_id=None,
            field_name="project_key",
            reason="No canonical project key is available from the supplied source contracts.",
            availability=DataAvailability.IDENTITY_UNAVAILABLE,
        ))
    name_candidates = {
        "explicit": project_name,
        "project_metadata": source_metadata.get("project_name"),
    }
    normalized_names = {
        origin: _require_text(value, f"{origin}.project_name")
        for origin, value in name_candidates.items()
        if value is not None
    }
    unique_names = set(normalized_names.values())
    resolved_name = next(iter(unique_names)) if len(unique_names) == 1 else None
    if len(unique_names) > 1:
        unsupported.append(ExportUnsupportedEntry(
            entity_type="project",
            entity_id=None,
            field_name="project_name",
            reason="Conflicting project names: "
                   + ", ".join(f"{key}={value!r}" for key, value in sorted(normalized_names.items())),
        ))

    room_sources = tuple(project_room_service.list_all_rooms())
    if any(not isinstance(room, _ProjectRoomSource) for room in room_sources):
        raise TypeError("list_all_rooms() must return canonical ProjectRoom contract values.")
    room_sources = tuple(sorted(
        room_sources,
        key=lambda room: (room.system_id, room.name.casefold(), room.project_room_id),
    ))
    room_ids = {room.project_room_id for room in room_sources}
    room_snapshots: list[RoomExportSnapshot] = []
    for room in room_sources:
        dependencies = project_room_service.dependency_state(room.project_room_id)
        room_snapshots.append(RoomExportSnapshot(
            project_room_id=room.project_room_id,
            system_id=room.system_id,
            name=room.name,
            exterior_polygon_m=room.exterior_polygon_m,
            interior_holes_m=room.interior_holes_m,
            area_m2=room.area_m2,
            perimeter_m=room.perimeter_m,
            ceiling_height_m=room.ceiling_height_m,
            geometry_revision=room.geometry_revision,
            validation_status=room.validation_status,
            downstream_placement_supported=room.downstream_placement_supported,
            geometry_availability=DataAvailability.AVAILABLE,
            dependency_status=_dependency_status(dependencies),
            source=room.source,
            source_drawing=room.source_drawing or None,
            source_identifiers=room.source_identifiers,
            source_layers=room.source_layers,
            metadata={
                "source_metadata": room.metadata,
                "dependency_graph": dependencies,
            },
        ))

    relationship_sources = tuple(project_relationships.relationships)
    relationship_snapshots = tuple(sorted(
        (_relationship_snapshot(rel) for rel in relationship_sources),
        key=lambda rel: rel.relationship_id,
    ))
    for rel in relationship_sources:
        if rel.room_id is not None and rel.room_id not in room_ids:
            unsupported.append(ExportUnsupportedEntry(
                entity_type="relationship",
                entity_id=rel.relationship_id,
                field_name="room_id",
                reason=f"Referenced canonical room {rel.room_id!r} is not present.",
                availability=DataAvailability.IDENTITY_UNAVAILABLE,
            ))
        if (
            _enum_text(rel.relationship_type, "relationship_type") == "cad_entity_assignment"
            and rel.node_id is not None
        ):
            _relationship_cad_ref(rel, drawings, unsupported)

    equipment_records: dict[str, dict[str, object]] = {}
    equipment_relations = [
        rel for rel in relationship_sources
        if _enum_text(rel.relationship_type, "relationship_type") == "room_indoor_unit"
    ]
    for rel in equipment_relations:
        if rel.indoor_unit_id is None or rel.system_id is None:
            continue
        record = equipment_records.setdefault(rel.indoor_unit_id, {
            "system_id": rel.system_id,
            "room_id": None,
            "room_refs": set(),
            "served_room_ids": set(),
            "relationship_ids": [],
            "metadata": {},
        })
        if record["system_id"] != rel.system_id:
            unsupported.append(ExportUnsupportedEntry(
                entity_type="equipment",
                entity_id=rel.indoor_unit_id,
                field_name="system_id",
                reason="The same indoor-unit identity is related to multiple systems.",
                availability=DataAvailability.IDENTITY_UNAVAILABLE,
            ))
            record["system_id"] = None
        if rel.room_id is not None:
            record["room_refs"].add(rel.room_id)
            record["served_room_ids"].add(rel.room_id)
        record["relationship_ids"].append(rel.relationship_id)

    cart_items = tuple(source_cart.items())
    if any(not isinstance(key, str) for key, _ in cart_items):
        raise TypeError("cart keys must be system-name strings.")
    for cart_key, cart_item in sorted(cart_items, key=lambda item: item[0]):
        if not isinstance(cart_key, str) or not isinstance(cart_item, Mapping):
            raise TypeError("cart must map string system keys to equipment mappings.")
        indoor_id = cart_item.get("indoor_unit_id")
        if isinstance(indoor_id, str) and indoor_id.strip():
            system_id = cart_item.get("system_id")
            if system_id is None:
                system_id = cart_item.get("system")
            if system_id is not None and not isinstance(system_id, str):
                raise TypeError("cart system identity must be a string when supplied.")
            room_id = cart_item.get("canonical_room_id")
            if room_id is not None and not isinstance(room_id, str):
                raise TypeError("cart canonical_room_id must be a string when supplied.")
            record = equipment_records.setdefault(indoor_id, {
                "system_id": system_id,
                "room_id": None,
                "room_refs": set(),
                "served_room_ids": set(),
                "relationship_ids": [],
                "metadata": {},
            })
            if system_id is not None and record["system_id"] not in (None, system_id):
                unsupported.append(ExportUnsupportedEntry(
                    entity_type="equipment",
                    entity_id=indoor_id,
                    field_name="system_id",
                    reason="Cart and relationship system identities conflict.",
                    availability=DataAvailability.IDENTITY_UNAVAILABLE,
                ))
                record["system_id"] = None
            if room_id is not None:
                record["room_refs"].add(room_id)
                record["served_room_ids"].add(room_id)
            record["metadata"].update(dict(cart_item))

    for record in equipment_records.values():
        room_refs = record["room_refs"]
        record["room_id"] = next(iter(room_refs)) if len(room_refs) == 1 else None

    selection_summaries: dict[tuple[str, str], ConfirmedSelectionSummary] = {}
    selection_metadata: dict[tuple[str, str], Mapping[str, object]] = {}
    for key, selection in selections.items():
        if (
            not isinstance(key, tuple) or len(key) != 2
            or not isinstance(selection, _ConfirmedSelectionSource)
        ):
            raise TypeError("confirmed_selections must map (system_id, room_id) to confirmed selections.")
        if key != (selection.system_id, selection.room_id):
            unsupported.append(ExportUnsupportedEntry(
                entity_type="selection",
                entity_id=selection.selection_id,
                field_name="identity",
                reason="Confirmed selection mapping key does not match its system/room identity.",
                availability=DataAvailability.IDENTITY_UNAVAILABLE,
            ))
            continue
        selection_summaries[key] = ConfirmedSelectionSummary(
            selection_id=selection.selection_id,
            equipment_id=selection.equipment_id,
            system_id=selection.system_id,
            room_id=selection.room_id,
            catalog_id=selection.catalog_id,
            catalog_version=selection.catalog_version,
            catalog_sha256=selection.catalog_sha256,
            manufacturer=selection.manufacturer,
            model=selection.model,
            category=selection.category,
            quantity=selection.quantity,
            catalog_airflow_cfm=selection.catalog_airflow_cfm,
            available_esp_inwg=(
                selection.available_esp_inwg
                if (
                    available_esp_evidence_is_valid(
                        getattr(selection, "available_esp_inwg", None),
                        getattr(selection, "available_esp_provenance", {}),
                    )
                    and isinstance(getattr(selection, "available_esp_provenance", {}), Mapping)
                    and all(
                        isinstance(getattr(selection, "available_esp_provenance", {}).get(key), str)
                        and bool(getattr(selection, "available_esp_provenance", {}).get(key, "").strip())
                        for key in ("source", "catalog_id", "catalog_version", "catalog_sha256")
                    )
                )
                else None
            ),
            available_esp_provenance=dict(
                getattr(selection, "available_esp_provenance", {}) or {}
            ),
            catalog_max_esp_inwg=getattr(selection, "catalog_max_esp_inwg", None),
            required_esp_inwg=(
                (getattr(selection, "design_conditions", {}) or {}).get(
                    "required_esp_inwg"
                )
            ),
            required_esp_provenance=dict(
                getattr(selection, "required_esp_provenance", {}) or {}
            ),
            selection_confirmed=True,
            confirmation_status="confirmed",
            dependency_status=selection.dependency_status,
            input_fingerprint=selection.input_fingerprint,
            result_fingerprint=selection.result_fingerprint,
        )
        selection_metadata[key] = selection.to_dict()

    equipment_snapshots: list[EquipmentPlacementSnapshot] = []
    attached_selections: set[tuple[str, str]] = set()
    for indoor_id, record in sorted(equipment_records.items()):
        system_id = record["system_id"]
        room_id = record["room_id"]
        if not isinstance(system_id, str):
            system_id = None
        if not isinstance(room_id, str):
            room_id = None
        metadata_value = dict(record["metadata"])
        matched_selection = None
        matched_key = None
        for selection_key, summary in selection_summaries.items():
            if (
                selection_key[0] == system_id
                and selection_key[1] == room_id
                and metadata_value.get("equipment_id") == summary.equipment_id
            ):
                matched_selection = summary
                matched_key = selection_key
                break
        if matched_key is not None:
            attached_selections.add(matched_key)
            metadata_value["confirmed_selection"] = selection_metadata[matched_key]
        placement = _verified_placement(
            evidence,
            entity_type="indoor_unit",
            entity_id=indoor_id,
            system_id=system_id or "",
            room_id=room_id,
            room_ids=room_ids,
            unsupported=unsupported,
        ) if system_id else SpatialPlacement.unavailable()
        _record_unverified_rotation(
            unsupported,
            entity_type="indoor_unit",
            entity_id=indoor_id,
            placement=placement,
        )
        equipment_snapshots.append(EquipmentPlacementSnapshot(
            equipment_role="indoor_unit",
            persistent_id=indoor_id,
            identity_availability=DataAvailability.AVAILABLE,
            system_id=system_id,
            room_id=room_id,
            served_room_ids=tuple(sorted(record["served_room_ids"])),
            placement=placement,
            dimensions=EquipmentDimensions(),
            confirmed_selection=matched_selection,
            metadata=metadata_value,
        ))

    for key, summary in sorted(selection_summaries.items()):
        if key in attached_selections:
            continue
        equipment_snapshots.append(EquipmentPlacementSnapshot(
            equipment_role="indoor_unit",
            persistent_id=None,
            identity_availability=DataAvailability.IDENTITY_UNAVAILABLE,
            system_id=summary.system_id,
            room_id=summary.room_id,
            placement=SpatialPlacement.unavailable(
                DataAvailability.PLACEMENT_NOT_CONFIRMED,
                source="confirmed_selection",
                detail="A confirmed selection is not evidence of physical installation.",
            ),
            confirmed_selection=summary,
            metadata={"confirmed_selection": selection_metadata[key]},
        ))

    outdoor_units = source_components.get("outdoor_units", ())
    if not isinstance(outdoor_units, (list, tuple)):
        raise TypeError("project_components.outdoor_units must be a list or tuple.")
    for component in outdoor_units:
        if not isinstance(component, Mapping):
            raise TypeError("project_components.outdoor_units entries must be mappings.")
        component_id = _require_text(component.get("component_id"), "component_id")
        x_raw = component.get("x_m")
        y_raw = component.get("y_m")
        rotation_verified = component.get("rotation_verified", False)
        if not isinstance(rotation_verified, bool):
            raise TypeError("outdoor_unit.rotation_verified must be a bool.")
        if x_raw is not None and y_raw is not None:
            placement = SpatialPlacement(
                availability=DataAvailability.AVAILABLE,
                x_m=_finite_float(x_raw, "outdoor_unit.x_m"),
                y_m=_finite_float(y_raw, "outdoor_unit.y_m"),
                rotation_deg=(
                    _finite_float(component["rotation_deg"], "outdoor_unit.rotation_deg")
                    if rotation_verified and component.get("rotation_deg") is not None
                    else None
                ),
                anchor="origin",
                source="project_components",
            )
            _record_unverified_rotation(
                unsupported,
                entity_type="outdoor_unit",
                entity_id=component_id,
                placement=placement,
            )
        else:
            placement = SpatialPlacement.unavailable(
                DataAvailability.COORDINATE_UNAVAILABLE,
                source="project_components",
                detail="Outdoor-unit placement requires explicit x_m and y_m coordinates.",
            )
            unsupported.append(ExportUnsupportedEntry(
                entity_type="outdoor_unit",
                entity_id=component_id,
                field_name="placement",
                reason="Outdoor-unit coordinates are missing or incomplete.",
                availability=DataAvailability.COORDINATE_UNAVAILABLE,
            ))
        connected = tuple(component.get("connected_indoor_unit_ids") or ())
        if any(not isinstance(item, str) or not item.strip() for item in connected):
            raise TypeError("connected_indoor_unit_ids must contain non-empty strings.")
        related_indoor_ids = {
            rel.indoor_unit_id for rel in relationship_sources
            if _enum_text(rel.relationship_type, "relationship_type") == "outdoor_indoor_unit"
            and rel.component_id == component_id
            and rel.indoor_unit_id is not None
        }
        connected = tuple(sorted(set(connected) | related_indoor_ids))
        width_m = _optional_finite_float(component.get("width_m"), "outdoor_unit.width_m")
        depth_m = _optional_finite_float(component.get("depth_m"), "outdoor_unit.depth_m")
        height_m = _optional_finite_float(component.get("height_m"), "outdoor_unit.height_m")
        dimensions_available = width_m is not None and depth_m is not None
        dimensions = EquipmentDimensions(
            availability=(
                DataAvailability.AVAILABLE
                if dimensions_available
                else DataAvailability.METADATA_UNSUPPORTED
            ),
            width_m=width_m,
            depth_m=depth_m,
            height_m=height_m,
        )
        if not dimensions_available:
            unsupported.append(ExportUnsupportedEntry(
                entity_type="outdoor_unit",
                entity_id=component_id,
                field_name="dimensions",
                reason="Outdoor-unit dimensions lack an explicit width or depth.",
                availability=DataAvailability.METADATA_UNSUPPORTED,
            ))
        system_ids = {
            rel.system_id for rel in relationship_sources
            if _enum_text(rel.relationship_type, "relationship_type") == "outdoor_indoor_unit"
            and rel.component_id == component_id and rel.system_id is not None
        }
        outdoor_system_id = next(iter(system_ids)) if len(system_ids) == 1 else None
        if len(system_ids) > 1:
            unsupported.append(ExportUnsupportedEntry(
                entity_type="outdoor_unit",
                entity_id=component_id,
                field_name="system_id",
                reason="Outdoor-unit relationships claim multiple systems.",
                availability=DataAvailability.IDENTITY_UNAVAILABLE,
            ))
        equipment_snapshots.append(EquipmentPlacementSnapshot(
            equipment_role="outdoor_unit",
            persistent_id=component_id,
            identity_availability=DataAvailability.AVAILABLE,
            system_id=outdoor_system_id,
            connected_indoor_unit_ids=connected,
            placement=placement,
            dimensions=dimensions,
            metadata={key: value for key, value in component.items()
                      if key not in {
                          "component_id", "x_m", "y_m", "rotation_deg", "width_m",
                          "depth_m", "height_m", "connected_indoor_unit_ids",
                          "rotation_verified",
                      }},
        ))

    network_entries = source_p4.get("networks", {})
    if not isinstance(network_entries, Mapping):
        raise TypeError("p4_state.networks must be a mapping.")
    network_snapshots: list[DuctNetworkExportSnapshot] = []
    terminal_records: dict[str, dict[str, object]] = {}
    for rel in relationship_sources:
        rel_type = _enum_text(rel.relationship_type, "relationship_type")
        if rel_type != "room_terminal":
            continue
        terminal_key = rel.air_terminal_id or f"relationship:{rel.relationship_id}"
        if terminal_key in terminal_records:
            unsupported.append(ExportUnsupportedEntry(
                entity_type="air_terminal",
                entity_id=terminal_key,
                field_name="identity",
                reason="Multiple ROOM_TERMINAL relationships claim the same air-terminal identity.",
                availability=DataAvailability.IDENTITY_UNAVAILABLE,
            ))
            continue
        room_id = rel.room_id or ""
        system_id = rel.system_id or ""
        placement = SpatialPlacement.unavailable()
        cad_ref = None
        if rel.air_terminal_id and room_id and system_id:
            placement = _verified_placement(
                evidence,
                entity_type="air_terminal",
                entity_id=rel.air_terminal_id,
                system_id=system_id,
                room_id=room_id,
                room_ids=room_ids,
                unsupported=unsupported,
            )
        if not placement.has_coordinates:
            placement, cad_ref = _cad_point_placement(rel, drawings, unsupported)
        elif rel.cad_handle is not None:
            cad_ref = _relationship_cad_ref(rel, drawings, unsupported)
        _record_unverified_rotation(
            unsupported,
            entity_type="air_terminal",
            entity_id=rel.air_terminal_id,
            placement=placement,
        )
        if rel.cad_handle is not None:
            cad_relationships_consumed.add(rel.relationship_id)
        if cad_ref is not None:
            cad_references[(cad_ref.drawing_id, cad_ref.cad_handle)] = cad_ref
        terminal_records[terminal_key] = {
            "air_terminal_id": rel.air_terminal_id,
            "identity_availability": (
                DataAvailability.AVAILABLE
                if rel.air_terminal_id
                else DataAvailability.IDENTITY_UNAVAILABLE
            ),
            "air_terminal_kind": (
                _enum_text(rel.air_terminal_kind, "air_terminal_kind")
                if rel.air_terminal_kind is not None
                else "unclassified"
            ),
            "project_room_id": room_id,
            "system_id": system_id,
            "terminal_id": rel.terminal_id,
            "network_id": rel.network_id,
            "node_id": rel.node_id,
            "placement": placement,
            "cad_ref": cad_ref,
            "dependency_status": "NOT_CHECKED",
            "metadata": {"relationship_id": rel.relationship_id},
        }

    terminal_network_links: dict[str, list[_RelationshipSource]] = {}
    for rel in relationship_sources:
        if (
            _enum_text(rel.relationship_type, "relationship_type") == "terminal_network"
            and rel.terminal_id is not None
        ):
            terminal_network_links.setdefault(rel.terminal_id, []).append(rel)
    for terminal in terminal_records.values():
        terminal_id = terminal.get("terminal_id")
        links = terminal_network_links.get(terminal_id, ()) if isinstance(terminal_id, str) else ()
        if len(links) == 1:
            terminal["network_id"] = links[0].network_id
            terminal["node_id"] = links[0].node_id
        elif len(links) > 1:
            unsupported.append(ExportUnsupportedEntry(
                entity_type="air_terminal",
                entity_id=terminal.get("air_terminal_id"),
                field_name="network_reference",
                reason="Multiple TERMINAL_NETWORK relationships claim this terminal.",
                availability=DataAvailability.IDENTITY_UNAVAILABLE,
            ))

    p4_returns = source_p4.get("return_terminals", ())
    if not isinstance(p4_returns, (list, tuple)):
        raise TypeError("p4_state.return_terminals must be an array.")
    for return_record in p4_returns:
        if not isinstance(return_record, Mapping):
            raise TypeError("p4_state.return_terminals entries must be mappings.")
        return_id = _require_text(return_record.get("return_grille_id"), "return_grille_id")
        room_id = _require_text(return_record.get("project_room_id"), "return.project_room_id")
        system_id = _require_text(return_record.get("system_id"), "return.system_id")
        placement_id = return_record.get("placement_id")
        if placement_id is not None and not isinstance(placement_id, str):
            raise TypeError("return_terminal.placement_id must be a string or None.")
        matching = [
            item for item in terminal_records.values()
            if item["air_terminal_id"] == return_id
            or (placement_id is not None and item["air_terminal_id"] == placement_id)
        ]
        if len(matching) > 1:
            unsupported.append(ExportUnsupportedEntry(
                entity_type="air_terminal",
                entity_id=return_id,
                field_name="terminal_reference",
                reason="Return terminal identity matches multiple network terminal records.",
                availability=DataAvailability.IDENTITY_UNAVAILABLE,
            ))
            continue
        if matching:
            existing = matching[0]
            if existing["project_room_id"] != room_id or existing["system_id"] != system_id:
                unsupported.append(ExportUnsupportedEntry(
                    entity_type="air_terminal",
                    entity_id=return_id,
                    field_name="canonical_room_reference",
                    reason="Return terminal and ROOM_TERMINAL relationship references disagree.",
                    availability=DataAvailability.IDENTITY_UNAVAILABLE,
                ))
                continue
            existing["air_terminal_kind"] = "return_grille"
            existing["metadata"] = {
                **dict(existing["metadata"]),
                "return_terminal": dict(return_record),
            }
            if return_record.get("return_airflow_cfm") is not None:
                existing["airflow_cfm"] = _finite_float(
                    return_record["return_airflow_cfm"], "return_airflow_cfm"
                )
            continue
        placement = _verified_placement(
            evidence,
            entity_type="air_terminal",
            entity_id=return_id,
            system_id=system_id,
            room_id=room_id,
            room_ids=room_ids,
            unsupported=unsupported,
        )
        airflow = return_record.get("return_airflow_cfm")
        terminal_records[return_id] = {
            "air_terminal_id": return_id,
            "identity_availability": DataAvailability.AVAILABLE,
            "air_terminal_kind": "return_grille",
            "project_room_id": room_id,
            "system_id": system_id,
            "terminal_id": return_record.get("terminal_id"),
            "network_id": return_record.get("network_id"),
            "node_id": None,
            "airflow_cfm": (
                _finite_float(airflow, "return_airflow_cfm") if airflow is not None else None
            ),
            "placement": placement,
            "cad_ref": None,
            "dependency_status": "NOT_CHECKED",
            "metadata": {"return_terminal": dict(return_record)},
        }
        _record_unverified_rotation(
            unsupported,
            entity_type="air_terminal",
            entity_id=return_id,
            placement=placement,
        )

    if any(not isinstance(key, str) for key in network_entries):
        raise TypeError("p4_state.networks keys must be network ID strings.")
    for network_key in sorted(network_entries):
        entry = network_entries[network_key]
        if not isinstance(entry, Mapping):
            raise TypeError("p4_state.networks must map network IDs to network records.")
        network = entry.get("network")
        result = entry.get("result_snapshot")
        if result is None:
            result = {}
        if not isinstance(network, Mapping) or not isinstance(result, Mapping):
            raise TypeError(f"p4_state.networks[{network_key!r}] has an invalid shape.")
        network_system_id = _require_text(entry.get("system_id"), "network.system_id")
        network_id = _require_text(network.get("network_id"), "network.network_id")
        if network_id != network_key:
            unsupported.append(ExportUnsupportedEntry(
                entity_type="duct_network",
                entity_id=network_key,
                field_name="network_id",
                reason="Persisted network key does not match the typed network identity.",
                availability=DataAvailability.IDENTITY_UNAVAILABLE,
            ))
            continue
        raw_nodes = network.get("nodes", ())
        raw_segments = network.get("segments", ())
        raw_terminals = network.get("terminals", ())
        if not all(isinstance(value, (list, tuple)) for value in (raw_nodes, raw_segments, raw_terminals)):
            raise TypeError(f"p4_state.networks[{network_id!r}] topology collections must be arrays.")
        nodes: list[DuctNodeSnapshot] = []
        for node in raw_nodes:
            if not isinstance(node, Mapping):
                raise TypeError("network nodes must be mappings.")
            node_id = _require_text(node.get("node_id"), "node.node_id")
            node_type = _enum_text(node.get("node_type"), "node.node_type")
            node_relations = [
                rel for rel in relationship_sources
                if _enum_text(rel.relationship_type, "relationship_type") == "cad_entity_assignment"
                and rel.node_id == node_id
            ]
            node_ref = None
            node_placement = _verified_placement(
                evidence,
                entity_type="duct_node",
                entity_id=node_id,
                system_id=network_system_id,
                room_id=None,
                room_ids=room_ids,
                unsupported=unsupported,
            )
            if not node_placement.has_coordinates and len(node_relations) == 1:
                node_placement, node_ref = _cad_point_placement(
                    node_relations[0], drawings, unsupported
                )
                cad_relationships_consumed.add(node_relations[0].relationship_id)
                if node_ref is not None:
                    cad_references[(node_ref.drawing_id, node_ref.cad_handle)] = node_ref
            elif len(node_relations) > 1:
                unsupported.append(ExportUnsupportedEntry(
                    entity_type="duct_node",
                    entity_id=node_id,
                    field_name="cad_geometry",
                    reason="Multiple CAD_ENTITY_ASSIGNMENT relationships claim this node.",
                    availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
                ))
            nodes.append(DuctNodeSnapshot(
                node_id=node_id,
                node_type=node_type,
                name=node.get("name"),
                placement=node_placement,
                cad_ref=node_ref,
            ))
        segments: list[DuctSegmentSnapshot] = []
        for segment in raw_segments:
            if not isinstance(segment, Mapping):
                raise TypeError("network segments must be mappings.")
            segment_id = _require_text(segment.get("segment_id"), "segment.segment_id")
            segment_relations = [
                rel for rel in relationship_sources
                if _enum_text(rel.relationship_type, "relationship_type") == "cad_segment_network"
                and rel.network_id == network_id
                and segment_id in rel.segment_ids
            ]
            segment_ref = None
            if len(segment_relations) == 1 and len(segment_relations[0].segment_ids) == 1:
                segment_ref = _relationship_cad_ref(
                    segment_relations[0], drawings, unsupported, minimum_points=2
                )
                cad_relationships_consumed.add(segment_relations[0].relationship_id)
                if segment_ref is not None:
                    cad_references[(segment_ref.drawing_id, segment_ref.cad_handle)] = segment_ref
            elif segment_relations:
                unsupported.append(ExportUnsupportedEntry(
                    entity_type="duct_segment",
                    entity_id=segment_id,
                    field_name="cad_geometry",
                    reason="CAD segment relationship is ambiguous or maps one handle to multiple segments.",
                    availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
                ))
            segments.append(DuctSegmentSnapshot(
                segment_id=segment_id,
                start_node_id=_require_text(segment.get("start_node_id"), "segment.start_node_id"),
                end_node_id=_require_text(segment.get("end_node_id"), "segment.end_node_id"),
                length_ft=_finite_float(segment.get("length_ft"), "segment.length_ft"),
                airflow_cfm=_optional_finite_float(segment.get("airflow_cfm"), "segment.airflow_cfm"),
                width_in=_optional_finite_float(segment.get("width_in"), "segment.width_in"),
                height_in=_optional_finite_float(segment.get("height_in"), "segment.height_in"),
                fitting_k=_finite_float(segment.get("fitting_k", 0.0), "segment.fitting_k"),
                duct_shape=_require_text(segment.get("duct_shape") or "RECTANGULAR", "segment.duct_shape"),
                diameter_in=_optional_finite_float(segment.get("diameter_in"), "segment.diameter_in"),
                cad_ref=segment_ref,
                geometry_availability=(
                    DataAvailability.AVAILABLE
                    if segment_ref is not None
                    and segment_ref.availability is DataAvailability.AVAILABLE
                    and len(segment_ref.points_m) >= 2
                    else DataAvailability.CAD_GEOMETRY_UNAVAILABLE
                ),
            ))
        mapped_rooms = result.get("mapped_room_ids", ())
        if not isinstance(mapped_rooms, (list, tuple)):
            raise TypeError("network result mapped_room_ids must be an array.")
        mapped_room_ids: set[str] = set()
        for mapped_room_id in mapped_rooms:
            if not isinstance(mapped_room_id, str) or not mapped_room_id:
                unsupported.append(ExportUnsupportedEntry(
                    entity_type="duct_network",
                    entity_id=network_id,
                    field_name="mapped_room_ids",
                    reason="Network result contains a non-string canonical room reference.",
                    availability=DataAvailability.IDENTITY_UNAVAILABLE,
                ))
            else:
                mapped_room_ids.add(mapped_room_id)
        mapped_room_ids.update(
            terminal.get("room_id")
            for terminal in raw_terminals
            if isinstance(terminal, Mapping)
            and isinstance(terminal.get("room_id"), str)
            and terminal.get("room_id")
        )
        mapped_room_ids.update(
            rel.room_id for rel in relationship_sources
            if rel.network_id == network_id and rel.room_id is not None
            and _enum_text(rel.relationship_type, "relationship_type") == "room_network"
        )
        network_snapshots.append(DuctNetworkExportSnapshot(
            network_id=network_id,
            network_type=_enum_text(network.get("network_type"), "network.network_type"),
            source_node_id=_require_text(network.get("source_node_id"), "network.source_node_id"),
            sink_node_id=network.get("sink_node_id"),
            system_id=network_system_id,
            source_airflow_cfm=_optional_finite_float(
                network.get("source_airflow_cfm"), "network.source_airflow_cfm"
            ),
            mapped_room_ids=tuple(sorted(mapped_room_ids)),
            nodes=tuple(nodes),
            segments=tuple(segments),
            dependency_status=_require_text(
                result.get("dependency_status", "NOT_CHECKED"),
                "network.dependency_status",
            ),
            input_fingerprint=result.get("input_fingerprint"),
            result_fingerprint=result.get("result_fingerprint"),
            stale_reason=result.get("stale_reason"),
            metadata={"result_snapshot": result},
        ))
        for terminal in raw_terminals:
            if not isinstance(terminal, Mapping):
                raise TypeError("network terminals must be mappings.")
            terminal_id = _require_text(terminal.get("terminal_id"), "terminal.terminal_id")
            room_id = terminal.get("room_id")
            if room_id is not None and not isinstance(room_id, str):
                raise TypeError("network terminal room_id must be a string or None.")
            rel_candidates = [
                rel for rel in relationship_sources
                if _enum_text(rel.relationship_type, "relationship_type") == "room_terminal"
                and rel.terminal_id == terminal_id
            ]
            matching_relations = [
                rel for rel in rel_candidates
                if rel.system_id == network_system_id
                and (room_id is None or rel.room_id == room_id)
            ]
            if len(matching_relations) == 1:
                matched_relation = matching_relations[0]
                key = matched_relation.air_terminal_id or (
                    f"relationship:{matched_relation.relationship_id}"
                )
                if key in terminal_records:
                    terminal_records[key].update({
                        "terminal_id": terminal_id,
                        "network_id": network_id,
                        "node_id": terminal.get("node_id"),
                        "airflow_cfm": _optional_finite_float(
                            terminal.get("required_airflow_cfm"), "terminal.required_airflow_cfm"
                        ),
                        "metadata": {
                            **dict(terminal_records[key]["metadata"]),
                            "network_terminal": dict(terminal),
                        },
                    })
                else:
                    unsupported.append(ExportUnsupportedEntry(
                        entity_type="duct_terminal",
                        entity_id=terminal_id,
                        field_name="air_terminal_identity",
                        reason="ROOM_TERMINAL identity could not be represented in the snapshot.",
                        availability=DataAvailability.IDENTITY_UNAVAILABLE,
                    ))
                continue
            if len(matching_relations) > 1 or rel_candidates:
                reason = (
                    "Multiple ROOM_TERMINAL relationships match this P4 terminal."
                    if len(matching_relations) > 1
                    else "ROOM_TERMINAL relationship identity conflicts with the P4 system or room."
                )
            else:
                reason = "P4 terminal topology has no matching ROOM_TERMINAL identity relationship."
            unsupported.append(ExportUnsupportedEntry(
                entity_type="duct_terminal",
                entity_id=terminal_id,
                field_name="air_terminal_identity",
                reason=reason,
                availability=DataAvailability.IDENTITY_UNAVAILABLE,
            ))
            if isinstance(room_id, str) and room_id:
                if room_id not in room_ids:
                    unsupported.append(ExportUnsupportedEntry(
                        entity_type="duct_terminal",
                        entity_id=terminal_id,
                        field_name="canonical_room_reference",
                        reason=f"P4 terminal references unknown canonical room {room_id!r}.",
                        availability=DataAvailability.IDENTITY_UNAVAILABLE,
                    ))
                terminal_records[f"network:{network_id}:{terminal_id}"] = {
                    "air_terminal_id": None,
                    "identity_availability": DataAvailability.IDENTITY_UNAVAILABLE,
                    "air_terminal_kind": "unclassified",
                    "project_room_id": room_id,
                    "system_id": network_system_id,
                    "terminal_id": terminal_id,
                    "network_id": network_id,
                    "node_id": terminal.get("node_id"),
                    "airflow_cfm": _optional_finite_float(
                        terminal.get("required_airflow_cfm"), "terminal.required_airflow_cfm"
                    ),
                    "placement": SpatialPlacement.unavailable(
                        DataAvailability.IDENTITY_UNAVAILABLE,
                        source="duct_network",
                        detail="No explicit ROOM_TERMINAL identity relationship exists.",
                    ),
                    "cad_ref": None,
                    "dependency_status": _require_text(
                        result.get("dependency_status", "NOT_CHECKED"),
                        "network.dependency_status",
                    ),
                    "metadata": {"network_terminal": dict(terminal)},
                }
            else:
                unsupported.append(ExportUnsupportedEntry(
                    entity_type="duct_terminal",
                    entity_id=terminal_id,
                    field_name="canonical_room_reference",
                    reason="P4 terminal topology has no canonical room reference.",
                    availability=DataAvailability.IDENTITY_UNAVAILABLE,
                ))

    for rel in relationship_sources:
        if rel.cad_handle is None or rel.relationship_id in cad_relationships_consumed:
            continue
        cad_ref = _relationship_cad_ref(rel, drawings, unsupported)
        if cad_ref is not None:
            cad_references[(cad_ref.drawing_id, cad_ref.cad_handle)] = cad_ref

    terminal_snapshots: list[TerminalPlacementSnapshot] = []
    for terminal_key, terminal in sorted(terminal_records.items()):
        room_id = terminal["project_room_id"]
        system_id = terminal["system_id"]
        if not isinstance(room_id, str) or not room_id or not isinstance(system_id, str) or not system_id:
            unsupported.append(ExportUnsupportedEntry(
                entity_type="air_terminal",
                entity_id=terminal.get("air_terminal_id"),
                field_name="canonical_room_reference",
                reason="Terminal source does not provide both canonical room and system IDs.",
                availability=DataAvailability.IDENTITY_UNAVAILABLE,
            ))
            continue
        metadata_value = dict(terminal["metadata"])
        pressure_loss_inwg = terminal.get("pressure_loss_inwg")
        pressure_loss_provenance = terminal.get("pressure_loss_provenance")
        for source_key in ("network_terminal", "return_terminal"):
            source_terminal = metadata_value.get(source_key)
            if not isinstance(source_terminal, Mapping):
                continue
            if pressure_loss_inwg is None:
                pressure_loss_inwg = source_terminal.get("pressure_loss_inwg")
            if not pressure_loss_provenance:
                pressure_loss_provenance = source_terminal.get("pressure_loss_provenance")
        if room_id not in room_ids:
            unsupported.append(ExportUnsupportedEntry(
                entity_type="air_terminal",
                entity_id=terminal.get("air_terminal_id"),
                field_name="canonical_room_reference",
                reason=f"Terminal references unknown canonical room {room_id!r}; placement withheld.",
                availability=DataAvailability.IDENTITY_UNAVAILABLE,
            ))
            placement = SpatialPlacement.unavailable(
                DataAvailability.COORDINATE_UNAVAILABLE,
                source="project_source",
                detail="Canonical room reference did not match ProjectRoomService.",
            )
        else:
            placement = terminal["placement"]
        terminal_snapshots.append(TerminalPlacementSnapshot(
            air_terminal_id=terminal.get("air_terminal_id"),
            identity_availability=terminal["identity_availability"],
            air_terminal_kind=terminal["air_terminal_kind"],
            project_room_id=room_id,
            system_id=system_id,
            terminal_id=terminal.get("terminal_id"),
            network_id=terminal.get("network_id"),
            node_id=terminal.get("node_id"),
            airflow_cfm=terminal.get("airflow_cfm"),
            placement=placement,
            cad_ref=terminal.get("cad_ref"),
            dependency_status=terminal.get("dependency_status", "NOT_CHECKED"),
            input_fingerprint=terminal.get("input_fingerprint"),
            result_fingerprint=terminal.get("result_fingerprint"),
            metadata=metadata_value,
            pressure_loss_inwg=pressure_loss_inwg,
            pressure_loss_provenance=pressure_loss_provenance or {},
        ))

    layer_categories = cad_layer_categories or {}
    for drawing_id, drawing in drawings.items():
        categories = layer_categories.get(drawing_id, {})
        if not isinstance(categories, Mapping):
            raise TypeError("cad_layer_categories values must be mappings.")
        assigned_handles = {
            rel.cad_handle for rel in relationship_sources
            if rel.cad_handle is not None
            and _enum_text(rel.status, "relationship_status") == "resolved"
            and _scoped_cad_entity(rel, drawings) is not None
        }
        for handle, entity in drawing.entities.items():
            kind = _enum_text(entity.kind, "cad_entity.kind")
            category = categories.get(entity.layer)
            if isinstance(category, StrEnum):
                category = category.value
            if isinstance(category, str) and category.casefold() == "damper":
                unsupported.append(ExportUnsupportedEntry(
                    entity_type="damper",
                    entity_id=handle,
                    field_name="persistent_identity",
                    reason="CAD damper has no explicit persistent project relationship.",
                    availability=DataAvailability.IDENTITY_UNAVAILABLE,
                ))
            if kind == "UNSUPPORTED":
                unsupported.append(ExportUnsupportedEntry(
                    entity_type="cad_entity",
                    entity_id=handle,
                    field_name="geometry",
                    reason="CAD importer preserved this entity as unsupported geometry.",
                    availability=DataAvailability.CAD_GEOMETRY_UNAVAILABLE,
                ))
            if handle not in assigned_handles and not (
                isinstance(category, str) and category.casefold() == "damper"
            ):
                unsupported.append(ExportUnsupportedEntry(
                    entity_type="cad_entity",
                    entity_id=handle,
                    field_name="project_assignment",
                    reason="CAD entity has no explicit project relationship or identity mapping.",
                    availability=DataAvailability.METADATA_UNSUPPORTED,
                ))

    cad_source_entities = {
        drawing_id: {
            "drawing_id": drawing.drawing_id,
            "session_id": drawing.session_id,
            "path": drawing.path,
            "version": drawing.version,
            "source_units": drawing.source_units,
            "source_to_m_scale": drawing.source_to_m_scale,
            "target_to_m_scale": drawing.target_to_m_scale,
            "entities": tuple(
                {
                    "handle": entity.handle,
                    "kind": _enum_text(entity.kind, "cad_entity.kind"),
                    "layer": entity.layer,
                    "geometry": tuple(tuple(point) for point in entity.geometry),
                    "source_units": entity.source_units,
                    "bulges": tuple(entity.bulges),
                    "closed": entity.closed,
                    "rotation_deg": entity.rotation_deg,
                }
                for entity in sorted(drawing.entities.values(), key=lambda item: item.handle)
            ),
        }
        for drawing_id, drawing in sorted(drawings.items())
    }
    confirmed_selection_sources = tuple(
        selection.to_dict()
        for selection in sorted(
            selections.values(),
            key=lambda item: item.selection_id if isinstance(item, _ConfirmedSelectionSource) else "",
        )
        if isinstance(selection, _ConfirmedSelectionSource)
    )
    allocations = source_p4.get("airflow_allocations", ())
    if not isinstance(allocations, (list, tuple)):
        raise TypeError("p4_state.airflow_allocations must be an array.")
    for allocation in allocations:
        allocation_id = None
        if isinstance(allocation, Mapping):
            equipment_id = allocation.get("equipment_id")
            allocation_room_id = allocation.get("project_room_id")
            if isinstance(equipment_id, str) and isinstance(allocation_room_id, str):
                allocation_id = f"{equipment_id}:{allocation_room_id}"
        unsupported.append(ExportUnsupportedEntry(
            entity_type="airflow_allocation",
            entity_id=allocation_id,
            field_name="airflow_allocation",
            reason="P4 allocation is preserved in source metadata but is not physical placement.",
        ))
    diffuser_results = source_p4.get("diffuser_results", {})
    if not isinstance(diffuser_results, Mapping):
        raise TypeError("p4_state.diffuser_results must be a mapping.")
    for room_id in diffuser_results:
        unsupported.append(ExportUnsupportedEntry(
            entity_type="diffuser_result",
            entity_id=room_id if isinstance(room_id, str) else None,
            field_name="physical_placement",
            reason="P4 diffuser selection is not evidence of installed terminal placement.",
            availability=DataAvailability.PLACEMENT_NOT_CONFIRMED,
        ))

    return ProjectCadExportSnapshot(
        project_key=resolved_key,
        project_name=resolved_name,
        schema_version=(
            schema_version if schema_version is not None
            else source_metadata.get("schema_version")
        ),
        units=units,
        dependency_status=_dependency_status(unified_dependencies),
        rooms=tuple(room_snapshots),
        equipment=tuple(sorted(
            equipment_snapshots,
            key=lambda item: (item.equipment_role, item.persistent_id or "", item.system_id or ""),
        )),
        relationships=relationship_snapshots,
        terminals=tuple(sorted(
            terminal_snapshots,
            key=lambda item: (
                item.air_terminal_id or "", item.project_room_id, item.terminal_id or "",
                item.network_id or "",
            ),
        )),
        networks=tuple(sorted(network_snapshots, key=lambda item: item.network_id)),
        cad_references=tuple(
            cad_references[key] for key in sorted(cad_references, key=lambda item: (item[0] or "", item[1]))
        ),
        unsupported_items=tuple(sorted(
            unsupported,
            key=lambda item: (
                item.entity_type, item.entity_id or "", item.field_name, item.reason,
            ),
        )),
        metadata={
            **dict(source_metadata),
            "project_identity_candidates": normalized_candidates,
            "project_name_candidates": normalized_names,
            "source_cart": source_cart,
            "source_project_components": source_components,
            "source_p4_state": source_p4,
            "source_confirmed_selections": confirmed_selection_sources,
            "cad_source_entities": cad_source_entities,
        },
    )


__all__ = [
    "CadSpatialGeometryRef",
    "ConfirmedSelectionSummary",
    "DataAvailability",
    "DuctNetworkExportSnapshot",
    "DuctNodeSnapshot",
    "DuctSegmentSnapshot",
    "EquipmentDimensions",
    "EquipmentPlacementSnapshot",
    "ExportReadiness",
    "ExportUnsupportedEntry",
    "ExportValidationCode",
    "ExportValidationFinding",
    "ExportValidationSeverity",
    "NetworkSpatialAvailability",
    "ProjectCadExportRequest",
    "ProjectCadExportResult",
    "ProjectCadExportSnapshot",
    "RelationshipExportSnapshot",
    "RoomExportSnapshot",
    "SpatialPlacement",
    "TerminalPlacementSnapshot",
    "VerifiedCadDrawingContext",
    "VerifiedSpatialPlacement",
    "build_project_cad_export_snapshot",
]
