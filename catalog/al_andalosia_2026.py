"""Validation contract for the Al-Andalosia 2026 source dataset.

This module deliberately separates source transcription from selection. A
record is not selection-ready merely because it is numerically complete:
supplier-controlled verification and family-specific approval are required.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from importlib.resources import files
from typing import Any, Mapping

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_PRESSURE_BASES = {
    "total_pressure", "static_pressure", "pressure_loss", "velocity_pressure"
}
_PRESSURE_UNITS = {"Pa", "in.wg"}
_AIRFLOW_UNITS = {"CFM", "m3/h"}
_VELOCITY_UNITS = {"FPM", "m/s"}
_SOUND_METRICS = {
    "NC", "LwA", "sound_power_dBA", "sound_pressure_dBA", "octave_band"
}


def load_dataset(path: str | Path | Any) -> dict[str, Any]:
    """Load UTF-8 JSON from a filesystem path or package resource."""
    if hasattr(path, "read_text"):
        return json.loads(path.read_text(encoding="utf-8"))
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_packaged_catalog() -> tuple[dict[str, Any], dict[str, Any]]:
    """Load the versioned 2026 dataset and its source manifest from the package."""
    root = files("catalog").joinpath(
        "manufacturers", "al_andalosia", "2026"
    )
    manifest = load_dataset(root.joinpath("manifest.json"))
    dataset = load_dataset(root.joinpath("operating_points.json"))
    return dataset, manifest


def validate_packaged_catalog() -> list[str]:
    """Validate the packaged dataset against its exact PDF inventory."""
    dataset, manifest = load_packaged_catalog()
    return validate_dataset(dataset, manifest)


def validate_dataset(
    dataset: Mapping[str, Any], manifest: Mapping[str, Any]
) -> list[str]:
    """Return deterministic validation errors; never infer absent values."""
    errors: list[str] = []
    if type(dataset.get("schema_version")) is not int or dataset.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if dataset.get("manufacturer") != "Al-Andalosia":
        errors.append("manufacturer must be exactly 'Al-Andalosia'")
    if dataset.get("catalog_id") != manifest.get("catalog_id"):
        errors.append("catalog_id does not match the source manifest")

    documents = manifest.get("source_documents")
    if not isinstance(documents, list):
        errors.append("manifest.source_documents must be a list")
        documents = []
    source_index: dict[str, Mapping[str, Any]] = {}
    for document in documents:
        if not isinstance(document, Mapping):
            errors.append("source document entries must be objects")
            continue
        filename = document.get("filename")
        digest = document.get("sha256")
        pages = document.get("page_count")
        if not isinstance(filename, str) or not filename.strip():
            errors.append("source document filename is required")
            continue
        if filename in source_index:
            errors.append(f"duplicate source document {filename!r}")
        source_index[filename] = document
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            errors.append(f"{filename}: invalid SHA-256")
        if isinstance(pages, bool) or not isinstance(pages, int) or pages <= 0:
            errors.append(f"{filename}: page_count must be a positive integer")

    points = dataset.get("operating_points")
    if not isinstance(points, list):
        errors.append("operating_points must be a list")
        return errors

    seen_rows: set[tuple[str, str, str]] = set()
    for index, point in enumerate(points, start=1):
        prefix = f"operating_points[{index}]"
        if not isinstance(point, Mapping):
            errors.append(f"{prefix} must be an object")
            continue
        for required in ("model_id", "family", "verification_status", "source"):
            if not point.get(required):
                errors.append(f"{prefix}.{required} is required")

        diagnostics = point.get("engineering_diagnostics", [])
        if not isinstance(diagnostics, list):
            errors.append(f"{prefix}.engineering_diagnostics must be a list")
            diagnostics = []
        for diagnostic_index, diagnostic in enumerate(diagnostics, start=1):
            diagnostic_prefix = f"{prefix}.engineering_diagnostics[{diagnostic_index}]"
            if not isinstance(diagnostic, Mapping):
                errors.append(f"{diagnostic_prefix} must be an object")
                continue
            for required in ("parameter_name", "printed_raw_value", "derivation_method", "confidence_level", "anomaly_classification", "notes"):
                if not isinstance(diagnostic.get(required), str) or not diagnostic[required].strip():
                    errors.append(f"{diagnostic_prefix}.{required} is required")
            if diagnostic.get("is_published_by_manufacturer") is not False:
                errors.append(f"{diagnostic_prefix}.is_published_by_manufacturer must be false")
            expected = diagnostic.get("expected_engineering_value")
            if expected is not None and (
                isinstance(expected, bool)
                or not isinstance(expected, (int, float))
                or not math.isfinite(expected)
            ):
                errors.append(
                    f"{diagnostic_prefix}.expected_engineering_value must be finite numeric or null"
                )
            expected_text = diagnostic.get("expected_engineering_str")
            if expected_text is not None and (
                not isinstance(expected_text, str) or not expected_text.strip()
            ):
                errors.append(
                    f"{diagnostic_prefix}.expected_engineering_str must be a non-empty string or null"
                )

            # Engineering diagnostics have a strict scalar-vs-range contract.
            # Throw/range hypotheses are text only; scalar physics parameters
            # (pressure, airflow, area, sound) use the numeric field only.
            parameter = str(diagnostic.get("parameter_name", "")).strip().lower()
            is_text_range = "throw" in parameter or "range" in parameter
            if expected is not None and expected_text is not None:
                errors.append(
                    f"{diagnostic_prefix}: expected_engineering_value and "
                    "expected_engineering_str are mutually exclusive"
                )
            if is_text_range:
                if expected is not None:
                    errors.append(
                        f"{diagnostic_prefix}: Throw/range hypotheses must keep "
                        "expected_engineering_value null"
                    )
                if expected_text is None:
                    errors.append(
                        f"{diagnostic_prefix}: Throw/range hypotheses require "
                        "expected_engineering_str"
                    )
            elif expected_text is not None:
                errors.append(
                    f"{diagnostic_prefix}: scalar engineering diagnostics must "
                    "use expected_engineering_value, not expected_engineering_str"
                )
            if point.get("automatic_selection_approved") is True:
                errors.append(f"{diagnostic_prefix}: records with engineering diagnostics cannot be automatically approved")

        source = point.get("source")
        if not isinstance(source, Mapping):
            errors.append(f"{prefix}.source must be an object")
            continue
        filename = source.get("pdf_filename")
        document = source_index.get(filename)
        if document is None:
            errors.append(f"{prefix}: source PDF {filename!r} is not in manifest")
        else:
            if source.get("pdf_sha256") != document.get("sha256"):
                errors.append(f"{prefix}: source PDF SHA-256 mismatch")
            page = source.get("pdf_page")
            if isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= document.get("page_count", 0):
                errors.append(f"{prefix}: pdf_page is outside source document")
        if not source.get("table_id") or not source.get("row_id"):
            errors.append(f"{prefix}: table_id and row_id are required")
        else:
            key = (str(filename), str(source["table_id"]), str(source["row_id"]))
            if key in seen_rows:
                errors.append(f"{prefix}: duplicate source row {key!r}")
            seen_rows.add(key)

        for field in ("airflow_value", "neck_velocity_value", "pressure_value",
                      "velocity_pressure_value", "throw_min", "throw_max"):
            value = point.get(field)
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            ):
                errors.append(f"{prefix}.{field} must be a finite number or null")

        airflow = point.get("airflow_value")
        if airflow is not None:
            if airflow <= 0:
                errors.append(f"{prefix}.airflow_value must be positive")
            if point.get("airflow_unit") not in _AIRFLOW_UNITS:
                errors.append(f"{prefix}.airflow_unit must be CFM or m3/h")

        velocity = point.get("neck_velocity_value")
        if velocity is not None:
            if velocity <= 0:
                errors.append(f"{prefix}.neck_velocity_value must be positive")
            if point.get("neck_velocity_unit") not in _VELOCITY_UNITS:
                errors.append(f"{prefix}.neck_velocity_unit must be FPM or m/s")

        pressure = point.get("pressure_value")
        if pressure is not None:
            basis = point.get("pressure_basis")
            sign = point.get("pressure_sign_convention")
            if pressure < 0 and basis != "static_pressure":
                errors.append(f"{prefix}.pressure_value cannot be negative outside signed static pressure")
            if basis == "static_pressure" and pressure < 0 and sign != "negative_gauge_magnitude":
                errors.append(f"{prefix}: negative static pressure requires negative_gauge_magnitude sign convention")
            if basis == "static_pressure" and pressure > 0 and sign == "negative_gauge_magnitude":
                errors.append(f"{prefix}: negative_gauge_magnitude static pressure must retain a negative sign")
            if point.get("pressure_unit") not in _PRESSURE_UNITS:
                errors.append(f"{prefix}.pressure_unit must be Pa or in.wg")
            if basis not in _PRESSURE_BASES:
                errors.append(f"{prefix}.pressure_basis is missing or invalid")
        velocity_pressure = point.get("velocity_pressure_value")
        if velocity_pressure is not None:
            if velocity_pressure < 0:
                errors.append(f"{prefix}.velocity_pressure_value cannot be negative")
            if point.get("velocity_pressure_unit") not in _PRESSURE_UNITS:
                errors.append(f"{prefix}.velocity_pressure_unit must be Pa or in.wg")

        terminal_velocity = point.get("throw_terminal_velocity_value")
        if terminal_velocity is not None and (
            isinstance(terminal_velocity, bool)
            or not isinstance(terminal_velocity, (int, float))
            or not math.isfinite(terminal_velocity)
            or terminal_velocity <= 0
        ):
            errors.append(f"{prefix}.throw_terminal_velocity_value must be a finite positive number")

        if point.get("throw_min") is not None or point.get("throw_max") is not None:
            if point.get("throw_min") is None or point.get("throw_max") is None:
                errors.append(f"{prefix}: throw_min and throw_max must be supplied together")
            elif point["throw_min"] < 0 or point["throw_max"] < point["throw_min"]:
                errors.append(f"{prefix}: invalid throw range")
            if not point.get("throw_unit"):
                errors.append(f"{prefix}.throw_unit is required for throw values")
            if terminal_velocity is None:
                errors.append(f"{prefix}.throw_terminal_velocity_value is required")
            if point.get("throw_terminal_velocity_unit") not in _VELOCITY_UNITS:
                errors.append(f"{prefix}.throw_terminal_velocity_unit is invalid")

        sound = point.get("sound_value")
        sound_metric = point.get("sound_metric")
        if sound is not None and sound_metric not in _SOUND_METRICS:
            errors.append(f"{prefix}.sound_metric is missing or invalid")
        if sound_metric == "NC":
            if not isinstance(sound, str):
                errors.append(f"{prefix}: NC must remain a label/string, not a dB(A) number")
        elif sound is not None and not (
            not isinstance(sound, bool) and isinstance(sound, (int, float)) and math.isfinite(sound)
            or isinstance(sound, str) and re.fullmatch(r"<\s*\d+(?:\.\d+)?", sound)
        ):
            errors.append(f"{prefix}.sound_value must be numeric or a printed upper-bound label")
        if sound_metric in {"LwA", "sound_power_dBA"} and point.get("sound_basis") != "sound_power":
            errors.append(f"{prefix}: sound power metric requires sound_basis='sound_power'")
        if sound_metric == "sound_pressure_dBA" and point.get("sound_basis") != "sound_pressure":
            errors.append(f"{prefix}: sound pressure metric requires sound_basis='sound_pressure'")

        # Geometry fields are intentionally independent: no An/AK/Aeff aliasing.
        for field in (
            "an_value", "ak_value", "neck_area_an_value",
            "area_factor_ak_value", "effective_area_value",
        ):
            value = point.get(field)
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0
            ):
                errors.append(f"{prefix}.{field} must be positive when present")
        if point.get("throw_label") is not None and not isinstance(point.get("throw_label"), str):
            errors.append(f"{prefix}.throw_label must preserve the printed source label as text")
        throw_points = point.get("throw_points", [])
        if not isinstance(throw_points, list):
            errors.append(f"{prefix}.throw_points must be a list")
        else:
            for throw_index, throw_point in enumerate(throw_points, start=1):
                if not isinstance(throw_point, Mapping):
                    errors.append(f"{prefix}.throw_points[{throw_index}] must be an object")
                    continue
                distance = throw_point.get("distance_value")
                terminal_velocity = throw_point.get("terminal_velocity_value")
                if (
                    isinstance(distance, bool)
                    or not isinstance(distance, (int, float))
                    or not math.isfinite(distance)
                    or distance <= 0
                ):
                    errors.append(
                        f"{prefix}.throw_points[{throw_index}].distance_value must be a finite positive number"
                    )
                if throw_point.get("distance_unit") not in {"m", "ft"}:
                    errors.append(f"{prefix}.throw_points[{throw_index}].distance_unit is invalid")
                if (
                    isinstance(terminal_velocity, bool)
                    or not isinstance(terminal_velocity, (int, float))
                    or not math.isfinite(terminal_velocity)
                    or terminal_velocity <= 0
                ):
                    errors.append(
                        f"{prefix}.throw_points[{throw_index}].terminal_velocity_value must be a finite positive number"
                    )
                if throw_point.get("terminal_velocity_unit") not in _VELOCITY_UNITS:
                    errors.append(f"{prefix}.throw_points[{throw_index}].terminal_velocity_unit is invalid")

    return errors


def selection_eligible_points(dataset: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Return only explicitly approved records; never promotes transcriptions."""
    if dataset.get("automatic_selection_approved") is not True:
        return []
    eligible = []
    for point in dataset.get("operating_points", []):
        if (
            point.get("verification_status") == "supplier_verified"
            and point.get("automatic_selection_approved") is True
            and not point.get("engineering_diagnostics")
            and point.get("family_engine_approved") is True
            and point.get("airflow_value") is not None
            and point.get("pressure_value") is not None
            and point.get("pressure_basis") in {"total_pressure", "pressure_loss"}
        ):
            eligible.append(point)
    return eligible


