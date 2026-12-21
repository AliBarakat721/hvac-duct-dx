"""Regression tests for the G02 diffuser-selection review findings."""
import re
from dataclasses import replace

import pytest

from diffuser_calculator import (
    ANDALOSIA_SUPPLY_3SCD,
    ANDALOSIA_SUPPLY_4SCD,
    evaluation_catalog_for_saved_layout,
    diffuser_orientation_records,
    format_report,
    ft_to_m,
    is_fully_compliant,
    option_key,
    performance,
    orient_supply_diffusers,
    rank_options,
    room_layout_from_geometry,
    select_layout_for_geometry,
)
from room_geometry import RoomGeometry
from ui_shell import (
    diffuser_assignment_state,
    diffuser_orientation_summary,
    diffuser_progress_text,
    format_fallback_status,
)

# Synthetic, explicitly verified NC/throw fixture for layout-algorithm tests.
# Production Al-Andalosia square NC bands and throw endpoints remain unverified.
TEST_VERIFIED_4SCD = [
    replace(model, nc=tuple(25.0 for _ in model.v),
            t50=tuple(7.0 if model.neck_dia_inch == 12 else 6.0
                      for _ in model.v),
            t50_back=tuple(7.0 if model.neck_dia_inch == 12 else 6.0
                           for _ in model.v),
            nc_basis_verified=True, throw_basis_verified=True)
    for model in ANDALOSIA_SUPPLY_4SCD
]

FT = 1 / 3.28084
CFM = 444.0
SENSIBLE = 9000.0


@pytest.fixture(scope="module")
def geometry():
    side = 4.3
    return RoomGeometry.from_vertices(
        [(0, 0), (side, 0), (side, side), (0, side)], 3.05)


def _ranked(geometry, top=24):
    return rank_options(
        CFM, application="retail", catalog=TEST_VERIFIED_4SCD,
        max_dp_inwg=0.20, room=room_layout_from_geometry(geometry),
        sensible_load_btuh=SENSIBLE, top=top)


def _non_compliant_triple(geometry):
    return next(
        o for o in _ranked(geometry)
        if o.qty == 3 and o.model == "4SCD-9" and not o.adpi_ok)


def _layout(geometry, option):
    return select_layout_for_geometry(
        geometry, CFM, application="retail", catalog=ANDALOSIA_SUPPLY_4SCD,
        max_dp_inwg=0.20, sensible_load_btuh=SENSIBLE,
        selected_option_key=option_key(option))


def test_explicit_noncompliant_choice_reports_compliant_alternatives(geometry):
    layout = _layout(geometry, _non_compliant_triple(geometry))
    assert layout.success
    assert layout.performance.model == "4SCD-9"
    assert layout.performance.qty == 3
    assert layout.performance.adpi_ok
    assert layout.performance.adpi_ratio <= layout.performance.rationale["tl_band"][1]
    assert len({round(y, 3) for _, y in layout.positions_m}) > 1


def test_warning_and_status_text_have_no_raw_floats(geometry):
    perf = _non_compliant_triple(geometry)
    texts = list(perf.warnings)
    data = {
        "model": perf.model, "size": perf.size_label, "qty": perf.qty,
        "cfm_each": perf.cfm_per_unit, "v_fpm": perf.neck_velocity_fpm,
        "dp_inwg": perf.pressure_drop_inwg, "nc": perf.nc_estimated,
        "t50_ft": perf.throw_t50_ft, "adpi_val": perf.adpi_ratio,
        "adpi_val_min": perf.adpi_ratio_min,
        "rationale": dict(perf.rationale),
        "compliant_alternatives": ["4SCD-12 12×12\" 1 × 444 CFM"],
        "fallback_criteria": {},
    }
    texts.append(format_fallback_status(data))
    for text in texts:
        assert not re.search(r"\d\.\d{5,}", text), text
    assert "Selected Candidate Not Fully Compliant" in texts[-1]


