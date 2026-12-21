"""Normalized, traceable records for the diffuser tables currently used by HVAC Duct DX.

The legacy arrays in :mod:`catalog_data` remain the calculation source during
this audit. This module converts those arrays into point records with explicit
geometry, throw direction, units, source pages, acoustic basis, and verification
status. It deliberately does not treat absent vendor values as measured data.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Iterable

import catalog_data as _data


@dataclass(frozen=True)
class DiffuserOperatingPoint:
    """One vendor-table operating point for a particular diffuser direction."""

    model_id: str
    family: str
    face_shape: str
    face_size: str
    neck_shape: str
    neck_size: str
    throw_direction: str
    airflow_cfm: float | None
    calculator_airflow_cfm: float | None
    neck_velocity_fpm: float
    total_pressure_inwg: float
    throw_min_ft: float | None
    throw_max_ft: float | None
    nc_label: str
    nc_numeric: float | None
    sound_power_lwa_db_a: float | None
    acoustic_basis: str
    printed_page: int
    verification_status: str
    notes: str
    directional_flow_cfm_each: float | None = None
    catalog_ak_raw_ft2: float | None = None
    calculator_ak_ft2: float | None = None
    airflow_basis: str = "catalog_table_reported"
    source_document: str = "diffuser.pdf"
    source_sha256: str = "c480f40b21f2ee589adf47dd92a50c1212ec4214b8de3e284df6e978d9f41d09"
    throw_data_complete: bool = True
    directional_flow_cfm_each_expected: float | None = None
    directional_flow_balance_ok: bool | None = None
    nc_basis_verified: bool = False
    throw_basis_verified: bool = False
    nc_numeric_is_upper_bound: bool = False
    pressure_basis: str = "total"
    static_pressure_signed_inwg: float | None = None
    static_pressure_magnitude_inwg: float | None = None
    static_pressure_sign_convention: str | None = None
    static_pressure_basis_verified: bool = False


@dataclass(frozen=True)
class CatalogValidationIssue:
    """A concrete integrity problem found while validating a vendor table."""

    model_id: str
    field: str
    message: str
    severity: str = "ERROR"


@dataclass(frozen=True)
class CircularSelectionGuideRow:
    """Metric CCD sizing-guide row; kept distinct from the p.6 CFM table."""

    model_id: str
    size_in: int
    max_flow_m3h: float
    min_flow_m3h: float
    effective_area_m2: float
    c_mm: float
    c1_mm: float
    c2_mm: float
    lwa_max_db_a_label: str
    lwa_min_db_a_label: str
    lwnc_max_label: str
    lwnc_min_label: str
    printed_page: int
    verification_status: str
    notes: str


@dataclass(frozen=True)
class CeilingSelectionLimit:
    """Catalog page 5's ceiling-height airflow and supply-ΔT guide."""

    ceiling_height_ft: float
    max_airflow_cfm_per_diffuser: float
    max_supply_delta_t_f: float
    printed_page: int
    verification_status: str
    notes: str


# Page 11's 4SCD table explicitly lists airflow per outlet side. Preserve the
# printed values verbatim, including the 15x15 / 500 FPM value 159 CFM, which
# conflicts with the printed 780 CFM total (4 x 159 = 636 CFM).
_4SCD_SIDE_CFM = {
    6: (13, 19, 25, 32, 38, 44, 50, 57),
    9: (28, 42, 56, 70, 84, 98, 112, 126),
    12: (50, 75, 100, 125, 150, 175, 200, 225),
    15: (78, 117, 156, 159, 235, 273, 312, 351),
    18: (113, 169, 225, 281, 338, 394, 450, 507),
    21: (153, 229, 306, 382, 459, 535, 612, 689),
    24: (200, 300, 400, 500, 600, 700, 800, 900),
}

# Total-flow entries as printed in the 4SCD and 3SCD tables (pp.11 and 14).
# They are not replaced with geometric-area × velocity values; the difference
# is retained as an audit signal because the table's AK definition is unclear.
_SQUARE_VENDOR_CFM = _data.SQUARE_VENDOR_CFM
_SQUARE3_SIDE_A_CFM = _data.SQUARE3_SIDE_A_CFM

# The catalogue copy exposes only integer-part AK transcription (18x18 reads
# "2 0"). Decimal AK values are not established; legacy metadata is audit-only.
_SQUARE_AK_RAW_FT2: dict[int, float] = {}

