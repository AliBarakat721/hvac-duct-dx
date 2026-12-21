"""Equipment selection rules extracted from the desktop UI."""
from __future__ import annotations

import math
import sqlite3

import report_builder

from .models import EquipmentSelectionRequest, EquipmentSelectionResult
from .repository import EquipmentRepository


class EquipmentSelectionEngine:
    """Select equipment from one existing catalog family."""

    def __init__(self, repository: EquipmentRepository):
        self.repository = repository

    def _resolve_fan_speed(self, airflow_table, cooling_table, model_id, requested_speed):
        requested = requested_speed if requested_speed != "Any" else "High"
        available = (
            self.repository.available_speeds(airflow_table, model_id)
            | self.repository.available_speeds(cooling_table, model_id)
        )
        if not available:
            return None, f"fan speed {requested} unavailable in catalog"
        if requested in available:
            return requested, ""
        if "High" in available:
            return "High", f"fan fallback {requested} → High (requested speed not published)"
        for candidate in ("Medium", "Low"):
            if candidate in available:
                return candidate, f"fan fallback {requested} → {candidate}"
        actual = min(available)
        return actual, f"fan fallback {requested} → {actual}"

    def select(self, request: EquipmentSelectionRequest) -> list[EquipmentSelectionResult]:
        try:
            required_esp = float(request.required_esp)
        except (OverflowError, TypeError, ValueError):
            required_esp = math.nan
        if (
            not isinstance(request.required_esp, (int, float))
            or isinstance(request.required_esp, bool)
            or not math.isfinite(required_esp)
            or required_esp <= 0
        ):
            raise ValueError("A positive required ESP is mandatory for equipment selection.")
        if (
            not isinstance(request.required_esp_source_reference, str)
            or not request.required_esp_source_reference.strip()
            or not isinstance(request.required_esp_source_kind, str)
            or request.required_esp_source_kind not in {"HAP_IMPORT", "USER_ENTERED"}
        ):
            raise ValueError(
                "A traceable HAP or user-entered ESP source is mandatory for equipment selection."
            )
        prefix = request.catalog_prefix
        label = request.catalog_label
        t_eq = f"{prefix}equipment_model"
        t_cool = f"{prefix}cooling_performance"
        t_air = f"{prefix}airflow_point"
        t_sound = f"{prefix}sound_level"
        t_heat = f"{prefix}heating_performance"
        unverified_rooftop_data = prefix == "rooftop_"
        reqh = request.heating_load * (1 + request.capacity_margin_percent / 100) \
            if request.heating_load > 0 else 0
        anomaly_filter, has_anomaly_flag = self.repository.anomaly_filter(t_cool)
        eps = 1e-9
        results = []
        models = self.repository.execute(f"""
            SELECT id, system_model, nominal_class_kbtu, rated_cooling_btuh,
                   max_esp_inwg, power_supply, indoor_model, outdoor_model,
                   indoor_dimensions_mm, outdoor_dimensions_mm, eer_btu_wh
            FROM {t_eq} ORDER BY nominal_class_kbtu
        """).fetchall()

        for (mid, model, klass, rated_cap, maxesp, power, indoor, outdoor_model,
             indoor_dims, outdoor_dims, eer) in models:
            if request.phase_filter != "Any":
                if "1-Phase" in request.phase_filter and not (power or "").startswith("220"):
                    continue
                if "3-Phase" in request.phase_filter and not (power or "").startswith("380"):
                    continue

            fan_to_use, fan_fallback_reason = self._resolve_fan_speed(
                t_air, t_cool, mid, request.fan_speed
            )
            if fan_to_use is None:
                metadata = {
                    "equipment_model_id": mid, "model": model, "catalog": label,
                    "catalog_prefix": prefix, "fan_speed_requested": request.fan_speed,
                    "fan_speed_resolved": None, "airflow_cfm": None,
                    "airflow_esp_inwg": None, "requested_esp_inwg": request.required_esp,
                    "cooling_esp_inwg": None,
                    "airflow_source": "airflow point unavailable",
                    "airflow_provenance": "unknown_unverified",
                }
                if unverified_rooftop_data:
                    metadata["performance_data_status"] = "generated_unverified"
                row = (False, 9999.0, model, klass, rated_cap, 0, 0, power, indoor,
                       outdoor_model, indoor_dims, outdoor_dims, 0, "—", 0,
                       fan_fallback_reason, label, eer, metadata)
                results.append(self._result(row, mid, model, request, operating_point_evidence))
                continue

            # Evaluate airflow and cooling at the same required ESP. The catalog
            # tables may publish different ESP grids, so interpolate each table
            # only between its own bracketing manufacturer points. Never extrapolate.
            def interpolate_operating_value(rows, target_esp, value_indices):
                points = []
                for row in rows:
                    try:
                        esp_value = float(row[0])
                        values = tuple(float(row[index]) for index in value_indices)
                    except (TypeError, ValueError, IndexError):
                        continue
                    if not math.isfinite(esp_value) or not all(math.isfinite(v) for v in values):
                        continue
                    points.append((esp_value, values))
                points.sort(key=lambda item: item[0])
                if not points:
                    return None
                exact = next(
                    (point for point in points
                     if math.isclose(point[0], target_esp, rel_tol=0.0, abs_tol=1e-6)),
                    None,
                )
                if exact is not None:
                    return exact[1], {
                        "method": "catalog_exact",
                        "lower_esp_inwg": exact[0],
                        "upper_esp_inwg": exact[0],
                        "source_values": list(exact[1]),
                    }
                lower = next((point for point in reversed(points) if point[0] < target_esp), None)
                upper = next((point for point in points if point[0] > target_esp), None)
                if lower is None or upper is None or upper[0] <= lower[0]:
                    return None
                fraction = (target_esp - lower[0]) / (upper[0] - lower[0])
                values = tuple(
                    low + fraction * (high - low)
                    for low, high in zip(lower[1], upper[1])
                )
                return values, {
                    "method": "linear_bracketed",
                    "lower_esp_inwg": lower[0],
                    "upper_esp_inwg": upper[0],
                    "lower_source_values": list(lower[1]),
                    "upper_source_values": list(upper[1]),
                    "interpolation_fraction": fraction,
                }

            def aligned_operating_point(speed):
                airflow_rows = self.repository.execute(f"""
                    SELECT esp_inwg, airflow_cfm
                    FROM {t_air}
                    WHERE equipment_model_id=? AND fan_speed=?
                    ORDER BY esp_inwg
                """, (mid, speed)).fetchall()
                outdoor_row = self.repository.execute(f"""
                    SELECT outdoor_db_c
                    FROM {t_cool}
                    WHERE equipment_model_id=? AND fan_speed=?
                      AND indoor_db_c=27 AND indoor_wb_c=19
                      {anomaly_filter}
                    ORDER BY (outdoor_db_c < ?), ABS(outdoor_db_c - ?)
                    LIMIT 1
                """, (mid, speed, request.outdoor_db_c - eps,
                       request.outdoor_db_c)).fetchone()
                if not airflow_rows or not outdoor_row:
                    return None
                selected_outdoor = float(outdoor_row[0])
                cooling_rows = self.repository.execute(f"""
                    SELECT esp_inwg, total_capacity_btuh, sensible_capacity_btuh
                    FROM {t_cool}
                    WHERE equipment_model_id=? AND fan_speed=?
                      AND indoor_db_c=27 AND indoor_wb_c=19
                      AND outdoor_db_c=?
                      {anomaly_filter}
                    ORDER BY esp_inwg
                """, (mid, speed, selected_outdoor)).fetchall()
                target_esp = float(request.required_esp or 0.0)
                if target_esp <= 0.0:
                    airflow_esps = [
                        float(row[0]) for row in airflow_rows
                        if row[0] is not None and math.isfinite(float(row[0]))
                    ]
                    cooling_esps = [
                        float(row[0]) for row in cooling_rows
                        if row[0] is not None and math.isfinite(float(row[0]))
                    ]
                    if not airflow_esps or not cooling_esps:
                        return None
                    target_esp = max(min(airflow_esps), min(cooling_esps))
                airflow_result = interpolate_operating_value(
                    airflow_rows, target_esp, (1,)
                )
                cooling_result = interpolate_operating_value(
                    cooling_rows, target_esp, (1, 2)
                )
                if airflow_result is None or cooling_result is None:
                    return None
                airflow_values, airflow_evidence = airflow_result
                cooling_values, cooling_evidence = cooling_result
                evidence = {
                    "status": "INTERPOLATED" if (
                        airflow_evidence["method"] == "linear_bracketed"
                        or cooling_evidence["method"] == "linear_bracketed"
                    ) else "CATALOG_EXACT",
                    "fan_speed": speed,
                    "outdoor_db_c": selected_outdoor,
                    "target_esp_inwg": target_esp,
                    "airflow": {
                        **airflow_evidence,
                        "airflow_cfm": airflow_values[0],
                    },
                    "cooling": {
                        **cooling_evidence,
                        "total_capacity_btuh": cooling_values[0],
                        "sensible_capacity_btuh": cooling_values[1],
                    },
                }
                return (
                    (cooling_values[0], cooling_values[1], target_esp),
                    (target_esp, airflow_values[0]),
                    evidence,
                )

            operating_point_evidence = None
            aligned = aligned_operating_point(fan_to_use)
            if aligned is None and fan_to_use != "High":
                aligned = aligned_operating_point("High")
                if aligned is not None:
                    fan_to_use = "High"
                    fan_fallback_reason = (
                        f"{fan_fallback_reason}; aligned operating point fallback to High"
                        if fan_fallback_reason else
                        "aligned operating point fallback to High"
                    )
            if aligned is None:
                cap_row = None
                # Keep the independently published rows visible for diagnostics,
                # but never combine their capacity/airflow as one operating point.
                diagnostic_esp = float(request.required_esp or 0.0)
                flow_row = self.repository.execute(f"""
                    SELECT esp_inwg, airflow_cfm
                    FROM {t_air}
                    WHERE equipment_model_id=? AND fan_speed=?
                    ORDER BY (esp_inwg < ?), ABS(esp_inwg - ?)
                    LIMIT 1
                """, (mid, fan_to_use, diagnostic_esp - eps, diagnostic_esp)).fetchone()
                cooling_diag_row = self.repository.execute(f"""
                    SELECT esp_inwg
                    FROM {t_cool}
                    WHERE equipment_model_id=? AND fan_speed=?
                      AND indoor_db_c=27 AND indoor_wb_c=19
                      {anomaly_filter}
                    ORDER BY (outdoor_db_c < ?), ABS(outdoor_db_c - ?),
                             ABS(esp_inwg - ?)
                    LIMIT 1
                """, (
                    mid, fan_to_use, request.outdoor_db_c - eps,
                    request.outdoor_db_c, diagnostic_esp,
                )).fetchone()
                cooling_diag_esp = (
                    float(cooling_diag_row[0])
                    if cooling_diag_row and cooling_diag_row[0] is not None else None
                )
            else:
                cap_row, flow_row, operating_point_evidence = aligned
                cooling_diag_esp = float(cap_row[2])
            anomaly_excluded = False
            if cap_row is None and has_anomaly_flag:
                anomaly_excluded = self.repository.execute(f"""
                    SELECT 1 FROM {t_cool}
                    WHERE equipment_model_id=? AND fan_speed=?
                      AND indoor_db_c=27 AND indoor_wb_c=19
                      AND COALESCE(is_anomaly, 0)=1
                    ORDER BY (outdoor_db_c < ?), ABS(outdoor_db_c - ?) LIMIT 1
                """, (mid, fan_to_use, request.outdoor_db_c - eps,
                       request.outdoor_db_c)).fetchone() is not None

            cap = cap_row[0] if cap_row else rated_cap
            sens_cap = cap_row[1] if cap_row else 0
            airflow_esp = (
                float(flow_row[0])
                if flow_row and flow_row[0] is not None else None
            )
            airflow_point = float(flow_row[1]) if flow_row and flow_row[1] is not None else None
            if airflow_point is not None and airflow_point <= 0:
                airflow_point = None
            metadata = {
                "equipment_model_id": mid, "model": model, "catalog": label,
                "catalog_prefix": prefix, "fan_speed_requested": request.fan_speed,
                "fan_speed_resolved": fan_to_use, "airflow_cfm": airflow_point,
                "airflow_esp_inwg": airflow_esp,
                "cooling_esp_inwg": cooling_diag_esp,
                "operating_point_aligned": bool(
                    cap_row is not None and flow_row is not None
                    and math.isclose(float(flow_row[0]), float(cap_row[2]),
                                     rel_tol=0.0, abs_tol=1e-6)
                ),
                "cooling_capacity_interpolation": (
                    operating_point_evidence.get("cooling")
                    if operating_point_evidence
                    and operating_point_evidence.get("cooling", {}).get("method") == "linear_bracketed"
                    else None
                ),
                "requested_esp_inwg": request.required_esp,
                "airflow_source": f"{label} airflow-point table" if flow_row else "airflow point unavailable",
                "airflow_provenance": "unverified_catalog_point" if airflow_point is not None else "unknown_unverified",
            }
            if unverified_rooftop_data:
                metadata["performance_data_status"] = "generated_unverified"
            flow = metadata["airflow_cfm"] or 0
            sound_row = self.repository.execute(f"""
                SELECT sound_dba FROM {t_sound}
                WHERE equipment_model_id=? AND fan_speed=?
                ORDER BY (esp_inwg < ?), ABS(esp_inwg - ?) LIMIT 1
            """, (mid, fan_to_use, request.required_esp - eps, request.required_esp)).fetchone()
            sound = sound_row[0] if sound_row else 0
            try:
                heat_row = self.repository.execute(f"""
                    SELECT total_capacity_btuh FROM {t_heat}
                    WHERE equipment_model_id=? AND fan_speed=? AND outdoor_condition=?
                    ORDER BY (esp_inwg < ?), ABS(esp_inwg - ?) LIMIT 1
                """, (mid, fan_to_use, "2/1°C", request.required_esp - eps,
                       request.required_esp)).fetchone()
            except sqlite3.Error:
                heat_row = None
            heat_cap = heat_row[0] if heat_row else 0

            reasons = []
            if fan_fallback_reason:
                reasons.append(fan_fallback_reason)
            if unverified_rooftop_data:
                reasons.append(
                    "Rooftop performance rows are generated estimates and are "
                    "excluded from equipment selection"
                )
            if anomaly_excluded:
                reasons.append("cooling value flagged anomaly and excluded from selection")
            if cap_row and request.required_esp > 0 and cap_row[2] is not None \
                    and cap_row[2] < request.required_esp - 0.005:
                reasons.append(
                    f"catalog data only to {cap_row[2]:.2f} in.wg "
                    f"(required {request.required_esp:.2f}) - verify"
                )
            if request.required_esp > 0:
                if cap_row is None or flow_row is None:
                    reasons.append(
                        "no common ESP operating point exists in both airflow and cooling tables"
                    )
                if maxesp is not None and maxesp < request.required_esp - eps:
                    reasons.append(f"ESP max {maxesp:.2f}")
                if airflow_esp is None:
                    reasons.append(
                        "airflow operating point unavailable at required ESP"
                    )
                elif airflow_esp < request.required_esp - eps:
                    reasons.append(
                        f"airflow data only to {airflow_esp:.2f} in.wg "
                        f"(required {request.required_esp:.2f})"
                    )
                if cooling_diag_esp is None:
                    reasons.append(
                        "cooling operating point unavailable at required ESP"
                    )
                elif cooling_diag_esp < request.required_esp - eps:
                    reasons.append(
                        "cooling operating point below required ESP"
                    )
            ok_cap = (cap >= request.required_capacity if request.required_capacity else True) \
                and not anomaly_excluded
            ok_sens = sens_cap >= request.required_sensible_capacity \
                if request.required_sensible_capacity else True
            ok_flow = flow >= request.required_airflow if request.required_airflow else True
            if request.required_esp > 0:
                ok_esp = (
                    (maxesp is None or maxesp >= request.required_esp - eps)
                    and airflow_esp is not None
                    and airflow_esp >= request.required_esp - eps
                    and cap_row is not None
                    and cap_row[2] is not None
                    and cap_row[2] >= request.required_esp - eps
                )
            else:
                ok_esp = maxesp is None or maxesp >= request.required_esp
                if not ok_esp:
                    reasons.append(f"ESP max {maxesp:.2f}")
            ok_sound = (sound <= request.max_sound_dba) \
                if (request.max_sound_dba > 0 and sound > 0) else True
            ok_heat = heat_cap >= reqh if reqh else True
            if not ok_cap and not anomaly_excluded:
                reasons.append(f"capacity short {request.required_capacity - cap:,.0f}")
            if not ok_sens:
                reasons.append(f"sensible short {request.required_sensible_capacity - sens_cap:,.0f}")
            if not ok_flow:
                reasons.append(f"airflow short {request.required_airflow - flow:,.0f}")
            if not ok_heat:
                reasons.append(f"heating short {reqh - heat_cap:,.0f}")

            ceil_h = (report_builder.parse_dims(indoor_dims) or (0, 0, 0))[1]
            ceil_check = report_builder.check_ceiling_void(
                ceil_h, request.ceiling_void_mm, request.ceiling_clearance_mm,
                request.drain_run_mm
            )
            ok_ceiling = True
            if ceil_check["level"] in ("error", "warn"):
                reasons.append("ceiling void: unit too tall" if ceil_check["level"] == "error"
                               else "ceiling void: tight (see Ceiling Void Check)")
                if ceil_check["level"] == "error" and request.enforce_ceiling:
                    ok_ceiling = False
            ok = (
                ok_cap and ok_sens and ok_flow and ok_esp and ok_sound
                and ok_heat and ok_ceiling and not unverified_rooftop_data
            )
            if ok:
                reasons.append("✅ Meets all requirements")
            score = 0.0
            if request.required_capacity:
                score += max(0.0, (cap - request.required_capacity) / request.required_capacity) * 100
            if request.required_airflow:
                score += max(0.0, (flow - request.required_airflow) / request.required_airflow) * 50
            if request.required_sensible_capacity and sens_cap:
                score += max(0.0, (sens_cap - request.required_sensible_capacity) /
                             request.required_sensible_capacity) * 30
            row = (ok, score, model, klass, cap, sens_cap, flow, power, indoor,
                   outdoor_model, indoor_dims, outdoor_dims, sound, fan_to_use,
                   heat_cap, "; ".join(reasons), label, eer, metadata)
            results.append(self._result(row, mid, model, request, operating_point_evidence))
        return results

    @staticmethod
    def _result(row, model_id, model, request, operating_point_evidence=None):
        source = dict(row[18] or {})
        if operating_point_evidence is not None:
            source["operating_point_evidence"] = operating_point_evidence
        return EquipmentSelectionResult(
            suitable=row[0], score=row[1], model_id=model_id, manufacturer=None,
            model_number=model, capacity=row[4], airflow=row[6], esp=request.required_esp,
            catalog_id=request.catalog_label, source=source, legacy_row=row,
        )
