"""Versioned, JSON-based persistence for Duct DX engineering projects.

Schema ``duct-dx-project`` versions 1-9 store equipment cart inputs, source
system records, UI calculation settings, and room/layout state. Cached
diffuser selections are explicitly stored as calculation snapshots; room
coordinates remain the authoritative editable layout. Unknown fields are
tolerated; unknown fields in the runtime equipment and room records are
preserved, while unknown project/container fields are ignored by the UI.
Non-finite floats use a tagged object so strict JSON remains portable without
losing invalid coordinates.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
from collections.abc import Mapping
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from airflow_utils import normalize_airflow_fields, normalize_airflow_unit
from entity_identity import ensure_indoor_unit_ids, indoor_unit_ids_from_rooms
from integration.project_relationships import (
    ProjectRelationshipRegistry,
    RelationshipContractError,
)
from project_components import normalize_project_components

PROJECT_FORMAT = "duct-dx-project"
PROJECT_SCHEMA_VERSION = 9
NONFINITE_TAG = "$ductdx_nonfinite_float"
PROJECT_UNITS = {
    "room_geometry": "m",
    "airflow": "CFM",
    "thermal_load": "Btu/hr",
    "room_dimension_inputs": "ft",
    "outdoor_temperature": "degC",
}


class ProjectFileError(ValueError):
    """Invalid, unsupported, or unsafe project file."""


_ESP_CART_STATUSES = {
    "VERIFIED_CATALOG_OPERATING_POINT",
    "UNAVAILABLE",
    "SOURCE_NOT_CAPTURED",
    "LEGACY_UNVERIFIED",
}


def _normalize_cart_esp_for_creation(equipment: dict[str, Any], label: str) -> None:
    """Make legacy runtime cart values explicit before writing schema 9."""
    value = equipment.get("esp")
    status = equipment.get("esp_provenance")
    if value is None:
        if status not in (None, "UNAVAILABLE"):
            raise ProjectFileError(
                f"{label}.esp is unavailable but provenance says {status}."
            )
        equipment["esp_provenance"] = "UNAVAILABLE"
        return
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(float(value))
        or value < 0
    ):
        return
    if value == 0:
        if status not in (None, "UNAVAILABLE"):
            raise ProjectFileError(
                f"{label}.esp is zero but provenance says {status}."
            )
        equipment["legacy_esp_inwg"] = 0.0
        equipment["esp"] = None
        equipment["esp_provenance"] = "UNAVAILABLE"
        return
    if status is None:
        equipment["esp_provenance"] = "LEGACY_UNVERIFIED"
    elif status == "UNAVAILABLE":
        raise ProjectFileError(
            f"{label}.esp is present but provenance says UNAVAILABLE."
        )
    elif status not in _ESP_CART_STATUSES:
        raise ProjectFileError(f"{label}.esp_provenance has an unsupported status.")


def _migrate_cart_esp_to_v9(equipment: dict[str, Any], label: str) -> None:
    """Preserve old numbers while refusing to upgrade them to verified data."""
    value = equipment.get("esp")
    status = equipment.get("esp_provenance")
    if value is None:
        if status not in (None, "UNAVAILABLE"):
            raise ProjectFileError(
                f"{label}.esp is unavailable but provenance says {status}."
            )
        equipment["esp_provenance"] = "UNAVAILABLE"
        return
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(float(value))
        or value < 0
    ):
        raise ProjectFileError(f"{label}.esp must be a finite non-negative number or null.")
    if value == 0:
        if status not in (None, "UNAVAILABLE"):
            raise ProjectFileError(
                f"{label}.esp is zero but provenance says {status}."
            )
        equipment["legacy_esp_inwg"] = 0.0
        equipment["esp"] = None
        equipment["esp_provenance"] = "UNAVAILABLE"
        return
    if status is None:
        equipment["esp_provenance"] = "LEGACY_UNVERIFIED"
    elif status == "UNAVAILABLE":
        raise ProjectFileError(
            f"{label}.esp is present but provenance says UNAVAILABLE."
        )
    elif status not in _ESP_CART_STATUSES:
        raise ProjectFileError(f"{label}.esp_provenance has an unsupported status.")


def _encode_special_floats(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        label = "NaN" if math.isnan(value) else (
            "Infinity" if value > 0 else "-Infinity")
        return {NONFINITE_TAG: label}
    if isinstance(value, dict):
        return {str(key): _encode_special_floats(item)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_encode_special_floats(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise ProjectFileError(
        f"Project contains unsupported value type {type(value).__name__}.")


def _decode_special_floats(value: Any) -> Any:
    if isinstance(value, dict):
        if set(value) == {NONFINITE_TAG}:
            labels = {
                "NaN": float("nan"),
                "Infinity": float("inf"),
                "-Infinity": float("-inf"),
            }
            label = value[NONFINITE_TAG]
            if label not in labels:
                raise ProjectFileError(
                    f"Invalid non-finite number marker: {label!r}.")
            return labels[label]
        return {key: _decode_special_floats(item)
                for key, item in value.items()}
    if isinstance(value, list):
        return [_decode_special_floats(item) for item in value]
    return value


def _reject_constant(value: str):
    raise ProjectFileError(
        f"Non-standard JSON numeric constant {value!r} is not permitted.")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProjectFileError(f"Duplicate JSON object key {key!r}.")
        result[key] = value
    return result


def _require_object(value: Any, label: str) -> dict:
    if not isinstance(value, dict):
        raise ProjectFileError(f"{label} must be a JSON object.")
    return value


def _validate_room(room: Any, label: str) -> None:
    if room is None:
        return
    room = _require_object(room, label)
    has_walls = isinstance(room.get("walls"), list)
    has_vertices = isinstance(room.get("vertices"), list)
    if not (has_walls or has_vertices):
        raise ProjectFileError(
            f"{label} must contain a 'walls' or 'vertices' array.")
    origin = room.get("origin", (0.0, 0.0))
    if (not isinstance(origin, (list, tuple)) or len(origin) != 2
            or any(not isinstance(value, (int, float))
                   or isinstance(value, bool)
                   or not math.isfinite(float(value))
                   for value in origin)):
        raise ProjectFileError(
            f"{label}.origin must contain two finite numeric coordinates.")
    next_diffuser_tag_number = room.get("next_diffuser_tag_number", 1)
    if (not isinstance(next_diffuser_tag_number, int)
            or isinstance(next_diffuser_tag_number, bool)
            or next_diffuser_tag_number < 1):
        raise ProjectFileError(
            f"{label}.next_diffuser_tag_number must be a positive integer.")
    height = room.get("height", room.get("height_m"))
    if (not isinstance(height, (int, float)) or isinstance(height, bool)):
        raise ProjectFileError(f"{label} requires a numeric room height.")
    if has_walls:
        for index, wall in enumerate(room["walls"]):
            wall = _require_object(wall, f"{label}.walls[{index}]")
            if not all(isinstance(wall.get(key), (int, float))
                       and not isinstance(wall.get(key), bool)
                       for key in ("length", "angle")):
                raise ProjectFileError(
                    f"{label}.walls[{index}] requires numeric length and angle.")
    if has_vertices:
        for index, point in enumerate(room["vertices"]):
            if (not isinstance(point, (list, tuple)) or len(point) != 2
                    or any(not isinstance(value, (int, float))
                           or isinstance(value, bool) for value in point)):
                raise ProjectFileError(
                    f"{label}.vertices[{index}] must contain two numbers.")
    diffusers = room.get("diffusers", [])
    if not isinstance(diffusers, list):
        raise ProjectFileError(f"{label}.diffusers must be an array.")
    diffuser_ids = set()
    for index, diffuser in enumerate(diffusers):
        diffuser = _require_object(diffuser, f"{label}.diffusers[{index}]")
        if "x_m" not in diffuser or "y_m" not in diffuser:
            raise ProjectFileError(
                f"{label}.diffusers[{index}] requires x_m and y_m.")
        if any(not isinstance(diffuser[key], (int, float))
               or isinstance(diffuser[key], bool) for key in ("x_m", "y_m")):
            raise ProjectFileError(
                f"{label}.diffusers[{index}] coordinates must be numbers.")
        if "tag" in diffuser and not isinstance(diffuser["tag"], str):
            raise ProjectFileError(
                f"{label}.diffusers[{index}].tag must be a string.")
        diffuser_id = diffuser.get("id")
        if diffuser_id is not None:
            if not isinstance(diffuser_id, str) or not diffuser_id:
                raise ProjectFileError(
                    f"{label}.diffusers[{index}].id must be a non-empty string.")
            if diffuser_id in diffuser_ids:
                raise ProjectFileError(
                    f"{label}.diffusers contains duplicate diffuser id "
                    f"{diffuser_id!r}.")
            diffuser_ids.add(diffuser_id)
    indoor_units = room.get("indoor_units", [])
    if not isinstance(indoor_units, list):
        raise ProjectFileError(f"{label}.indoor_units must be an array.")
    indoor_unit_ids = set()
    for index, indoor_unit in enumerate(indoor_units):
        indoor_unit = _require_object(
            indoor_unit, f"{label}.indoor_units[{index}]")
        if "x_m" not in indoor_unit or "y_m" not in indoor_unit:
            raise ProjectFileError(
                f"{label}.indoor_units[{index}] requires x_m and y_m.")
        if any(not isinstance(indoor_unit[key], (int, float))
               or isinstance(indoor_unit[key], bool)
               for key in ("x_m", "y_m")):
            raise ProjectFileError(
                f"{label}.indoor_units[{index}] coordinates must be numbers.")
        indoor_unit_id = indoor_unit.get("indoor_unit_id", indoor_unit.get("id"))
        if not isinstance(indoor_unit_id, str) or not indoor_unit_id.strip():
            raise ProjectFileError(
                f"{label}.indoor_units[{index}].indoor_unit_id must be a non-empty string.")
        if indoor_unit_id in indoor_unit_ids:
            raise ProjectFileError(
                f"{label}.indoor_units contains duplicate indoor unit id "
                f"{indoor_unit_id!r}.")
        indoor_unit_ids.add(indoor_unit_id)
    stale = room.get("layout_stale", False)
    if not isinstance(stale, bool):
        raise ProjectFileError(f"{label}.layout_stale must be a boolean.")
    errors = room.get("layout_validation_errors", [])
    if (not isinstance(errors, list)
            or any(not isinstance(error, str) for error in errors)):
        raise ProjectFileError(
            f"{label}.layout_validation_errors must be an array of strings.")


def _system_reference(system: Mapping[str, Any], label: str) -> str:
    """Return the persisted identifier used by a system record."""
    value = system.get("system_id", system.get("name"))
    if not isinstance(value, str) or not value.strip():
        raise ProjectFileError(
            f"{label} must contain a non-empty system_id or name.")
    return value.strip()


def _validate_system_references(
        document: Mapping[str, Any], systems: list[dict], cart: list[dict]) -> None:
    """Reject records that point at an undeclared or different system."""
    declared = {}
    for index, system in enumerate(systems):
        identifier = _system_reference(system, f"systems[{index}]")
        if identifier in declared:
            raise ProjectFileError(f"Duplicate system reference {identifier!r}.")
        declared[identifier] = index
    engineering_data = document.get("engineering_data")
    registry = (
        engineering_data.get("unified_room_registry")
        if isinstance(engineering_data, dict) else None
    )
    if declared and isinstance(registry, dict):
        registry_rooms = registry.get("rooms", [])
        if not isinstance(registry_rooms, list):
            raise ProjectFileError(
                "engineering_data.unified_room_registry.rooms must be an array.")
        for index, room in enumerate(registry_rooms):
            system_id = room.get("system_id") if isinstance(room, dict) else None
            if not isinstance(system_id, str) or not system_id.strip():
                raise ProjectFileError(
                    f"unified_room_registry.rooms[{index}].system_id is required.")
            if system_id.strip() not in declared:
                raise ProjectFileError(
                    f"unified_room_registry.rooms[{index}].system_id "
                    f"{system_id!r} is not declared in systems.")
    if not declared:
        return

    for index, record in enumerate(cart):
        system_name = record["system_name"].strip()
        if system_name not in declared:
            raise ProjectFileError(
                f"cart[{index}].system_name {system_name!r} is not declared in systems.")
        equipment_system = record["equipment"].get("system_id")
        if equipment_system is not None and str(equipment_system).strip() != system_name:
            raise ProjectFileError(
                f"cart[{index}].equipment.system_id does not match its system_name.")
        room = record.get("room")
        room_system = room.get("system_id") if isinstance(room, dict) else None
        if room_system is not None and str(room_system).strip() != system_name:
            raise ProjectFileError(
                f"cart[{index}].room.system_id does not match its system_name.")

    engineering_data = document.get("engineering_data")
    room_engineering = (
        engineering_data.get("room_engineering")
        if isinstance(engineering_data, dict) else None
    )
    if isinstance(room_engineering, dict):
        for index, room in enumerate(room_engineering.get("rooms", [])):
            room_system = room.get("system_id") if isinstance(room, dict) else None
            if not isinstance(room_system, str) or not room_system.strip():
                raise ProjectFileError(
                    f"engineering_data.room_engineering.rooms[{index}].system_id "
                    "must be a non-empty declared system.")
            if room_system.strip() not in declared:
                raise ProjectFileError(
                    f"engineering_data.room_engineering.rooms[{index}].system_id "
                    f"{room_system!r} is not declared in systems.")

    for index, selection in enumerate(document.get("selections") or []):
        selection_system = selection.get("system_id") if isinstance(selection, dict) else None
        if selection_system is not None and str(selection_system).strip() not in declared:
            raise ProjectFileError(
                f"selections[{index}].system_id {selection_system!r} is not declared in systems.")


def validate_project_document(document: Any) -> dict:
    """Validate required project structure and return a detached copy.

    Unknown optional fields are accepted. Runtime equipment and room objects
    retain their own additional fields; unknown container fields are ignored
    by the application.
    """
    document = _require_object(document, "Project document")
    if document.get("format") != PROJECT_FORMAT:
        raise ProjectFileError(
            f"Unsupported project format {document.get('format')!r}.")
    version = document.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise ProjectFileError("schema_version must be an integer.")
    if version > PROJECT_SCHEMA_VERSION:
        raise ProjectFileError(
            f"Project schema version {version} is newer than supported "
            f"version {PROJECT_SCHEMA_VERSION}.")
    if version < 1:
        raise ProjectFileError(f"Unsupported project schema version {version}.")

    metadata = _require_object(document.get("metadata"), "metadata")
    if not isinstance(metadata.get("project_name"), str):
        raise ProjectFileError("metadata.project_name must be a string.")
    if not isinstance(metadata.get("saved_at_utc"), str):
        raise ProjectFileError("metadata.saved_at_utc must be a string.")
    if document.get("units") != PROJECT_UNITS:
        raise ProjectFileError(
            "Project units are missing or incompatible with schema version 1.")
    settings = _require_object(document.get("settings"), "settings")
    required_settings = {
        "diffuser_application": str,
        "diffuser_type": str,
        "diffuser_max_nc": (int, float),
        "diffuser_max_dp_inwg": (int, float),
        "energy_hours_per_year": int,
        "energy_tariff": str,
        "energy_currency": str,
        "diffuser_room_width_ft": (int, float),
        "diffuser_room_length_ft": (int, float),
        "diffuser_ceiling_height_ft": (int, float),
    }
    for key, expected in required_settings.items():
        value = settings.get(key)
        if (not isinstance(value, expected)
                or isinstance(value, bool) and expected != str):
            raise ProjectFileError(f"settings.{key} has an invalid or missing value.")
    for key in ("diffuser_max_nc", "diffuser_max_dp_inwg",
                "diffuser_room_width_ft", "diffuser_room_length_ft",
                "diffuser_ceiling_height_ft"):
        if not math.isfinite(float(settings[key])):
            raise ProjectFileError(f"settings.{key} must be finite.")
    if (settings["diffuser_max_nc"] < 0
            or settings["diffuser_max_nc"] > 60
            or settings["diffuser_max_dp_inwg"] < 0.01
            or settings["diffuser_max_dp_inwg"] > 1.0):
        raise ProjectFileError("Diffuser selection limits are outside valid ranges.")
    if not 100 <= settings["energy_hours_per_year"] <= 8760:
        raise ProjectFileError(
            "settings.energy_hours_per_year must be between 100 and 8760.")
    for key in ("diffuser_room_width_ft", "diffuser_room_length_ft"):
        if not 1 <= settings[key] <= 500:
            raise ProjectFileError(f"settings.{key} must be between 1 and 500 ft.")
    if not 6 <= settings["diffuser_ceiling_height_ft"] <= 40:
        raise ProjectFileError(
            "settings.diffuser_ceiling_height_ft must be between 6 and 40 ft.")
    cart = document.get("cart")
    if not isinstance(cart, list):
        raise ProjectFileError("cart must be an array.")
    seen_names = set()
    for index, record in enumerate(cart):
        record = _require_object(record, f"cart[{index}]")
        name = record.get("system_name")
        if not isinstance(name, str) or not name.strip():
            raise ProjectFileError(
                f"cart[{index}].system_name must be a non-empty string.")
        if name in seen_names:
            raise ProjectFileError(f"Duplicate cart system {name!r}.")
        seen_names.add(name)
        equipment = _require_object(
            record.get("equipment"), f"cart[{index}].equipment")
        required_equipment = {
            "model": str,
            "catalog": str,
            "class_kbtu": (int, float),
            "total_btu": (int, float),
            "sensible_btu": (int, float),
            "cfm": (int, float),
            "esp": (int, float, type(None)),
            "outdoor": (int, float),
            "fan": str,
            "status": str,
        }
        for key, expected in required_equipment.items():
            value = equipment.get(key)
            if (not isinstance(value, expected)
                    or isinstance(value, bool) and expected != str):
                raise ProjectFileError(
                    f"cart[{index}].equipment.{key} has an invalid or missing value.")
            if isinstance(value, (int, float)) and not math.isfinite(value):
                raise ProjectFileError(
                    f"cart[{index}].equipment.{key} must be finite.")
        if version >= 9:
            esp = equipment["esp"]
            esp_status = equipment.get("esp_provenance")
            if esp_status not in _ESP_CART_STATUSES:
                raise ProjectFileError(
                    f"cart[{index}].equipment.esp_provenance is missing or unsupported.")
            if esp is None:
                if esp_status != "UNAVAILABLE":
                    raise ProjectFileError(
                        f"cart[{index}].equipment.esp is unavailable but provenance says {esp_status}.")
            elif esp <= 0:
                raise ProjectFileError(
                    f"cart[{index}].equipment.esp must be positive or null.")
            elif esp_status == "UNAVAILABLE":
                raise ProjectFileError(
                    f"cart[{index}].equipment.esp is present but provenance says UNAVAILABLE.")
            if esp_status == "VERIFIED_CATALOG_OPERATING_POINT":
                evidence = equipment.get("available_esp_provenance")
                if (
                    esp is None
                    or not isinstance(evidence, Mapping)
                    or evidence.get("status") != "VERIFIED_CATALOG_OPERATING_POINT"
                    or not isinstance(evidence.get("value_inwg"), (int, float))
                    or isinstance(evidence.get("value_inwg"), bool)
                    or not math.isfinite(float(evidence["value_inwg"]))
                    or not math.isclose(
                        float(evidence["value_inwg"]),
                        float(esp),
                        rel_tol=0.0,
                        abs_tol=1e-9,
                    )
                    or not isinstance(evidence.get("airflow_cfm"), (int, float))
                    or isinstance(evidence.get("airflow_cfm"), bool)
                    or not math.isfinite(float(evidence["airflow_cfm"]))
                    or float(evidence["airflow_cfm"]) <= 0
                    or not all(
                        isinstance(evidence.get(key), str)
                        and evidence[key].strip()
                        for key in ("catalog_id", "catalog_version", "catalog_sha256")
                    )
                ):
                    raise ProjectFileError(
                        f"cart[{index}].equipment.esp verified provenance is missing or inconsistent.")
            elif isinstance(equipment.get("available_esp_provenance"), Mapping):
                if equipment["available_esp_provenance"].get("status") == (
                    "VERIFIED_CATALOG_OPERATING_POINT"
                ):
                    raise ProjectFileError(
                        f"cart[{index}].equipment.esp conflicts with verified ESP provenance.")
        if "esp_provenance" in equipment and not isinstance(
            equipment["esp_provenance"], str
        ):
            raise ProjectFileError(
                f"cart[{index}].equipment.esp_provenance must be a string.")
        optional_airflow_numbers = (
            "required_cfm", "design_cfm", "available_unit_cfm",
            "equipment_airflow_cfm", "room_required_airflow_cfm",
            "room_design_airflow_cfm", "diffuser_design_airflow_cfm",
            "airflow_esp_inwg", "requested_esp_inwg",
            "legacy_esp_inwg",
        )
        for key in optional_airflow_numbers:
            value = equipment.get(key)
            if value is not None and (
                    not isinstance(value, (int, float))
                    or isinstance(value, bool)
                    or not math.isfinite(value)):
                raise ProjectFileError(
                    f"cart[{index}].equipment.{key} must be a finite number or null.")
        for key in ("available_unit_cfm_status", "airflow_source",
                    "airflow_provenance"):
            if key in equipment and not isinstance(equipment[key], str):
                raise ProjectFileError(
                    f"cart[{index}].equipment.{key} must be a string.")
        if "selection_confirmed" in equipment and not isinstance(
                equipment["selection_confirmed"], bool):
            raise ProjectFileError(
                f"cart[{index}].equipment.selection_confirmed must be a boolean.")
        if equipment.get("airflow_unit") is not None:
            try:
                normalize_airflow_unit(equipment["airflow_unit"])
            except ValueError as exc:
                raise ProjectFileError(
                    f"cart[{index}].equipment.airflow_unit is invalid: {exc}") from exc
        alloc_records = equipment.get("room_allocation_records")
        if alloc_records is not None:
            if not isinstance(alloc_records, list):
                raise ProjectFileError(
                    f"cart[{index}].equipment.room_allocation_records must be an array.")
            from integration.airflow_allocation import AirflowAllocationRecord
            for rec_idx, rec_payload in enumerate(alloc_records):
                try:
                    AirflowAllocationRecord.from_dict(rec_payload)
                except ValueError as exc:
                    raise ProjectFileError(
                        f"cart[{index}].equipment.room_allocation_records[{rec_idx}] is invalid: {exc}"
                    ) from exc
        served_systems = equipment.get("equipment_served_systems")
        if served_systems is not None:
            if (not isinstance(served_systems, list)
                    or any(not isinstance(room_id, str) or not room_id.strip()
                           for room_id in served_systems)):
                raise ProjectFileError(
                    f"cart[{index}].equipment.equipment_served_systems must be a list of non-empty strings.")
        allocations = equipment.get("room_airflow_allocations")
        if allocations is not None:
            if not isinstance(allocations, dict):
                raise ProjectFileError(
                    f"cart[{index}].equipment.room_airflow_allocations must be an object.")
            for room_id, value in allocations.items():
                if (not isinstance(room_id, str) or not room_id.strip()
                        or not isinstance(value, (int, float))
                        or isinstance(value, bool) or not math.isfinite(float(value))
                        or float(value) <= 0):
                    raise ProjectFileError(
                        f"cart[{index}].equipment.room_airflow_allocations contains an invalid entry.")
        if "room" not in record or "diffuser_selection_snapshot" not in record:
            raise ProjectFileError(
                f"cart[{index}] requires room and diffuser_selection_snapshot fields.")
        room = record.get("room")
        _validate_room(room, f"cart[{index}].room")
        snapshot = record.get("diffuser_selection_snapshot")
        if snapshot is not None:
            _require_object(
                snapshot, f"cart[{index}].diffuser_selection_snapshot")
        layout = _require_object(record.get("layout"), f"cart[{index}].layout")
        if layout.get("state") not in {
                "not_present", "valid", "stale", "invalid"}:
            raise ProjectFileError(
                f"cart[{index}].layout.state is unsupported.")
        errors = layout.get("validation_errors", [])
        if (not isinstance(errors, list)
                or any(not isinstance(error, str) for error in errors)):
            raise ProjectFileError(
                f"cart[{index}].layout.validation_errors must be an array of strings.")
    room_payloads = [
        record.get("room") for record in cart
        if isinstance(record.get("room"), dict)
    ]
    all_indoor_unit_ids = [
        str(item.get("indoor_unit_id", item.get("id")))
        for room in room_payloads
        for item in room.get("indoor_units", [])
        if isinstance(item, dict)
        and (item.get("indoor_unit_id") is not None or item.get("id") is not None)
    ]
    if len(all_indoor_unit_ids) != len(set(all_indoor_unit_ids)):
        raise ProjectFileError("Indoor Unit IDs must be unique across the project.")
    systems = document.get("systems")
    if not isinstance(systems, list) or any(
            not isinstance(system, dict) for system in systems):
        raise ProjectFileError("systems must be an array of objects.")
    _validate_system_references(document, systems, cart)
    engineering_data = document.get("engineering_data")
    if engineering_data is not None:
        engineering_data = _require_object(engineering_data, "engineering_data")
        if "unified_dependencies" in engineering_data:
            from integration.dependency_invalidation import validate_dependency_graph
            try:
                validate_dependency_graph(engineering_data["unified_dependencies"])
            except (TypeError, ValueError) as exc:
                raise ProjectFileError(
                    f"engineering_data.unified_dependencies is invalid: {exc}") from exc
        if "duct_design" in engineering_data:
            duct_design = _require_object(
                engineering_data["duct_design"], "engineering_data.duct_design")
            if not isinstance(duct_design.get("input_json"), str):
                raise ProjectFileError(
                    "engineering_data.duct_design.input_json must be a string.")
            snapshot = duct_design.get("result_snapshot")
            if snapshot is not None:
                _require_object(snapshot, "engineering_data.duct_design.result_snapshot")
        if "cad" in engineering_data:
            _require_object(engineering_data["cad"], "engineering_data.cad")
        if "project_components" in engineering_data:
            try:
                rooms = [
                    record.get("room") for record in cart
                    if isinstance(record.get("room"), dict)
                ]
                indoor_ids, declared = indoor_unit_ids_from_rooms(rooms)
                for record in cart:
                    iu_id = record["equipment"].get("indoor_unit_id")
                    if isinstance(iu_id, str) and iu_id.strip():
                        indoor_ids.add(iu_id.strip())
                        declared = True
                normalize_project_components(
                    engineering_data["project_components"],
                    indoor_ids,
                    validate_indoor_references=declared,
                )
            except (TypeError, ValueError, KeyError) as exc:
                raise ProjectFileError(
                    f"engineering_data.project_components is invalid: {exc}") from exc
        if "room_engineering" in engineering_data:
            room_engineering = _require_object(
                engineering_data["room_engineering"],
                "engineering_data.room_engineering")
            if room_engineering.get("contract") != "room-engineering/v1":
                raise ProjectFileError(
                    "engineering_data.room_engineering.contract is unsupported.")
            if not isinstance(room_engineering.get("rooms"), list):
                raise ProjectFileError(
                    "engineering_data.room_engineering.rooms must be an array.")
            if not isinstance(room_engineering.get("validation_messages", []), list):
                raise ProjectFileError(
                    "engineering_data.room_engineering.validation_messages must be an array.")
        registry = engineering_data.get("unified_room_registry")
        if registry is not None:
            registry = _require_object(registry, "engineering_data.unified_room_registry")
            if registry.get("contract") != "project-room-registry/v1":
                raise ProjectFileError("engineering_data.unified_room_registry.contract is unsupported.")
            rooms = registry.get("rooms")
            if not isinstance(rooms, list):
                raise ProjectFileError("engineering_data.unified_room_registry.rooms must be an array.")
            seen_room_ids = set()
            from room_engineering.matching import is_valid_english_name
            for index, room in enumerate(rooms):
                room = _require_object(room, f"unified_room_registry.rooms[{index}]")
                room_id = room.get("project_room_id")
                system_id = room.get("system_id")
                name = room.get("name")
                if not isinstance(room_id, str) or not room_id.strip() or room_id in seen_room_ids:
                    raise ProjectFileError("unified room registry IDs must be unique non-empty strings.")
                seen_room_ids.add(room_id)
                if not isinstance(system_id, str) or not system_id.strip():
                    raise ProjectFileError(f"unified_room_registry.rooms[{index}].system_id is required.")
                if not isinstance(name, str) or not is_valid_english_name(name):
                    raise ProjectFileError(f"unified_room_registry.rooms[{index}] has INVALID_NAME; an English room name is required.")
                relationship = room.get("relationship", {})
                if not isinstance(relationship, dict):
                    raise ProjectFileError(f"unified_room_registry.rooms[{index}].relationship must be an object.")
                if "unified_dependencies" in relationship:
                    from integration.dependency_invalidation import (
                        fingerprint, validate_dependency_graph,
                    )
                    try:
                        graph = validate_dependency_graph(
                            relationship["unified_dependencies"])
                    except (TypeError, ValueError) as exc:
                        raise ProjectFileError(
                            f"unified_room_registry.rooms[{index}].relationship."
                            f"unified_dependencies is invalid: {exc}") from exc
                    geometry = graph["geometry"]
                    if geometry["status"] == "CURRENT":
                        geometry_revision = room.get("geometry_revision", 0)
                        if geometry["revision"] != geometry_revision:
                            raise ProjectFileError(
                                f"unified_room_registry.rooms[{index}] geometry "
                                "dependency revision does not match its canonical "
                                "geometry revision.")
                        geometry_value = {
                            "project_room_id": room_id,
                            "system_id": system_id,
                            "exterior_polygon_m": room.get("exterior_polygon_m"),
                            "interior_holes_m": room.get("interior_holes_m", ()),
                        }
                        expected_fingerprint = fingerprint(geometry_value)
                        if (geometry["input_fingerprint"] is not None
                                and geometry["input_fingerprint"]
                                != expected_fingerprint):
                            raise ProjectFileError(
                                f"unified_room_registry.rooms[{index}] geometry "
                                "dependency fingerprint does not match its "
                                "canonical geometry.")
        relationships = engineering_data.get("project_relationships")
        if relationships is not None:
            try:
                ProjectRelationshipRegistry.from_dict(relationships)
            except (RelationshipContractError, TypeError, ValueError) as exc:
                raise ProjectFileError(
                    f"engineering_data.project_relationships is invalid: {exc}") from exc
        if "p4_state" in engineering_data:
            _validate_p4_state(
                engineering_data["p4_state"],
                systems=systems,
                relationships=relationships,
            )
    selection_inputs = _require_object(
        document.get("selection_inputs"), "selection_inputs")
    text_inputs = (
        "total_btu", "sensible_btu", "cfm", "heating_btu", "esp",
        "max_sound", "ceiling_void_mm", "ceiling_allowance_mm",
        "drain_run_m", "catalog_family", "phase", "outdoor_temperature",
        "fan_speed",
    )
    if any(not isinstance(selection_inputs.get(key), str)
           for key in text_inputs):
        raise ProjectFileError(
            "selection_inputs must contain all required text values.")
    if version >= 9 and (
        not isinstance(selection_inputs.get("esp_source"), str)
        or selection_inputs.get("esp_source_kind") not in {
            "HAP_IMPORT", "USER_ENTERED", "PRELIMINARY", "MISSING"
        }
    ):
        raise ProjectFileError(
            "selection_inputs ESP source and source kind are missing or invalid.")
    if not isinstance(selection_inputs.get("ceiling_enforce"), bool):
        raise ProjectFileError(
            "selection_inputs.ceiling_enforce must be a boolean.")
    validation_status = selection_inputs.get("validation_status", "VALID")
    if validation_status not in {
            "VALID", "VALID_WITH_WARNINGS", "INVALID",
            "MANUALLY_OVERRIDDEN"}:
        raise ProjectFileError(
            "selection_inputs.validation_status is unsupported.")
    for key in ("validation_warnings", "validation_critical_errors"):
        issues = selection_inputs.get(key, [])
        if (not isinstance(issues, list)
                or any(not isinstance(issue, str) for issue in issues)):
            raise ProjectFileError(
                f"selection_inputs.{key} must be an array of strings.")
    override_reason = selection_inputs.get("validation_override_reason")
    if (override_reason is not None
            and not isinstance(override_reason, str)):
        raise ProjectFileError(
            "selection_inputs.validation_override_reason must be a string or null.")
    for key in ("capacity_margin_percent", "airflow_margin_percent",
                "sensible_margin_percent", "floor_area_ft2"):
        value = selection_inputs.get(key)
        if (not isinstance(value, (int, float)) or isinstance(value, bool)
                or not math.isfinite(value)):
            raise ProjectFileError(
                f"selection_inputs.{key} must be a finite number.")
    for key in ("capacity_margin_percent", "airflow_margin_percent",
                "sensible_margin_percent"):
        if not 0 <= selection_inputs[key] <= 50:
            raise ProjectFileError(
                f"selection_inputs.{key} must be between 0 and 50.")
    if selection_inputs["floor_area_ft2"] < 0:
        raise ProjectFileError(
            "selection_inputs.floor_area_ft2 cannot be negative.")
    selections = document.get("selections")
    if selections is not None:
        if not isinstance(selections, list):
            raise ProjectFileError("selections must be an array of objects.")
        from equipment_selection.persistence import selection_from_dict

        for index, payload in enumerate(selections):
            try:
                selection_from_dict(payload)
            except (TypeError, ValueError) as exc:
                raise ProjectFileError(
                    f"selections[{index}] is not a valid confirmed selection: {exc}"
                ) from exc
    return deepcopy(document)


def create_project_document(
        cart: Mapping[str, Mapping[str, Any]], settings: Mapping[str, Any],
        systems: list[dict] | None = None, project_name: str = "Untitled",
        selection_inputs: Mapping[str, Any] | None = None,
        engineering_data: Mapping[str, Any] | None = None,
        selections: list[Any] | None = None) -> dict:
    """Build the versioned document from runtime cart and settings values."""
    records = []
    for name, item_value in cart.items():
        item = normalize_airflow_fields(dict(item_value))
        _normalize_cart_esp_for_creation(
            item, f"cart[{name!r}].equipment"
        )
        room = item.pop("cad_room_data", None)
        snapshot = item.pop("diffuser_selection", None)
        if room is not None:
            room = ensure_indoor_unit_ids(deepcopy(room))
        stale = bool((room or {}).get("layout_stale", False))
        errors = list((room or {}).get("layout_validation_errors", []) or [])
        diffusers = (room or {}).get("diffusers", []) or []
        state = ("invalid" if errors else "stale" if stale else
                 "valid" if diffusers else "not_present")
        records.append({
            "system_name": str(name),
            "equipment": item,
            "room": room,
            "diffuser_selection_snapshot": (
                deepcopy(snapshot) if snapshot is not None else None),
            "layout": {"state": state, "validation_errors": errors},
        })
    document = {
        "format": PROJECT_FORMAT,
        "schema_version": PROJECT_SCHEMA_VERSION,
        "units": deepcopy(PROJECT_UNITS),
        "metadata": {
            "project_name": str(project_name),
            "saved_at_utc": datetime.now(timezone.utc).isoformat(),
        },
        "settings": deepcopy(dict(settings)),
        "systems": deepcopy(systems or []),
        "selection_inputs": deepcopy(dict(selection_inputs or {
            "total_btu": "",
            "sensible_btu": "",
            "cfm": "",
            "heating_btu": "",
            "esp": "0",
            "esp_source": "",
            "esp_source_kind": "MISSING",
            "max_sound": "0",
            "ceiling_void_mm": "0",
            "ceiling_allowance_mm": "100",
            "drain_run_m": "0",
            "catalog_family": "All Catalogs",
            "phase": "Any",
            "outdoor_temperature": "43",
            "fan_speed": "High",
            "ceiling_enforce": False,
            "capacity_margin_percent": 10.0,
            "airflow_margin_percent": 10.0,
            "sensible_margin_percent": 10.0,
            "floor_area_ft2": 0.0,
            "validation_status": "VALID",
            "validation_warnings": [],
            "validation_critical_errors": [],
            "validation_override_reason": None,
        })),
        "cart": records,
    }
    document["selection_inputs"].setdefault("esp_source", "")
    document["selection_inputs"].setdefault("esp_source_kind", "MISSING")
    if engineering_data is not None:
        data = deepcopy(dict(engineering_data))
        data.setdefault("unified_room_registry", {
            "contract": "project-room-registry/v1", "rooms": []})
        document["engineering_data"] = data
    if selections is not None:
        document["selections"] = [
            selection.to_dict() if hasattr(selection, "to_dict") else deepcopy(selection)
            for selection in selections
        ]
    return validate_project_document(document)


def restore_engineering_data(document: Mapping[str, Any]) -> dict:
    """Return validated, detached engineering state; legacy projects return empty state."""
    validated = validate_project_document(document)
    return deepcopy(validated.get("engineering_data", {}))


def restore_dependency_state(document: Mapping[str, Any]) -> dict:
    """Restore the existing project graph, defaulting only for legacy files."""
    from integration.dependency_invalidation import (
        default_dependency_graph, validate_dependency_graph,
    )
    data = restore_engineering_data(document)
    if "unified_dependencies" not in data:
        return default_dependency_graph()
    return validate_dependency_graph(data["unified_dependencies"])


def restore_selections(document: Mapping[str, Any]) -> list:
    """Return the confirmed equipment selections saved in a project.

    Projects written before schema version 7 have no ``selections`` key and
    simply return an empty list, so opening an older project never fails.
    """
    validated = validate_project_document(document)
    from equipment_selection.persistence import selection_from_dict

    return [
        selection_from_dict(payload)
        for payload in validated.get("selections", []) or []
    ]


def restore_room_engineering(document: Mapping[str, Any]) -> dict:
    """Return the persisted Phase 2 room contract, or an empty result for legacy files."""
    return deepcopy(restore_engineering_data(document).get("room_engineering") or {})


def restore_room_registry(document: Mapping[str, Any]) -> dict:
    """Return the persisted unified room registry, or an empty registry for legacy files."""
    return deepcopy(restore_engineering_data(document).get("unified_room_registry") or {
        "contract": "project-room-registry/v1", "rooms": []})


def restore_project_components(document: Mapping[str, Any]) -> dict:
    """Return validated project-level components; old projects return an empty set."""
    raw = restore_engineering_data(document).get("project_components") or {}
    try:
        return normalize_project_components(raw)
    except (TypeError, ValueError, KeyError) as exc:
        raise ProjectFileError(f"Invalid project components: {exc}") from exc


def restore_project_relationships(document: Mapping[str, Any]) -> ProjectRelationshipRegistry:
    """Restore canonical relationships, or an empty registry for legacy files."""
    raw = restore_engineering_data(document).get("project_relationships")
    if raw is None:
        return ProjectRelationshipRegistry.empty()
    try:
        return ProjectRelationshipRegistry.from_dict(raw)
    except (RelationshipContractError, TypeError, ValueError) as exc:
        raise ProjectFileError(f"Invalid project relationships: {exc}") from exc


def _validate_p4_state(
        raw: Any,
        *,
        systems: list[dict] | None = None,
        relationships: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate persisted P4 allocations, return terminals, diffuser results, and networks."""
    from duct_design.orchestrator import (
        fan_boundary_from_mapping,
        network_from_mapping,
    )
    from integration.airflow_allocation import AirflowAllocationRecord
    from integration.dependency_invalidation import DEPENDENCY_STATUSES
    from integration.duct_network_integration import (
        DuctNetworkIntegrationError,
        ReturnAirTerminalRecord,
    )

    state = _require_object(raw, "engineering_data.p4_state")
    allowed_keys = {
        "airflow_allocations", "return_terminals", "diffuser_results", "networks", "system_results",
    }
    unknown = set(state) - allowed_keys
    if unknown:
        raise ProjectFileError(
            f"engineering_data.p4_state contains unsupported section(s): {sorted(unknown)!r}.")

    declared_systems = {
        _system_reference(sys_item, f"systems[{idx}]")
        for idx, sys_item in enumerate(systems or ())
    }

    allocations = state.get("airflow_allocations", [])
    if not isinstance(allocations, list):
        raise ProjectFileError("p4_state.airflow_allocations must be an array.")
    seen_allocs: set[tuple[str, str]] = set()
    for index, payload in enumerate(allocations):
        try:
            rec = AirflowAllocationRecord.from_dict(payload)
        except ValueError as exc:
            raise ProjectFileError(
                f"p4_state.airflow_allocations[{index}] is invalid: {exc}") from exc
        pair = (rec.equipment_id, rec.project_room_id)
        if pair in seen_allocs:
            raise ProjectFileError(
                f"p4_state.airflow_allocations contains duplicate entry for {pair!r}.")
        seen_allocs.add(pair)
        if declared_systems and rec.system_id and rec.system_id not in declared_systems:
            raise ProjectFileError(
                f"p4_state.airflow_allocations[{index}].system_id {rec.system_id!r} is not declared in systems.")

    returns = state.get("return_terminals", [])
    if not isinstance(returns, list):
        raise ProjectFileError("p4_state.return_terminals must be an array.")
    seen_grilles: set[str] = set()
    for index, payload in enumerate(returns):
        try:
            rec = ReturnAirTerminalRecord.from_dict(payload)
        except DuctNetworkIntegrationError as exc:
            raise ProjectFileError(
                f"p4_state.return_terminals[{index}] is invalid: {exc}") from exc
        if rec.return_grille_id in seen_grilles:
            raise ProjectFileError(
                f"p4_state.return_terminals contains duplicate return_grille_id {rec.return_grille_id!r}.")
        seen_grilles.add(rec.return_grille_id)
        if declared_systems and rec.system_id not in declared_systems:
            raise ProjectFileError(
                f"p4_state.return_terminals[{index}].system_id {rec.system_id!r} is not declared in systems.")

    diff_results = state.get("diffuser_results", {})
    if not isinstance(diff_results, dict):
        raise ProjectFileError("p4_state.diffuser_results must be an object.")
    for room_id, result in diff_results.items():
        if not isinstance(room_id, str) or not room_id.strip():
            raise ProjectFileError("p4_state.diffuser_results keys must be non-empty room IDs.")
        obj = _require_object(result, f"p4_state.diffuser_results[{room_id!r}]")
        if obj.get("project_room_id") != room_id:
            raise ProjectFileError(
                f"p4_state.diffuser_results[{room_id!r}].project_room_id mismatch.")
        status = obj.get("dependency_status", "CURRENT")
        if status not in DEPENDENCY_STATUSES:
            raise ProjectFileError(
                f"p4_state.diffuser_results[{room_id!r}] has invalid dependency_status {status!r}.")
        if declared_systems and obj.get("system_id") and obj["system_id"] not in declared_systems:
            raise ProjectFileError(
                f"p4_state.diffuser_results[{room_id!r}].system_id {obj['system_id']!r} is not declared in systems.")

    networks = state.get("networks", {})
    if not isinstance(networks, dict):
        raise ProjectFileError("p4_state.networks must be an object.")
    parsed_networks = {}
    for net_id, entry in networks.items():
        if not isinstance(net_id, str) or not net_id.strip():
            raise ProjectFileError("p4_state.networks keys must be non-empty network IDs.")
        obj = _require_object(entry, f"p4_state.networks[{net_id!r}]")
        sys_id = obj.get("system_id")
        if not isinstance(sys_id, str) or not sys_id.strip():
            raise ProjectFileError(f"p4_state.networks[{net_id!r}].system_id is required.")
        if declared_systems and sys_id.strip() not in declared_systems:
            raise ProjectFileError(
                f"p4_state.networks[{net_id!r}].system_id {sys_id!r} is not declared in systems.")
        net_payload = _require_object(obj.get("network"), f"p4_state.networks[{net_id!r}].network")
        try:
            net_obj = network_from_mapping(net_payload)
        except ValueError as exc:
            raise ProjectFileError(
                f"p4_state.networks[{net_id!r}].network is invalid: {exc}") from exc
        if net_obj.network_id != net_id:
            raise ProjectFileError(
                f"p4_state.networks[{net_id!r}].network.network_id mismatch.")
        parsed_networks[net_id] = net_obj
        snap = obj.get("result_snapshot")
        if snap is not None:
            snap_obj = _require_object(snap, f"p4_state.networks[{net_id!r}].result_snapshot")
            status = snap_obj.get("dependency_status", "CURRENT")
            if status not in DEPENDENCY_STATUSES:
                raise ProjectFileError(
                    f"p4_state.networks[{net_id!r}].result_snapshot has invalid dependency_status {status!r}.")
            for fp_key in ("input_fingerprint", "result_fingerprint"):
                fp_val = snap_obj.get(fp_key)
                if not isinstance(fp_val, str) or not fp_val.strip():
                    raise ProjectFileError(
                        f"p4_state.networks[{net_id!r}].result_snapshot.{fp_key} is required.")
            if status == "CURRENT":
                provenance = snap_obj.get("provenance")
                calculation_inputs = (
                    provenance.get("calculation_inputs")
                    if isinstance(provenance, Mapping) else None
                )
                if not isinstance(calculation_inputs, Mapping):
                    raise ProjectFileError(
                        f"p4_state.networks[{net_id!r}] has no reproducible calculation inputs.")
                boundary_data = calculation_inputs.get("fan_boundary")
                if (
                    not isinstance(boundary_data, Mapping)
                    or "air_density_kg_m3" not in boundary_data
                ):
                    raise ProjectFileError(
                        f"p4_state.networks[{net_id!r}] requires explicit fan-boundary air density.")
                try:
                    boundary_model = fan_boundary_from_mapping(boundary_data)
                except (TypeError, ValueError) as exc:
                    raise ProjectFileError(
                        f"p4_state.networks[{net_id!r}] has invalid fan-boundary inputs: {exc}"
                    ) from exc
                boundary_density = boundary_model.air_density_kg_m3
                if (
                    isinstance(boundary_density, bool)
                    or not isinstance(boundary_density, (int, float))
                    or not math.isfinite(float(boundary_density))
                    or float(boundary_density) <= 0
                ):
                    raise ProjectFileError(
                        f"p4_state.networks[{net_id!r}] fan-boundary density must be finite and positive.")
                fitting_rows = calculation_inputs.get("fittings")
                if not isinstance(fitting_rows, (list, tuple)):
                    raise ProjectFileError(
                        f"p4_state.networks[{net_id!r}].calculation_inputs.fittings must be an array.")
                for fitting_index, fitting in enumerate(fitting_rows):
                    fitting_density = (
                        fitting.get("air_density_kg_m3")
                        if isinstance(fitting, Mapping) else None
                    )
                    if (
                        isinstance(fitting_density, bool)
                        or not isinstance(fitting_density, (int, float))
                        or not math.isfinite(float(fitting_density))
                        or not math.isclose(
                            float(fitting_density),
                            float(boundary_density),
                            rel_tol=1e-9,
                            abs_tol=1e-12,
                        )
                    ):
                        raise ProjectFileError(
                            f"p4_state.networks[{net_id!r}] fitting input "
                            f"{fitting_index + 1} density must match its Fan Boundary.")

    system_results = state.get("system_results", {})
    if not isinstance(system_results, dict):
        raise ProjectFileError("p4_state.system_results must be an object.")
    for system_id, snapshot in system_results.items():
        if not isinstance(system_id, str) or not system_id.strip():
            raise ProjectFileError("p4_state.system_results keys must be non-empty system IDs.")
        obj = _require_object(snapshot, f"p4_state.system_results[{system_id!r}]")
        if obj.get("system_id") != system_id:
            raise ProjectFileError(
                f"p4_state.system_results[{system_id!r}].system_id mismatch.")
        network_ids = obj.get("network_ids")
        if (
            not isinstance(network_ids, list)
            or not network_ids
            or any(not isinstance(item, str) or not item.strip() for item in network_ids)
            or len(network_ids) != len(set(network_ids))
        ):
            raise ProjectFileError(
                f"p4_state.system_results[{system_id!r}].network_ids must be a non-empty unique string array.")
        expected_network_ids = {
            network_id
            for network_id, entry in state.get("networks", {}).items()
            if isinstance(entry, Mapping) and entry.get("system_id") == system_id
        }
        if status == "CURRENT" and set(network_ids) != expected_network_ids:
            raise ProjectFileError(
                f"p4_state.system_results[{system_id!r}].network_ids must include every network in the system."
            )
        status = obj.get("dependency_status", "CURRENT")
        if status not in DEPENDENCY_STATUSES:
            raise ProjectFileError(
                f"p4_state.system_results[{system_id!r}] has invalid dependency_status {status!r}.")
        for network_id in network_ids:
            entry = state.get("networks", {}).get(network_id)
            if not isinstance(entry, Mapping) or entry.get("system_id") != system_id:
                raise ProjectFileError(
                    f"p4_state.system_results[{system_id!r}] references a missing or foreign network {network_id!r}.")
            if status == "CURRENT":
                network_snapshot = entry.get("result_snapshot")
                if (
                    not isinstance(network_snapshot, Mapping)
                    or network_snapshot.get("dependency_status") != "CURRENT"
                ):
                    raise ProjectFileError(
                        f"p4_state.system_results[{system_id!r}] cannot be CURRENT while network {network_id!r} is not CURRENT.")
        for fp_key in ("input_fingerprint", "result_fingerprint"):
            fp_val = obj.get(fp_key)
            if not isinstance(fp_val, str) or not fp_val.strip():
                raise ProjectFileError(
                    f"p4_state.system_results[{system_id!r}].{fp_key} is required.")
        if status == "CURRENT":
            for map_key, snapshot_key in (
                ("network_input_fingerprints", "input_fingerprint"),
                ("network_result_fingerprints", "result_fingerprint"),
            ):
                fingerprints = obj.get(map_key)
                if (
                    not isinstance(fingerprints, Mapping)
                    or set(fingerprints) != set(network_ids)
                ):
                    raise ProjectFileError(
                        f"p4_state.system_results[{system_id!r}].{map_key} must cover every system network.")
                for network_id in network_ids:
                    network_snapshot = state["networks"][network_id].get("result_snapshot")
                    if fingerprints.get(network_id) != network_snapshot.get(snapshot_key):
                        raise ProjectFileError(
                            f"p4_state.system_results[{system_id!r}].{map_key} does not match network {network_id!r}.")
        boundary = obj.get("fan_boundary")
        if not isinstance(boundary, Mapping):
            raise ProjectFileError(
                f"p4_state.system_results[{system_id!r}].fan_boundary must be an object.")
        try:
            parsed_boundary = fan_boundary_from_mapping(boundary)
        except (TypeError, ValueError) as exc:
            raise ProjectFileError(
                f"p4_state.system_results[{system_id!r}].fan_boundary is invalid: {exc}") from exc
        if status == "CURRENT" and "air_density_kg_m3" not in boundary:
            raise ProjectFileError(
                f"p4_state.system_results[{system_id!r}].fan_boundary requires explicit air density.")
        boundary_density = parsed_boundary.air_density_kg_m3
        if (
            isinstance(boundary_density, bool)
            or not isinstance(boundary_density, (int, float))
            or not math.isfinite(float(boundary_density))
            or float(boundary_density) <= 0
        ):
            raise ProjectFileError(
                f"p4_state.system_results[{system_id!r}].fan_boundary air density must be finite and positive.")

        if status == "CURRENT":

            network_types = {
                parsed_networks[network_id].network_type.value
                for network_id in network_ids
            }
            if network_types != {"SUPPLY", "RETURN"}:
                raise ProjectFileError(
                    f"p4_state.system_results[{system_id!r}] must cover both SUPPLY and RETURN networks.")

            system_inputs = obj.get("calculation_inputs")
            if not isinstance(system_inputs, Mapping):
                raise ProjectFileError(
                    f"p4_state.system_results[{system_id!r}].calculation_inputs is required while CURRENT.")
            system_fittings = system_inputs.get("fittings_by_network")
            if (
                not isinstance(system_fittings, Mapping)
                or set(system_fittings) != set(network_ids)
            ):
                raise ProjectFileError(
                    f"p4_state.system_results[{system_id!r}].calculation_inputs.fittings_by_network must cover every system network.")

            for network_id in network_ids:
                network_snapshot = state["networks"][network_id].get("result_snapshot")
                provenance = (
                    network_snapshot.get("provenance")
                    if isinstance(network_snapshot, Mapping) else None
                )
                calculation_inputs = (
                    provenance.get("calculation_inputs")
                    if isinstance(provenance, Mapping) else None
                )
                if not isinstance(calculation_inputs, Mapping):
                    raise ProjectFileError(
                        f"p4_state.networks[{network_id!r}] has no reproducible calculation inputs.")
                network_boundary_data = calculation_inputs.get("fan_boundary")
                if (
                    not isinstance(network_boundary_data, Mapping)
                    or "air_density_kg_m3" not in network_boundary_data
                ):
                    raise ProjectFileError(
                        f"p4_state.networks[{network_id!r}] requires explicit fan-boundary air density."
                    )
                try:
                    network_boundary = fan_boundary_from_mapping(
                        network_boundary_data
                    )
                except (TypeError, ValueError) as exc:
                    raise ProjectFileError(
                        f"p4_state.networks[{network_id!r}] has invalid fan-boundary inputs: {exc}") from exc
                network_density = network_boundary.air_density_kg_m3
                if (
                    isinstance(network_density, bool)
                    or not isinstance(network_density, (int, float))
                    or not math.isfinite(float(network_density))
                    or float(network_density) <= 0
                    or not math.isclose(
                        float(network_density),
                        float(boundary_density),
                        rel_tol=1e-9,
                        abs_tol=1e-12,
                    )
                ):
                    raise ProjectFileError(
                        f"p4_state.networks[{network_id!r}] fan-boundary density "
                        "must be finite, positive, and equal to its system boundary."
                    )
                fitting_rows = calculation_inputs.get("fittings")
                if not isinstance(fitting_rows, (list, tuple)):
                    raise ProjectFileError(
                        f"p4_state.networks[{network_id!r}].calculation_inputs.fittings must be an array.")
                for index, fitting in enumerate(fitting_rows):
                    if not isinstance(fitting, Mapping):
                        raise ProjectFileError(
                            f"p4_state.networks[{network_id!r}] fitting input {index + 1} must be an object.")
                    fitting_density = fitting.get("air_density_kg_m3")
                    if (
                        isinstance(fitting_density, bool)
                        or not isinstance(fitting_density, (int, float))
                        or not math.isfinite(float(fitting_density))
                        or not math.isclose(
                            float(fitting_density),
                            float(boundary_density),
                            rel_tol=1e-9,
                            abs_tol=1e-12,
                        )
                    ):
                        raise ProjectFileError(
                            f"p4_state.networks[{network_id!r}] fitting input {index + 1} air density does not match the system Fan Boundary.")
                if system_fittings.get(network_id) != list(fitting_rows):
                    raise ProjectFileError(
                        f"p4_state.system_results[{system_id!r}] fitting inputs do not match network {network_id!r}.")

    if relationships is not None and parsed_networks:
        reg = ProjectRelationshipRegistry.from_dict(relationships)
        from integration.project_relationships import AirTerminalKind, RelationshipType
        for rel in reg.relationships:
            if rel.relationship_type is RelationshipType.TERMINAL_NETWORK and rel.network_id in parsed_networks:
                net_obj = parsed_networks[rel.network_id]
                for room_link in reg.for_terminal(rel.terminal_id or ""):
                    if room_link.relationship_type is RelationshipType.ROOM_TERMINAL:
                        expected_type = "SUPPLY" if room_link.air_terminal_kind is AirTerminalKind.DIFFUSER else "RETURN"
                        if net_obj.network_type.value != expected_type:
                            raise ProjectFileError(
                                f"Supply/return mismatch in persisted relationships: {room_link.air_terminal_id!r} "
                                f"targets {net_obj.network_type.value} network {net_obj.network_id!r}."
                            )
    return deepcopy(dict(state))


