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
        airflow_speeds = self.repository.available_speeds(
            airflow_table, model_id
        )
        cooling_speeds = self.repository.available_speeds(
            cooling_table, model_id
        )
        # A selectable speed must have both airflow and cooling operating data.
        available = airflow_speeds & cooling_speeds
        if not available:
            return None, "no common fan speed has both airflow and cooling data"
        if requested_speed == "Any":
            for preferred in ("High", "Medium", "Low"):
                if preferred in available:
                    note = (
                        "" if preferred == "High"
                        else f"fan speed Any resolved to {preferred}; High is not published"
                    )
                    return preferred, note
            selected = sorted(available)[-1]
            return selected, f"fan speed Any resolved to published speed {selected}"
        if requested_speed in available:
            return requested_speed, ""
        return None, (
            f"fan speed {requested_speed} is not published with both airflow "
            "and cooling data; no substitution made"
        )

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
        for field_name, value in (
            ("indoor_db_c", request.indoor_db_c),
            ("indoor_wb_c", request.indoor_wb_c),
            ("outdoor_db_c", request.outdoor_db_c),
        ):
            if (not isinstance(value, (int, float)) or isinstance(value, bool)
                    or not math.isfinite(float(value))):
                raise ValueError(f"A finite design {field_name} is required for catalog selection.")
        if request.heating_load > 0 and (
            not isinstance(request.heating_outdoor_condition, str)
            or not request.heating_outdoor_condition.strip()
        ):
            raise ValueError(
                "An explicit heating outdoor design condition is required when heating load is specified."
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
                results.append(self._result(row, mid, model, request))
                continue

            cap_row = self.repository.execute(f"""
                SELECT total_capacity_btuh, sensible_capacity_btuh, esp_inwg
                FROM {t_cool}
                WHERE equipment_model_id=? AND fan_speed=?
                  AND indoor_db_c=? AND indoor_wb_c=?
                  AND outdoor_db_c>=? AND esp_inwg>=?
                  {anomaly_filter}
                ORDER BY ABS(outdoor_db_c - ?), ABS(esp_inwg - ?) LIMIT 1
            """, (mid, fan_to_use, request.indoor_db_c, request.indoor_wb_c,
                   request.outdoor_db_c - eps, request.required_esp - eps,
                   request.outdoor_db_c, request.required_esp)).fetchone()
            anomaly_excluded = False
            if not cap_row and has_anomaly_flag:
                anomaly_excluded = self.repository.execute(f"""
                    SELECT 1 FROM {t_cool}
                    WHERE equipment_model_id=? AND fan_speed=?
                      AND indoor_db_c=? AND indoor_wb_c=?
                      AND outdoor_db_c>=? AND esp_inwg>=?
                      AND COALESCE(is_anomaly, 0)=1
                    ORDER BY ABS(outdoor_db_c - ?) LIMIT 1
                """, (mid, fan_to_use, request.indoor_db_c, request.indoor_wb_c,
                       request.outdoor_db_c - eps, request.required_esp - eps,
                       request.outdoor_db_c)).fetchone() is not None

            cap = cap_row[0] if cap_row else rated_cap
            sens_cap = cap_row[1] if cap_row else 0
            flow_row = self.repository.execute(f"""
                SELECT esp_inwg, airflow_cfm FROM {t_air}
                WHERE equipment_model_id=? AND fan_speed=? AND esp_inwg>=?
                ORDER BY ABS(esp_inwg - ?) LIMIT 1
            """, (mid, fan_to_use, request.required_esp - eps,
                   request.required_esp)).fetchone()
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
                "cooling_esp_inwg": (
                    float(cap_row[2])
                    if cap_row is not None and cap_row[2] is not None else None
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
                WHERE equipment_model_id=? AND fan_speed=? AND esp_inwg>=?
                ORDER BY ABS(esp_inwg - ?) LIMIT 1
            """, (mid, fan_to_use, request.required_esp - eps, request.required_esp)).fetchone()
            sound = sound_row[0] if sound_row else None
            heat_row = None
            if request.heating_outdoor_condition:
                try:
                    heat_row = self.repository.execute(f"""
                        SELECT total_capacity_btuh FROM {t_heat}
                        WHERE equipment_model_id=? AND fan_speed=? AND outdoor_condition=?
                          AND esp_inwg>=?
                        ORDER BY ABS(esp_inwg - ?) LIMIT 1
                    """, (mid, fan_to_use, request.heating_outdoor_condition,
                           request.required_esp - eps, request.required_esp)).fetchone()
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
                if cap_row is None:
                    reasons.append(
                        "cooling operating point unavailable at required ESP"
                    )
                elif cap_row[2] is None or cap_row[2] < request.required_esp - eps:
                    reasons.append(
                        "cooling operating point below required ESP"
                    )
                elif airflow_esp is not None and abs(
                    airflow_esp - float(cap_row[2])
                ) > 0.005:
                    reasons.append(
                        "airflow and cooling data do not share the same ESP operating point"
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
                    and abs(airflow_esp - float(cap_row[2])) <= 0.005
                )
            else:
                ok_esp = maxesp is None or maxesp >= request.required_esp
                if not ok_esp:
                    reasons.append(f"ESP max {maxesp:.2f}")
            ok_sound = (
                sound is not None and sound <= request.max_sound_dba
                if request.max_sound_dba > 0 else True
            )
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
            results.append(self._result(row, mid, model, request))
        return results

    @staticmethod
    def _result(row, model_id, model, request):
        return EquipmentSelectionResult(
            suitable=row[0], score=row[1], model_id=model_id, manufacturer=None,
            model_number=model, capacity=row[4], airflow=row[6], esp=request.required_esp,
            catalog_id=request.catalog_label, source=row[18], legacy_row=row,
        )