_THROW_NOTE = (
    "Vendor throw endpoint/terminal-velocity definitions are inconsistent; "
    "range endpoints are retained as printed and are not asserted to be T100/T50."
)
_SQUARE_ACOUSTIC_NOTE = (
    "NC is represented only by the vendor's colour band; its legend references "
    "room attenuation, so this is not a room NC calculation."
)


def _nc_value_label(value: float) -> tuple[str, float]:
    if value < 20:
        # Treat the printed "<20" rating as a conservative numeric upper bound
        # for screening, not as a measured NC of exactly 20.
        return "<20", 20.0
    return f"{value:g}", float(value)


def operating_points() -> tuple[DiffuserOperatingPoint, ...]:
    """Return normalized points for supply CCD, return CCD, 4SCD, and 3SCD.

    Only diffuser families currently represented by the calculator are included.
    Rectangular 1/2/3/4-way and round-neck 4CCD tables remain unsupported and
    are documented separately rather than silently being mapped to square models.
    """
    records: list[DiffuserOperatingPoint] = []

    # Circular supply table: printed page 6.
    for size, row in sorted(_data.CCD.items()):
        for index, velocity in enumerate(_data.VC):
            nc_label, nc_numeric = _nc_value_label(row["nc"][index])
            throw_min, throw_max = row["th"][index]
            records.append(DiffuserOperatingPoint(
                model_id=f"CCD-{size}", family="CCD-supply",
                face_shape="circular", face_size=f'{size} in diameter',
                neck_shape="circular", neck_size=f'{size} in diameter',
                throw_direction="radial-horizontal", airflow_cfm=float(row["cfm"][index]),
                calculator_airflow_cfm=float(row["cfm"][index]),
                neck_velocity_fpm=float(velocity),
                total_pressure_inwg=float(row["pt"][index]),
                throw_min_ft=float(throw_min), throw_max_ft=float(throw_max),
                nc_label=nc_label, nc_numeric=nc_numeric,
                sound_power_lwa_db_a=None,
                acoustic_basis="NC based on 10 dB room attenuation at 10 ft; source p.3",
                nc_basis_verified=True,
                nc_numeric_is_upper_bound=(nc_label == "<20"),
                printed_page=6, verification_status="transcribed_needs_vendor_confirmation",
                notes=_THROW_NOTE,
            ))

    # Circular return table: printed page 7; the table contains no throw values.
    for size, row in sorted(_data.RETURN_CCD.items()):
        for index, velocity in enumerate(_data.RETURN_VELOCITY_FPM):
            nc_label, nc_numeric = _nc_value_label(row["nc"][index])
            records.append(DiffuserOperatingPoint(
                model_id=f"RETURN-CCD-{size}", family="CCD-return",
                face_shape="circular", face_size=f'{size} in diameter',
                neck_shape="circular", neck_size=f'{size} in diameter',
                throw_direction="return-no-throw-data",
                # p.7 has no CFM or verified AK column. Neck area is not AK;
                # do not derive airflow from gross area × velocity.
                airflow_cfm=None,
                calculator_airflow_cfm=None,
                neck_velocity_fpm=float(velocity),
                total_pressure_inwg=None,
                throw_min_ft=None, throw_max_ft=None,
                nc_label=nc_label, nc_numeric=nc_numeric,
                sound_power_lwa_db_a=None,
                acoustic_basis="Return NC table; room attenuation basis requires source confirmation",
                nc_basis_verified=True,
                nc_numeric_is_upper_bound=(nc_label == "<20"),
                pressure_basis="static",
                static_pressure_signed_inwg=-float(row["pt"][index]),
                static_pressure_magnitude_inwg=float(row["pt"][index]),
                static_pressure_sign_convention="negative_gauge_magnitude",
                static_pressure_basis_verified=False,
                printed_page=7, verification_status="transcribed_needs_vendor_confirmation",
                notes=("Return table provides no throw or printed CFM column. Airflow is unavailable "
                       "because the required effective-area/AK basis is not established."),
                airflow_basis="not_published_no_verified_ak",
            ))

    # Square/rectangular ceiling-diffuser performance tables use shared velocity
    # and pressure columns, but only square 4-way and 3-way data are in the app.
    for size, row in sorted(_data.SQUARE.items()):
        for index, velocity in enumerate(_data.VEL8):
            total_cfm = float(_SQUARE_VENDOR_CFM[size][index])
            calculator_cfm = float(row["cfm"][index])
            for family, throw_key, band_key, page in (
                ("4SCD", "th4", "band4", 11),
                ("3SCD", "tha", "band3", 14),
            ):
                throws = row[throw_key][index]
                if family == "4SCD":
                    directions = (("each-of-4-sides", throws),)
                else:
                    directions = (
                        ("a", row["tha"][index]),
                        ("b", row["thb"][index]),
                    )
                for direction, direction_throw in directions:
                    side_flow = (
                        float(_4SCD_SIDE_CFM[size][index])
                        if family == "4SCD" and size in _4SCD_SIDE_CFM
                        else (
                            float(_SQUARE3_SIDE_A_CFM[size][index])
                            if family == "3SCD" and direction == "a"
                            else None
                        )
                    )
                    band = int(row[band_key][index])
                    nc_label = (
                        "dB(A) source column; not NC" if family == "3SCD"
                        else ("≤20", "≤30", "≤40", ">40")[band]
                    )
                    note = _SQUARE_ACOUSTIC_NOTE + " " + _THROW_NOTE
                    if family == "3SCD":
                        note += " SCD 3 acoustic data are dB(A), not NC; airflow units and throw terminal velocity remain unverified."
                    if side_flow is None and family == "4SCD":
                        note += " Per-side airflow was not transcribed for this size."
                    if family == "3SCD":
                        note += (
                            " The source table provides side-a airflow only; the "
                            "second throw range is not explicitly labelled by direction "
                            "and side-b airflow is absent. Full three-way performance "
                            "remains unverified."
                        )
                    expected_side_flow = (
                        total_cfm / 4.0 if family == "4SCD" else None
                    )
                    flow_balance_ok = (
                        abs(side_flow * 4 - total_cfm) <= 5.0
                        if family == "4SCD" and side_flow is not None else None
                    )
                    if family == "4SCD" and side_flow is not None and flow_balance_ok is False:
                        delta = abs(side_flow * 4 - total_cfm)
                        note += (
                            f" SOURCE ANOMALY: printed per-side CFM {side_flow:g} x 4 "
                            f"differs from printed total {total_cfm:g} CFM by {delta:g} CFM; "
                            f"equal-split arithmetic would be {expected_side_flow:g} CFM/side. "
                            "Raw vendor value is retained; vendor confirmation required."
                        )
                    records.append(DiffuserOperatingPoint(
                        model_id=f"{family}-{size}", family=family,
                        face_shape="square", face_size=f'{size} x {size} in',
                        neck_shape="square", neck_size=f'{size} x {size} in',
                        throw_direction=direction,
                        airflow_cfm=total_cfm,
                        calculator_airflow_cfm=calculator_cfm,
                        neck_velocity_fpm=float(velocity),
                        total_pressure_inwg=float(_data.PT8[index]),
                        throw_min_ft=float(direction_throw[0]),
                        throw_max_ft=float(direction_throw[1]),
                        nc_label=nc_label, nc_numeric=None,
                        sound_power_lwa_db_a=None,
                        acoustic_basis=(
                            "SCD 3 dB(A) column; not NC; measurement basis unverified"
                            if family == "3SCD" else
                            "Vendor colour-coded NC band; numeric NC and test basis unavailable"
                        ),
                        printed_page=page,
                        verification_status=(
                            "transcribed_needs_vendor_confirmation"
                            if family == "4SCD" else "transcribed_directional_basis_incomplete"
                        ),
                        notes=(note + (
                            f" Legacy calculator airflow differs from printed total by "
                            f"{abs(calculator_cfm - total_cfm):g} CFM; vendor table value is retained here."
                            if calculator_cfm != total_cfm else "")),
                        directional_flow_cfm_each=side_flow,
                        catalog_ak_raw_ft2=(
                            _SQUARE_AK_RAW_FT2.get(size) if family == "4SCD" else None
                        ),
                        calculator_ak_ft2=(
                            float(row["AK"])
                            if family == "4SCD" and row.get("AK") is not None else None
                        ),
                        throw_data_complete=(family != "3SCD"),
                        directional_flow_cfm_each_expected=expected_side_flow,
                        directional_flow_balance_ok=flow_balance_ok,
                    ))

    return tuple(records)


