"""Normalization policy tests.

These tests pin the *policy*, not just the code: printed source values are
preserved verbatim, while engineering code reads a predictable canonical form.
The Carrier 718 page-10 evidence (``1/4"``, ``1/4”``, ``3/8”`` in one row) is the
reason the policy exists at all.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from catalog.normalization import (
    canonical_inch,
    canonical_integer,
    canonical_number,
    canonical_text,
    inch_decimal,
    parse_dimensions_mm,
    parse_power_supply,
    strip_inch_glyphs,
)
from catalog.units import (
    cfm_to_m3h,
    fraction_to_decimal_inch,
    inwg_to_pa,
    m3h_to_cfm,
)


@pytest.mark.parametrize(
    "printed",
    ['3/8"', "3/8\u201d", "3/8\u201c", "3/8\u2033", "3/8 in", "3/8 inch", "3/8in"],
)
def test_canonical_inch_collapses_every_inch_spelling(printed):
    assert canonical_inch(printed) == "3/8"


def test_canonical_inch_leaves_non_inch_values_alone():
    assert canonical_inch("R410A") == "R410A"
    assert canonical_inch(None) is None
    assert canonical_inch("") is None


def test_strip_inch_glyphs_does_not_touch_other_characters():
    assert strip_inch_glyphs('1/4" x 3/8\u201d') == "1/4 x 3/8"
    # A letter that merely looks like a quote mark must survive.
    assert strip_inch_glyphs("O'Brien") == "O'Brien"


def test_inch_decimal_is_exact_not_floating_point():
    assert inch_decimal("3/8") == Decimal("0.375")
    assert inch_decimal("1/4") == Decimal("0.25")
    assert fraction_to_decimal_inch("5/8") == Decimal("0.625")


def test_canonical_number_handles_printed_thousands_and_unicode_minus():
    assert canonical_number("24,000") == 24000.0
    assert canonical_number("24 000") == 24000.0
    assert canonical_number("\u22125.5") == -5.5
    assert canonical_number("0.30") == 0.30
    assert canonical_number("") is None
    assert canonical_number("n/a") is None


def test_canonical_integer_rejects_fractions():
    assert canonical_integer("1") == 1
    assert canonical_integer("3.0") == 3
    assert canonical_integer("3.5") is None


def test_canonical_text_normalizes_unicode_and_whitespace():
    assert canonical_text("  Carrier\u00a0  QDMT  ") == "Carrier QDMT"
    assert canonical_text("") is None


def test_parse_power_supply_splits_range_phase_frequency():
    parsed = parse_power_supply("220-240/1/50")
    assert parsed == {
        "voltage_min_v": 220.0,
        "voltage_max_v": 240.0,
        "phase": 1,
        "frequency_hz": 50.0,
    }


def test_parse_power_supply_omits_missing_parts_instead_of_zeroing_them():
    assert parse_power_supply("230") == {"voltage_v": 230.0}
    assert parse_power_supply("") == {}
    assert parse_power_supply(None) == {}


def test_parse_dimensions_mm_accepts_multipliers_and_trailing_unit():
    assert parse_dimensions_mm("1000 x 250 x 700 mm") == (1000.0, 250.0, 700.0)
    assert parse_dimensions_mm("1200\u00d7300\u00d7800") == (1200.0, 300.0, 800.0)
    assert parse_dimensions_mm("not a size") is None


def test_unit_conversions_round_trip():
    assert m3h_to_cfm(cfm_to_m3h(1000.0)) == pytest.approx(1000.0)
    assert inwg_to_pa(0.5) == pytest.approx(124.544455)