def restore_p4_state(document: Mapping[str, Any]) -> dict[str, Any]:
    """Restore validated P4 state; legacy projects return an empty P4 state."""
    from integration.p4_dependency_coordinator import empty_p4_state

    raw = restore_engineering_data(document).get("p4_state")
    if raw is None:
        return empty_p4_state()
    validated = _validate_p4_state(raw)
    base = empty_p4_state()
    base.update(validated)
    return base


def restore_project_state(
        document: Mapping[str, Any]) -> tuple[dict, list, dict, dict]:
    """Rebuild runtime state without recalculation or diffuser relocation."""
    validated = validate_project_document(document)
    cart = {}
    for record in validated["cart"]:
        item = deepcopy(record["equipment"])
        normalize_airflow_fields(item)
        item["system"] = record["system_name"]
        room = deepcopy(record["room"])
        if room is not None:
            layout = record["layout"]
            room["layout_stale"] = layout["state"] in ("stale", "invalid")
            room["layout_validation_errors"] = list(
                layout["validation_errors"])
            if layout["state"] == "stale" and not room[
                    "layout_validation_errors"]:
                room["layout_validation_errors"].append(
                    "Saved diffuser layout is marked stale and requires review.")
            if room.get("diffusers"):
                from placement_engine import validate_diffuser_layout
                from room_geometry import RoomGeometry

                try:
                    geometry = RoomGeometry.from_dict(room)
                    positions = [
                        (diffuser["x_m"], diffuser["y_m"])
                        for diffuser in room["diffusers"]
                    ]
                    result = validate_diffuser_layout(geometry, positions)
                except (KeyError, TypeError, ValueError, IndexError) as exc:
                    result = None
                    reason = f"Saved diffuser layout could not be validated: {exc}"
                else:
                    reason = result.reason
                if result is None or not result.valid:
                    room["layout_stale"] = True
                    room["layout_validation_errors"] = list(dict.fromkeys(
                        room["layout_validation_errors"] + [reason]))
                    layout["state"] = "invalid"
                    layout["validation_errors"] = list(
                        room["layout_validation_errors"])
        if room is not None:
            item["cad_room_data"] = room
        snapshot = record["diffuser_selection_snapshot"]
        if snapshot is not None:
            item["diffuser_selection"] = deepcopy(snapshot)
            item["diffuser_selection"]["layout_stale"] = (
                record["layout"]["state"] in ("stale", "invalid"))
            if record["layout"]["state"] == "invalid":
                item["diffuser_selection"]["success"] = False
                item["diffuser_selection"]["status"] = "invalid_saved_layout"
        cart[record["system_name"]] = item
    return (
        cart,
        deepcopy(validated["systems"]),
        deepcopy(validated["settings"]),
        deepcopy(validated["selection_inputs"]),
    )