def test_orientation_follows_selected_candidate_not_best_ranked(geometry):
    """4SCD-12 x1 (3.0 m throw) must not be applied to the 4SCD-9 x3 layout."""
    ranked = _ranked(geometry)
    best, chosen = ranked[0], _non_compliant_triple(geometry)
    assert best.throw_t50_ft > chosen.throw_t50_ft
    triple = [(0.72, 2.15), (2.15, 2.15), (3.58, 2.15)]
    chosen_result = orient_supply_diffusers(geometry, triple, chosen)[0]
    assert chosen_result.model == "3SCD-9"
    # Same wall distance, but the single 444 CFM 12" unit throws far further.
    best_result = orient_supply_diffusers(geometry, [triple[0]], best)[0]
    assert "180° wall" in " ".join(best_result.warnings)
    assert best_result.model == "3SCD-12"
    worst_best = float(re.search(
        r"T50/L (\d+\.\d+) >", best_result.warnings[0]).group(1))
    worst_chosen = float(re.search(
        r"T50/L (\d+\.\d+) >", chosen_result.warnings[0]).group(1))
    assert worst_best > 2 * worst_chosen


def test_orientation_rescales_t50_to_placed_count(geometry):
    """Wall ratios must equal the catalog T50 for cfm/placed, not the stored T50."""
    chosen = _non_compliant_triple(geometry)           # 4SCD-9, qty 3, 148 CFM
    total_cfm = chosen.cfm_per_unit * chosen.qty
    three_way = next(m for m in ANDALOSIA_SUPPLY_3SCD
                     if m.neck_dia_inch == 9)
    # Single diffuser in the centre: all four walls are 2.15 m away, and the
    # 4-way jet is converted to a 3-way when T50/L exceeds the band.
    for placed in (1, 2):
        positions = [(0.72 + i * 1.4, 2.15) for i in range(placed)]
        result = orient_supply_diffusers(geometry, positions, chosen)[0]
        per_unit = total_cfm / placed
        expected_t50_m = ft_to_m(
            performance(next(m for m in ANDALOSIA_SUPPLY_4SCD
                             if m.model == "4SCD-9"), per_unit).t50)
        if result.pattern == "4-way":
            dist = {0: 4.3 - positions[0][0], 90: 2.15, 180: positions[0][0],
                    270: 2.15}
            for angle, ratio in result.wall_ratios.items():
                assert ratio == pytest.approx(
                    expected_t50_m / dist[angle], abs=0.01)
        else:
            side = ft_to_m(performance(three_way, per_unit).t50)
            assert side > ft_to_m(chosen.throw_t50_ft) * 0.99
    one = orient_supply_diffusers(geometry, [(2.15, 2.15)], chosen)[0]
    expected = ft_to_m(performance(
        next(m for m in ANDALOSIA_SUPPLY_4SCD if m.model == "4SCD-9"),
        total_cfm).t50)
    # Centre position: equal distance to all four walls, so every ratio is
    # T50(cfm_total) / 2.15 (4-way) -- proves T50 followed the placed count.
    if one.pattern == "4-way":
        assert set(one.wall_ratios.values()) == {
            pytest.approx(expected / 2.15, abs=0.01)}
    assert expected > ft_to_m(chosen.throw_t50_ft)


def test_orientation_uses_load_based_band(geometry):
    chosen = _non_compliant_triple(geometry)
    lo, hi = chosen.rationale["tl_band"]
    assert hi != 1.2 and lo < hi          # load-based, not the static band
    # D1 sits 0.6 m from the 180 deg wall -> T50/L well above the band.
    positions = [(0.6, 2.15), (2.15, 2.15), (3.7, 2.15)]
    result = orient_supply_diffusers(geometry, positions, chosen)[0]
    warning = next(w for w in result.warnings if "toward the 180° wall" in w)
    assert f"> {hi:.2f}" in warning
    assert "> 1.20" not in warning


def test_orientation_no_warning_when_below_load_based_band(geometry):
    """A ratio between the old static 1.2 and the load-based hi is acceptable."""
    chosen = _non_compliant_triple(geometry)
    _, hi = chosen.rationale["tl_band"]
    assert hi > 1.2
    t50_m = ft_to_m(chosen.throw_t50_ft)
    dist = t50_m / ((1.2 + hi) / 2)       # ratio strictly between 1.2 and hi
    # Three outlets (the selected quantity) so T50 is not rescaled.
    result = orient_supply_diffusers(
        geometry, [(dist, 2.15), (2.15, 2.15), (3.7, 2.15)], chosen)[0]
    assert not any("180° wall" in w for w in result.warnings)