def circular_selection_guide() -> tuple[CircularSelectionGuideRow, ...]:
    """Return the separate SI sizing guide printed on page 8 of diffuser.pdf."""
    raw_rows = (
        (6, 290, 70, .009, 146, 234, 298, "40", "<20", "31", "<20"),
        (8, 430, 110, .016, 197, 285, 349, "40", "<20", "33", "<20"),
        (10, 650, 180, .026, 248, 336, 400, "40", "<20", "34", "<20"),
        (12, 830, 290, .038, 299, 387, 451, "40", "<20", "35", "<20"),
        (14, 1080, 395, .054, 349, 437, 501, "40", "<20", "35", "<20"),
        (16, 1295, 505, .073, 400, 488, 552, "40", "<20", "36", "<20"),
        (18, 1585, 650, .096, 451, 539, 603, "40", "<20", "37", "<20"),
        (20, 1800, 790, .115, 502, 590, 654, "40", "<20", "37", "<20"),
    )
    return tuple(CircularSelectionGuideRow(
        model_id=f"CCD-{size}-SI-guide", size_in=size,
        max_flow_m3h=float(max_flow), min_flow_m3h=float(min_flow),
        effective_area_m2=float(effective_area), c_mm=float(c),
        c1_mm=float(c1), c2_mm=float(c2),
        lwa_max_db_a_label=lwa_max, lwa_min_db_a_label=lwa_min,
        lwnc_max_label=lwnc_max, lwnc_min_label=lwnc_min,
        printed_page=8, verification_status="transcribed_needs_vendor_confirmation",
        notes=("Separate SI sizing guide: maximum flow assumes LwA 40 dB(A); "
               "minimum flow guidance requires effective discharge velocity >=2 m/s. "
               "Do not merge with the page 6 performance table without reconciliation."),
    ) for (size, max_flow, min_flow, effective_area, c, c1, c2,
           lwa_max, lwa_min, lwnc_max, lwnc_min) in raw_rows)