def sha256_file(path: str | Path) -> str:
    """Calculate the SHA-256 of a source PDF without modifying it."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def compare_round_ccd_with_legacy(
    dataset: Mapping[str, Any],
    legacy_points: Any = None,
    *,
    pressure_tolerance_inwg: float = 0.005,
    airflow_tolerance_cfm: float = 1.0,
) -> list[dict[str, Any]]:
    """Report source-vs-legacy Round CCD deltas without modifying either dataset."""
    if legacy_points is None:
        from diffuser_catalog_records import operating_points

        legacy_points = operating_points()

    legacy_by_key = {
        (point.model_id, point.neck_velocity_fpm): point
        for point in legacy_points
    }
    differences: list[dict[str, Any]] = []
    for point in dataset.get("operating_points", []):
        if point.get("family") != "round_ccd_supply":
            continue
        key = (point["model_id"], point["neck_velocity_value"])
        legacy = legacy_by_key.get(key)
        if legacy is None:
            differences.append({
                "model_id": key[0],
                "neck_velocity": key[1],
                "field": "legacy_match",
                "source_value": point.get("airflow_value"),
                "legacy_value": None,
                "source": point["source"],
            })
            continue

        def add(field: str, source_value: Any, legacy_value: Any) -> None:
            differences.append({
                "model_id": key[0],
                "neck_velocity": key[1],
                "field": field,
                "source_value": source_value,
                "legacy_value": legacy_value,
                "source": point["source"],
            })

        source_airflow = point.get("airflow_value")
        if (
            source_airflow is not None
            and legacy.airflow_cfm is not None
            and abs(source_airflow - legacy.airflow_cfm) > airflow_tolerance_cfm
        ):
            add("airflow_cfm", source_airflow, legacy.airflow_cfm)

        source_pressure = point.get("pressure_value")
        if (
            source_pressure is not None
            and legacy.total_pressure_inwg is not None
            and abs(source_pressure - legacy.total_pressure_inwg) > pressure_tolerance_inwg
        ):
            add("total_pressure_drop_inwg", source_pressure, legacy.total_pressure_inwg)

        source_nc = point.get("sound_value")
        if source_nc is not None and str(source_nc) != str(legacy.nc_label):
            add("nc_label", source_nc, legacy.nc_label)

        throw_label = point.get("throw_label")
        if throw_label is not None:
            # A syntactically numeric pair is not necessarily a valid range.
            # Keep inverted manufacturer labels (e.g. "14-12") as raw source
            # text and report them as unparsed instead of normalizing/reversing
            # the endpoints or comparing them as a valid engineering throw.
            match = re.fullmatch(r"(\d+)-(\d+)", str(throw_label).strip())
            if not match:
                add("throw_label_unparsed", throw_label, (
                    legacy.throw_min_ft, legacy.throw_max_ft
                ))
            else:
                first_ft, second_ft = (float(match.group(1)), float(match.group(2)))
                if first_ft > second_ft:
                    add("throw_label_unparsed", throw_label, (
                        legacy.throw_min_ft, legacy.throw_max_ft
                    ))
                else:
                    source_throw = (first_ft, second_ft)
                    legacy_throw = (legacy.throw_min_ft, legacy.throw_max_ft)
                    if (
                        legacy.throw_min_ft is not None
                        and legacy.throw_max_ft is not None
                        and source_throw != legacy_throw
                    ):
                        add("throw_range_ft", source_throw, legacy_throw)

    return differences
