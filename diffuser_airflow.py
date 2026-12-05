"""Per-diffuser airflow helpers (pure, no GUI).

The Room Designer stores ``DiffuserPlacement.airflow_cfm``; this module holds the
rules for turning user input into those values and for checking them against the
system airflow, so the table widget stays a thin wrapper.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

DEFAULT_TOTAL_TOLERANCE = 0.02  # 2 % of system CFM


def parse_cfm_text(text: object) -> float | None:
    """Parse a table cell into a CFM value.

    Returns 0.0 for an empty cell (meaning "not entered"), the value for a valid
    positive number (thousands separators allowed), and None for anything
    invalid (negative, zero text like "abc", NaN, infinity).
    """
    raw = str(text if text is not None else "").strip().replace(",", "")
    if raw == "":
        return 0.0
    try:
        value = float(raw)
    except ValueError:
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return value


def even_split(total_cfm: float, count: int) -> list[float]:
    """Split ``total_cfm`` equally over ``count`` diffusers (rounded to 0.1)."""
    if count <= 0 or not math.isfinite(total_cfm) or total_cfm <= 0:
        return [0.0] * max(count, 0)
    share = round(total_cfm / count, 1)
    values = [share] * count
    values[-1] = round(total_cfm - share * (count - 1), 1)  # absorb rounding
    return values


def airflow_total_messages(values: Sequence[float], system_cfm: float,
                           tolerance: float = DEFAULT_TOTAL_TOLERANCE
                           ) -> tuple[str, ...]:
    """Return human-readable problems with a per-diffuser airflow list.

    Nothing is reported while no diffuser has a value (equal weighting is in
    use). Once some are entered, missing entries and a total that differs from
    the system airflow by more than ``tolerance`` are reported.
    """
    entered = [v for v in values if math.isfinite(v) and v > 0]
    if not entered:
        return ()
    messages: list[str] = []
    if len(entered) < len(values):
        missing = [f"#{i + 1}" for i, v in enumerate(values)
                   if not (math.isfinite(v) and v > 0)]
        messages.append("Airflow not entered for diffuser " + ", ".join(missing) + ".")
    total = sum(entered)
    if math.isfinite(system_cfm) and system_cfm > 0 and len(entered) == len(values):
        if abs(total - system_cfm) > tolerance * system_cfm:
            messages.append(
                f"Diffuser airflow totals {total:,.0f} CFM but the system airflow "
                f"is {system_cfm:,.0f} CFM.")
    return tuple(messages)
