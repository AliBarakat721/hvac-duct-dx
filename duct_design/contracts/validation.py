"""Validation for the Phase 3.1 integration contract."""
from __future__ import annotations

import math
from collections.abc import Iterable

from .models import (
    DiagnosticSeverity,
    DuctDesignDiagnostic,
    DuctDesignProject,
    DuctDesignValue,
)


def _diag(code: str, severity: DiagnosticSeverity, message: str, *, room_id: str | None = None,
          terminal_id: str | None = None, source_reference: str | None = None,
          suggested_action: str | None = None) -> DuctDesignDiagnostic:
    return DuctDesignDiagnostic(code, severity, message, room_id, terminal_id, source_reference, suggested_action)


def _check_value(value: DuctDesignValue | None, field: str, room_id: str, *, allow_zero: bool = True) -> list[DuctDesignDiagnostic]:
    if value is None:
        return []
    if not math.isfinite(value.value) or value.value < 0 or (not allow_zero and value.value == 0):
        return [_diag("invalid_value", DiagnosticSeverity.ERROR, f"{field} must be finite and non-negative.", room_id=room_id)]
    return []


def validate_project(project: DuctDesignProject) -> tuple[DuctDesignDiagnostic, ...]:
    diagnostics: list[DuctDesignDiagnostic] = list(project.diagnostics)
    if project.contract_version != "duct-design/v1":
        diagnostics.append(_diag("unsupported_contract_version", DiagnosticSeverity.ERROR,
                                 f"Unsupported duct-design contract {project.contract_version!r}."))
    if not project.project_id.strip():
        diagnostics.append(_diag("missing_project_id", DiagnosticSeverity.ERROR, "Project ID is required."))
    room_ids: set[str] = set()
    for room in project.rooms:
        if not room.room_id.strip():
            diagnostics.append(_diag("missing_room_id", DiagnosticSeverity.ERROR, "Room ID is required."))
        if room.room_id in room_ids:
            diagnostics.append(_diag("duplicate_room_id", DiagnosticSeverity.ERROR,
                                     f"Room ID {room.room_id!r} is duplicated.", room_id=room.room_id))
        room_ids.add(room.room_id)
        for field in ("area_m2", "volume_m3", "sensible_cooling_w", "latent_cooling_w",
                      "total_cooling_w", "heating_w", "supply_airflow_m3_s", "outdoor_airflow_m3_s"):
            diagnostics.extend(_check_value(getattr(room, field), field, room.room_id))
        if room.area_m2 is None:
            diagnostics.append(_diag("missing_area", DiagnosticSeverity.WARNING, "Room area is missing.", room_id=room.room_id))
        if room.volume_m3 is None:
            diagnostics.append(_diag("missing_volume", DiagnosticSeverity.WARNING, "Room volume is missing.", room_id=room.room_id))
        if room.supply_airflow_m3_s is None:
            diagnostics.append(_diag("missing_supply_airflow", DiagnosticSeverity.ERROR,
                                     "Required supply airflow is missing; assign or override it before duct design.",
                                     room_id=room.room_id, suggested_action="Provide an explicit supply airflow override."))
        elif room.supply_airflow_m3_s.value == 0:
            diagnostics.append(_diag("zero_supply_airflow", DiagnosticSeverity.ERROR,
                                     "Supply airflow is zero.", room_id=room.room_id))
        if room.outdoor_airflow_m3_s and room.supply_airflow_m3_s and room.outdoor_airflow_m3_s.value > room.supply_airflow_m3_s.value:
            diagnostics.append(_diag("outdoor_exceeds_supply", DiagnosticSeverity.ERROR,
                                     "Outdoor airflow exceeds supply airflow.", room_id=room.room_id))
        total = room.total_cooling_w.value if room.total_cooling_w else None
        sensible = room.sensible_cooling_w.value if room.sensible_cooling_w else None
        if total is not None and sensible is not None and total < sensible:
            diagnostics.append(_diag("cooling_total_below_sensible", DiagnosticSeverity.ERROR,
                                     "Total cooling is below sensible cooling.", room_id=room.room_id))
        if room.total_cooling_w is None and room.sensible_cooling_w is None:
            diagnostics.append(_diag("missing_cooling_load", DiagnosticSeverity.WARNING,
                                     "Cooling load data is missing.", room_id=room.room_id))
        if room.heating_w is None:
            diagnostics.append(_diag("missing_heating_load", DiagnosticSeverity.WARNING,
                                     "Heating load is missing.", room_id=room.room_id))
    terminal_ids: set[str] = set()
    for terminal in project.terminals:
        if not terminal.terminal_id.strip() or terminal.terminal_id in terminal_ids:
            diagnostics.append(_diag("duplicate_terminal_id", DiagnosticSeverity.ERROR,
                                     f"Terminal ID {terminal.terminal_id!r} is missing or duplicated.", terminal_id=terminal.terminal_id))
        terminal_ids.add(terminal.terminal_id)
        if terminal.room_id is not None and terminal.room_id not in room_ids:
            diagnostics.append(_diag("unknown_terminal_room", DiagnosticSeverity.ERROR,
                                     f"Terminal references unknown room {terminal.room_id!r}.", terminal_id=terminal.terminal_id))
        if terminal.design_airflow_m3_s is not None:
            airflow = terminal.design_airflow_m3_s
            if not math.isfinite(airflow.value) or airflow.value < 0:
                diagnostics.append(_diag(
                    "invalid_value", DiagnosticSeverity.ERROR,
                    "terminal airflow must be finite and non-negative.",
                    room_id=terminal.room_id, terminal_id=terminal.terminal_id))
            elif airflow.value == 0:
                diagnostics.append(_diag(
                    "zero_terminal_airflow", DiagnosticSeverity.ERROR,
                    "Assigned terminal design airflow is zero.",
                    room_id=terminal.room_id, terminal_id=terminal.terminal_id,
                    suggested_action="Assign a positive terminal airflow."))
        if terminal.room_id and terminal.design_airflow_m3_s is None:
            diagnostics.append(_diag("missing_terminal_airflow", DiagnosticSeverity.WARNING,
                                     "Assigned terminal has no explicit design airflow.", terminal_id=terminal.terminal_id,
                                     room_id=terminal.room_id, suggested_action="Assign terminal airflow explicitly; room airflow is not divided automatically."))
    return tuple(diagnostics)


def status_for_diagnostics(diagnostics: Iterable[DuctDesignDiagnostic]) -> str:
    diagnostics = tuple(diagnostics)
    if any(item.severity is DiagnosticSeverity.ERROR for item in diagnostics):
        return "error"
    if any(item.severity is DiagnosticSeverity.WARNING for item in diagnostics):
        return "warning"
    return "passed"
