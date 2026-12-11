"""Engineering validation for the first structured HAP slice."""
from __future__ import annotations

from .models import AirSystem, ValidationIssue, ValidationResult, Zone, Space


def validate_system(
    system: AirSystem,
    *,
    zones: list[Zone] | None = None,
    spaces: list[Space] | None = None,
) -> ValidationResult:
    issues: list[ValidationIssue] = []
    cooling = system.cooling
    if cooling.total_load is None:
        issues.append(ValidationIssue("ERROR", "COOLING_LOAD_MISSING", "Cooling total load is missing.", ["cooling_sizing"]))
    if cooling.airflow is None:
        issues.append(ValidationIssue("ERROR", "COOLING_AIRFLOW_MISSING", "Cooling coil airflow is missing.", ["cooling_sizing"]))
    if system.heating.load is None:
        issues.append(ValidationIssue("WARNING", "HEATING_LOAD_MISSING", "Heating load is missing.", ["heating_sizing"]))
    if system.fan.airflow is None:
        issues.append(ValidationIssue("WARNING", "FAN_AIRFLOW_MISSING", "Supply fan airflow is missing.", ["fan_sizing"]))
    if system.ventilation.outdoor_airflow is None:
        issues.append(ValidationIssue("WARNING", "VENTILATION_MISSING", "Outdoor ventilation airflow is missing.", ["ventilation"]))

    if cooling.total_load and cooling.sensible_load:
        total = cooling.total_load.normalized_value
        sensible = cooling.sensible_load.normalized_value
        if total is not None and sensible is not None and sensible > total * 1.02:
            issues.append(ValidationIssue("ERROR", "SENSIBLE_EXCEEDS_TOTAL", "Sensible cooling load exceeds total cooling load.", ["cooling_sizing"]))

    # Space/zone tables in HAP commonly expose sensible load but not a separate
    # total load. Compare every available sensible value with the system total;
    # never relabel a sensible-only column as total cooling capacity.
    system_total = cooling.total_load.normalized_value if cooling.total_load else None
    for zone in zones or []:
        sensible_value = zone.cooling_load.sensible
        if sensible_value is not None and sensible_value.normalized_value is not None:
            value = sensible_value.normalized_value
            if value < 0:
                issues.append(ValidationIssue("ERROR", "ZONE_SENSIBLE_NEGATIVE", f"Zone {zone.zone_name} sensible load is negative.", [sensible_value.source_section]))
            if system_total is not None and value > system_total * 1.02:
                issues.append(ValidationIssue("ERROR", "ZONE_SENSIBLE_EXCEEDS_SYSTEM_TOTAL", f"Zone {zone.zone_name} sensible load exceeds system total cooling load.", [sensible_value.source_section, "cooling_sizing"]))
    for space in spaces or []:
        sensible_value = space.cooling_load.sensible
        if sensible_value is not None and sensible_value.normalized_value is not None:
            value = sensible_value.normalized_value
            if value < 0:
                issues.append(ValidationIssue("ERROR", "SPACE_SENSIBLE_NEGATIVE", f"Space {space.space_name} sensible load is negative.", [sensible_value.source_section]))
            if system_total is not None and value > system_total * 1.02:
                issues.append(ValidationIssue("ERROR", "SPACE_SENSIBLE_EXCEEDS_SYSTEM_TOTAL", f"Space {space.space_name} sensible load exceeds system total cooling load.", [sensible_value.source_section, "cooling_sizing"]))
    if cooling.airflow and system.fan.airflow:
        coil = cooling.airflow.normalized_value
        fan = system.fan.airflow.normalized_value
        if coil and fan and abs(coil - fan) / max(coil, fan) > 0.05:
            issues.append(ValidationIssue("WARNING", "AIRFLOW_MISMATCH", "Cooling coil airflow differs from supply fan airflow.", ["cooling_sizing", "fan_sizing"]))
    status = "error" if any(item.severity == "ERROR" for item in issues) else "warning" if issues else "passed"
    return ValidationResult(status=status, issues=issues)