def ceiling_selection_limits() -> tuple[CeilingSelectionLimit, ...]:
    """Return page 5 limits as rows; interpolation is a separate rule."""
    return tuple(CeilingSelectionLimit(
        ceiling_height_ft=float(height),
        max_airflow_cfm_per_diffuser=float(values[0]),
        max_supply_delta_t_f=float(values[1]),
        printed_page=5,
        verification_status="transcribed_needs_vendor_confirmation",
        notes="Catalog table; implementation interpolates between listed heights.",
    ) for height, values in sorted(_data.CEILING_TABLE.items()))


def validate_operating_points(
    records: Iterable[DiffuserOperatingPoint] | None = None,
) -> tuple[CatalogValidationIssue, ...]:
    """Validate ordering, aligned point data, and declared 4SCD flow balance.

    The flow-balance check permits 5 CFM total error for source-table rounding;
    it never fabricates directional flow for families where the source data are
    absent. Throw ranges are checked for ordering but not interpreted as T100/T50.
    """
    points = tuple(operating_points() if records is None else records)
    issues: list[CatalogValidationIssue] = []
    groups: dict[tuple[str, str], list[DiffuserOperatingPoint]] = {}
    ids: set[tuple[str, str, float]] = set()
    for point in points:
        key = (point.model_id, point.throw_direction)
        groups.setdefault(key, []).append(point)
        point_id = (*key, point.neck_velocity_fpm)
        if point_id in ids:
            issues.append(CatalogValidationIssue(point.model_id, "velocity", "duplicate operating point"))
        ids.add(point_id)
        if not point.source_document:
            issues.append(CatalogValidationIssue(
                point.model_id, "source_document", "missing source document"))
        if (len(point.source_sha256) != 64
                or any(char not in "0123456789abcdef" for char in point.source_sha256)):
            issues.append(CatalogValidationIssue(
                point.model_id, "source_sha256", "must be a lowercase SHA-256 digest"))
        if not point.nc_basis_verified:
            issues.append(CatalogValidationIssue(
                point.model_id, "nc_basis_verified",
                "manufacturer NC basis has not been independently confirmed",
                severity="WARNING"))
        if not point.throw_basis_verified:
            issues.append(CatalogValidationIssue(
                point.model_id, "throw_basis_verified",
                "published throw endpoints are not confirmed as T50/T100 ratings",
                severity="WARNING"))
        if point.nc_numeric_is_upper_bound and (
                point.nc_label != "<20" or point.nc_numeric != 20.0):
            issues.append(CatalogValidationIssue(
                point.model_id, "nc_numeric_is_upper_bound",
                "a <20 upper bound must be represented as numeric 20.0"))
        if point.nc_label == "<20" and not point.nc_numeric_is_upper_bound:
            issues.append(CatalogValidationIssue(
                point.model_id, "nc_numeric_is_upper_bound",
                "printed <20 NC must retain the conservative 20.0 upper-bound flag"))
        if not point.throw_data_complete:
            issues.append(CatalogValidationIssue(
                point.model_id, "throw_data_complete",
                "full directional throw evidence is incomplete",
                severity="WARNING"))
        numeric_fields = (
            ("airflow_cfm", point.airflow_cfm, True),
            ("neck_velocity_fpm", point.neck_velocity_fpm, True),
            ("total_pressure_inwg", point.total_pressure_inwg, False),
            ("static_pressure_magnitude_inwg", point.static_pressure_magnitude_inwg, False),
            ("calculator_airflow_cfm", point.calculator_airflow_cfm, True),
            ("directional_flow_cfm_each", point.directional_flow_cfm_each, False),
            ("directional_flow_cfm_each_expected", point.directional_flow_cfm_each_expected, False),
            ("catalog_ak_raw_ft2", point.catalog_ak_raw_ft2, True),
            ("calculator_ak_ft2", point.calculator_ak_ft2, True),
            ("throw_min_ft", point.throw_min_ft, False),
            ("throw_max_ft", point.throw_max_ft, False),
            ("nc_numeric", point.nc_numeric, False),
        )
        finite_values: dict[str, float] = {}
        for field_name, value, strictly_positive in numeric_fields:
            if value is None:
                continue
            try:
                numeric_value = float(value)
            except (TypeError, ValueError, OverflowError):
                numeric_value = math.nan
            valid = (
                not isinstance(value, bool)
                and math.isfinite(numeric_value)
                and (numeric_value > 0 if strictly_positive else numeric_value >= 0)
            )
            if not valid:
                qualifier = "finite and positive" if strictly_positive else "finite and non-negative"
                issues.append(CatalogValidationIssue(
                    point.model_id, field_name, f"must be {qualifier}"))
            else:
                finite_values[field_name] = numeric_value
        if point.pressure_basis == "total" and point.total_pressure_inwg is None:
            issues.append(CatalogValidationIssue(point.model_id, "total_pressure_inwg", "total pressure is missing"))
        elif point.pressure_basis == "static":
            if point.static_pressure_magnitude_inwg is None:
                issues.append(CatalogValidationIssue(point.model_id, "static_pressure_magnitude_inwg", "static pressure magnitude is missing"))
            if point.static_pressure_signed_inwg is not None and point.static_pressure_signed_inwg > 0:
                issues.append(CatalogValidationIssue(point.model_id, "static_pressure_signed_inwg", "return static pressure must retain its negative gauge sign"))
        else:
            issues.append(CatalogValidationIssue(point.model_id, "pressure_basis", "must be total or static"))
        if point.airflow_cfm is None and point.airflow_basis != "not_published_no_verified_ak":
            issues.append(CatalogValidationIssue(
                point.model_id, "airflow_cfm",
                "missing airflow must have an explicit unsupported-basis status"))
        if ("throw_min_ft" in finite_values and "throw_max_ft" in finite_values
                and finite_values["throw_max_ft"] < finite_values["throw_min_ft"]):
            issues.append(CatalogValidationIssue(point.model_id, "throw", "invalid throw range"))
        if isinstance(point.printed_page, bool) or point.printed_page < 1:
            issues.append(CatalogValidationIssue(
                point.model_id, "printed_page", "must be a positive printed page number"))

    for (model_id, _direction), group in groups.items():
        ordered = sorted(group, key=lambda item: item.neck_velocity_fpm)
        velocities = [item.neck_velocity_fpm for item in ordered]
        if any(right <= left for left, right in zip(velocities, velocities[1:])):
            issues.append(CatalogValidationIssue(model_id, "neck_velocity_fpm", "must be strictly increasing and unique"))
        flows = [item.airflow_cfm for item in ordered]
        if any(value is None for value in flows):
            if not all(value is None for value in flows):
                issues.append(CatalogValidationIssue(
                    model_id, "airflow_cfm",
                    "airflow is missing for only part of this operating curve"))
        elif any(right <= left for left, right in zip(flows, flows[1:])):
            issues.append(CatalogValidationIssue(model_id, "airflow_cfm", "must be strictly increasing"))
        pressures = [item.total_pressure_inwg if item.pressure_basis == "total" else item.static_pressure_magnitude_inwg for item in ordered]
        if all(value is not None for value in pressures) and any(right < left for left, right in zip(pressures, pressures[1:])):
            field_name = "total_pressure_inwg" if ordered[0].pressure_basis == "total" else "static_pressure_magnitude_inwg"
            issues.append(CatalogValidationIssue(model_id, field_name, "pressure magnitude decreases as velocity increases"))

    for point in points:
        if point.catalog_ak_raw_ft2 is None and point.calculator_ak_ft2 is not None:
            issues.append(CatalogValidationIssue(point.model_id, "AK", "legacy AK metadata exists but the catalogue copy does not establish a verified decimal AK; do not use it as effective area", severity="WARNING"))
        if (point.catalog_ak_raw_ft2 is not None
                and point.calculator_ak_ft2 is not None
                and point.catalog_ak_raw_ft2 != point.calculator_ak_ft2):
            issues.append(CatalogValidationIssue(
                point.model_id, "AK",
                f"printed AK {point.catalog_ak_raw_ft2:g} ft² differs from "
                f"legacy metadata {point.calculator_ak_ft2:g} ft²",
                severity="WARNING",
            ))
        if (point.calculator_airflow_cfm is not None
                and point.calculator_airflow_cfm != point.airflow_cfm):
            issues.append(CatalogValidationIssue(
                point.model_id, "calculator_airflow_cfm",
                f"legacy calculator value {point.calculator_airflow_cfm:g} CFM differs from "
                f"printed table value {point.airflow_cfm:g} CFM",
                severity="WARNING",
            ))
        if point.directional_flow_cfm_each is None:
            continue
        if point.family == "3SCD":
            if point.throw_direction != "a":
                issues.append(CatalogValidationIssue(
                    point.model_id, "directional_flow_cfm_each",
                    "3SCD side-b airflow is not published"))
            else:
                issues.append(CatalogValidationIssue(
                    point.model_id, "directional_flow_cfm_each",
                    "3SCD side-a flow is transcribed; side-b is absent so total directional balance cannot be verified",
                    severity="WARNING"))
            continue
        if point.family != "4SCD":
            issues.append(CatalogValidationIssue(
                point.model_id, "directional_flow_cfm_each",
                "unexpected directional flow for non-square directional diffuser"))
            continue
        difference = abs(4 * point.directional_flow_cfm_each - point.airflow_cfm)
        if difference > 5:
            issues.append(CatalogValidationIssue(
                point.model_id, "directional_flow_cfm_each",
                f"printed per-side CFM {point.directional_flow_cfm_each:g} x 4 differs "
                f"from printed total {point.airflow_cfm:g} CFM by {difference:g} CFM; "
                "raw value is preserved and requires vendor confirmation",
                severity="WARNING",
            ))
            continue
        if 0 < difference <= 5:
            issues.append(CatalogValidationIssue(
                point.model_id, "directional_flow_cfm_each",
                f"rounded side totals differ from printed total by {difference:g} CFM (within 5 CFM audit tolerance)",
                severity="WARNING",
            ))
        if difference > 5:
            issues.append(CatalogValidationIssue(
                point.model_id, "directional_flow_cfm_each",
                f"four sides sum to {4 * point.directional_flow_cfm_each:g} CFM, "
                f"not total {point.airflow_cfm:g} CFM (difference {difference:g} CFM; tolerance 5 CFM)",
            ))
    return tuple(dict.fromkeys(issues))


def cfm_balance_issue(
    total_cfm: float,
    directional_flows_cfm: Iterable[float],
    *,
    tolerance_cfm: float = 5.0,
) -> str | None:
    """Return a diagnostic when available directional flow does not reconcile."""
    flows = tuple(float(value) for value in directional_flows_cfm)
    if total_cfm <= 0 or not flows or any(value < 0 for value in flows):
        return "total and directional flows must be positive/non-negative values"
    delta = abs(sum(flows) - total_cfm)
    if delta > tolerance_cfm:
        return f"directional flow sum differs from total by {delta:g} CFM"
    return None