def migrate_project_document(document: Any) -> dict:
    """Upgrade a supported older project document to the current schema.

    Migrations are additive: existing engineering values are preserved, and
    missing fields are only defaulted when the newer schema defines an empty
    value as unambiguous (currently, confirmed selections). Each applied
    version edge is recorded in metadata for auditability.
    """
    document = deepcopy(_require_object(document, "Project document"))
    if document.get("format") != PROJECT_FORMAT:
        raise ProjectFileError(
            f"Unsupported project format {document.get('format')!r}.")
    version = document.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise ProjectFileError("schema_version must be an integer.")
    if version > PROJECT_SCHEMA_VERSION:
        raise ProjectFileError(
            f"Project schema version {version} is newer than supported "
            f"version {PROJECT_SCHEMA_VERSION}.")
    if version < 1:
        raise ProjectFileError(f"Unsupported project schema version {version}.")

    # Pre-P1 room payloads omitted Indoor Unit identity. Normalize them before
    # validation so loading is idempotent even when the schema version is 8.
    for record in document.get("cart", []):
        if isinstance(record, dict) and isinstance(record.get("room"), dict):
            record["room"] = ensure_indoor_unit_ids(record["room"])

    if version == PROJECT_SCHEMA_VERSION:
        return document

    metadata = _require_object(document.get("metadata"), "metadata")
    migration_history = metadata.setdefault("schema_migrations", [])
    if not isinstance(migration_history, list):
        raise ProjectFileError("metadata.schema_migrations must be an array.")

    while version < PROJECT_SCHEMA_VERSION:
        next_version = version + 1
        if version < 5:
            # Earlier accepted versions share the same required core shape;
            # preserve all optional/unknown payload fields unchanged.
            pass
        elif version == 5:
            # v6 made engineering_data a supported optional container. Older
            # projects without it remain valid, so do not invent empty data.
            pass
        elif version == 6:
            # v7 added confirmed selection snapshots. Do not infer a past user
            # confirmation from legacy cart rows.
            document.setdefault("selections", [])
        elif version == 7:
            # v8 adds a canonical room registry. Existing CAD/HAP records are
            # not automatically joined because names alone are not authoritative.
            data = document.setdefault("engineering_data", {})
            if not isinstance(data, dict):
                raise ProjectFileError("engineering_data must be an object.")
            data.setdefault("unified_room_registry", {
                "contract": "project-room-registry/v1", "rooms": []})
        elif version == 8:
            for index, record in enumerate(document.get("cart", [])):
                if isinstance(record, dict) and isinstance(
                    record.get("equipment"), dict
                ):
                    _migrate_cart_esp_to_v9(
                        record["equipment"], f"cart[{index}].equipment"
                    )
            selection_inputs = document.get("selection_inputs")
            if isinstance(selection_inputs, dict):
                source_reference = str(
                    selection_inputs.get("esp_source") or ""
                ).strip()
                esp_input = str(selection_inputs.get("esp") or "").strip()
                try:
                    has_positive_esp_input = float(esp_input) > 0
                except (TypeError, ValueError):
                    has_positive_esp_input = False
                selection_inputs.setdefault("esp_source", "")
                selection_inputs.setdefault(
                    "esp_source_kind",
                    "HAP_IMPORT"
                    if source_reference.startswith("HAP report ")
                    else "USER_ENTERED"
                    if has_positive_esp_input
                    else "MISSING",
                )
        migration_history.append({"from": version, "to": next_version})
        version = next_version
        document["schema_version"] = version
    return document