def test_orientation_records_are_available_to_page_and_report(geometry):
    chosen = _non_compliant_triple(geometry)
    records = diffuser_orientation_records(
        geometry, [(0.6, 2.15), (2.15, 2.15), (3.7, 2.15)], chosen)
    assert records[0]["pattern"] == "3-way"
    assert records[0]["model"] == "3SCD-9"
    assert records[0]["blank_side_deg"] == 180
    summary = diffuser_orientation_summary(records)
    assert "3-way 3SCD-9" in summary
    assert "blank 180°" in summary
    report = format_report(
        chosen, room_layout_from_geometry(geometry), CFM, "retail", records)
    assert "Air pattern" in report
    assert "blank 180°" in report


def test_is_fully_compliant_requires_every_criterion(geometry):
    ranked = _ranked(geometry)
    good = next(o for o in ranked if o.adpi_ok)
    # Simulate a separately vendor-verified throw curve for this predicate test.
    good.throw_basis_verified = True
    good.throw_data_complete = True
    good.nc_basis_verified = True
    good.adpi_verified = True
    good.verification_status = "verified"
    good.warnings.clear()
    assert is_fully_compliant(good, configured_nc=good.nc_estimated)
    assert not is_fully_compliant(good, configured_nc=good.nc_estimated - 1)
    good.pressure_ok, saved = False, good.pressure_ok
    assert not is_fully_compliant(good, good.nc_estimated)
    good.pressure_ok = saved
    good.warnings.append("Neck velocity 100 FPM outside catalog table")
    assert not is_fully_compliant(good, good.nc_estimated)
    good.warnings[-1] = "CFM/diffuser exceeds Table 4 limit"
    assert not is_fully_compliant(good, good.nc_estimated)
    good.warnings.clear()
    good.adpi_ok = False
    assert not is_fully_compliant(good, good.nc_estimated)


def test_t50_l_screening_without_actual_adpi_verification_is_not_compliant(geometry):
    ranked = _ranked(geometry)
    candidate = next(option for option in ranked if option.adpi_ok)
    candidate.throw_basis_verified = True
    candidate.throw_data_complete = True
    candidate.nc_basis_verified = True
    candidate.adpi_verified = False
    candidate.verification_status = "verified"
    candidate.warnings.clear()

    assert not is_fully_compliant(candidate, configured_nc=candidate.nc_estimated)
    assert candidate.rationale["adpi_verified"] is False


def test_saved_layout_catalog_matches_selected_candidate_only_when_count_equal(
        geometry):
    chosen = _non_compliant_triple(geometry)      # 4SCD-9, qty 3
    same = evaluation_catalog_for_saved_layout(
        ANDALOSIA_SUPPLY_4SCD, chosen, 3)
    assert [m.model for m in same] == ["4SCD-9"]
    different = evaluation_catalog_for_saved_layout(
        ANDALOSIA_SUPPLY_4SCD, chosen, 2)
    assert len(different) == len(ANDALOSIA_SUPPLY_4SCD)
    assert len(evaluation_catalog_for_saved_layout(
        ANDALOSIA_SUPPLY_4SCD, None, 3)) == len(ANDALOSIA_SUPPLY_4SCD)


def test_assignment_state_is_separate_from_compliance():
    compliant = {"success": True, "engineering_compliant": True,
                 "model": "4SCD-12"}
    fallback = {"success": False, "fallback_available": True,
                "engineering_compliant": False, "model": "4SCD-9"}
    accepted = {**fallback, "success": True, "fallback_accepted": True}
    invalid = {"success": False, "status": "invalid_saved_layout"}
    assert diffuser_assignment_state(None) == "none"
    assert diffuser_assignment_state(compliant) == "compliant"
    assert diffuser_assignment_state(fallback) == "review"
    assert diffuser_assignment_state(accepted) == "accepted"
    assert diffuser_assignment_state(invalid) == "review"
    text = diffuser_progress_text([compliant, fallback])
    assert text == "2/2 assigned · 1 compliant · 1 need review"
    assert diffuser_progress_text([fallback]) == (
        "1/1 assigned · 0 compliant · 1 need review")
    assert diffuser_progress_text([None, compliant]).startswith("1/2 assigned")



def test_ashrae_t025_conversion_is_not_treated_as_catalog_t50():
    from catalog_data import DIFFUSER_RULES

    note = DIFFUSER_RULES["R-TL-BAND"]["terminal_velocity_note"].casefold()

    assert "unit conversion only" in note
    assert "does not verify" in note
    assert "no t50 equivalence" in note