def load_project(path: str | os.PathLike[str]) -> dict:
    """Read and validate a project document without changing application state."""
    try:
        with open(path, "r", encoding="utf-8") as source:
            document = json.load(
                source, object_pairs_hook=_unique_object,
                parse_constant=_reject_constant)
    except ProjectFileError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ProjectFileError(f"Could not read project file: {exc}") from exc
    try:
        document = _decode_special_floats(document)
    except (TypeError, KeyError) as exc:
        raise ProjectFileError(f"Malformed project values: {exc}") from exc
    return validate_project_document(migrate_project_document(document))


def project_backup_path(path: str | os.PathLike[str]) -> Path:
    """Return the single previous-save backup path for a project."""
    destination = Path(path)
    return destination.with_name(f"{destination.name}.bak")


def load_project_backup(path: str | os.PathLike[str]) -> dict:
    """Explicitly load a project's backup; normal loads never recover silently."""
    backup = project_backup_path(path)
    if not backup.is_file():
        raise ProjectFileError(f"No project backup is available at {backup}.")
    return load_project(backup)


def save_project(path: str | os.PathLike[str], document: Mapping[str, Any]) -> None:
    """Atomically save a validated project and retain the prior valid version."""
    validated = validate_project_document(document)
    encoded = _encode_special_floats(validated)
    destination = Path(path)
    temp_name = None
    backup_temp_name = None
    try:
        if destination.exists():
            try:
                load_project(destination)
            except ProjectFileError as exc:
                raise ProjectFileError(
                    "Existing project is invalid; refusing to overwrite it: "
                    f"{exc}"
                ) from exc

        with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=destination.parent,
                prefix=f".{destination.name}.", suffix=".tmp",
                delete=False) as target:
            temp_name = target.name
            json.dump(encoded, target, ensure_ascii=False, indent=2, allow_nan=False)
            target.flush()
            os.fsync(target.fileno())

        load_project(temp_name)

        if destination.exists():
            backup = project_backup_path(destination)
            previous_bytes = destination.read_bytes()
            with tempfile.NamedTemporaryFile(
                    "wb", dir=destination.parent,
                    prefix=f".{backup.name}.", suffix=".tmp",
                    delete=False) as target:
                backup_temp_name = target.name
                target.write(previous_bytes)
                target.flush()
                os.fsync(target.fileno())
            load_project(backup_temp_name)
            os.replace(backup_temp_name, backup)
            backup_temp_name = None

        os.replace(temp_name, destination)
        temp_name = None
    except (OSError, TypeError, ValueError) as exc:
        raise ProjectFileError(f"Could not save project file: {exc}") from exc
    finally:
        for temp_path in (temp_name, backup_temp_name):
            if temp_path is None:
                continue
            try:
                os.unlink(temp_path)
            except FileNotFoundError:
                pass


__all__ = [
    "NONFINITE_TAG",
    "PROJECT_FORMAT",
    "PROJECT_SCHEMA_VERSION",
    "PROJECT_UNITS",
    "ProjectFileError",
    "create_project_document",
    "load_project",
    "load_project_backup",
    "migrate_project_document",
    "project_backup_path",
    "restore_project_state",
    "restore_project_components",
    "restore_project_relationships",
    "restore_engineering_data",
    "restore_dependency_state",
    "restore_p4_state",
    "restore_room_engineering",
    "restore_room_registry",
    "restore_selections",
    "save_project",
    "validate_project_document",
]
