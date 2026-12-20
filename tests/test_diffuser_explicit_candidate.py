"""An explicitly chosen candidate must be honoured by the layout selection."""
from dataclasses import replace

import pytest

from diffuser_calculator import (
    ANDALOSIA_SUPPLY_4SCD,
    DiffuserModel,
    adjust_option_key,
    option_key,
    rank_options,
    resolve_option_index,
    room_layout_from_geometry,
    select_layout_for_geometry,
    selection_input_signature,
)
from room_geometry import RoomGeometry

# Synthetic, explicitly verified NC/throw fixture for layout-algorithm tests.
# It does not promote production catalog records to verified status.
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
CFM = 396.0
SENSIBLE = 9000.0


@pytest.fixture(scope="module")
def geometry():
    side = 14.1 * FT
    return RoomGeometry.from_vertices(
        [(0, 0), (side, 0), (side, side), (0, side)], 10 * FT)


def _layout(geometry, **kwargs):
    return select_layout_for_geometry(
        geometry, CFM, application="office_priv",
        catalog=TEST_VERIFIED_4SCD, max_dp_inwg=0.20,
        sensible_load_btuh=SENSIBLE, **kwargs)


def _ranked(geometry):
    return rank_options(
        CFM, application="office_priv", catalog=TEST_VERIFIED_4SCD,
        max_dp_inwg=0.20, room=room_layout_from_geometry(geometry),
        sensible_load_btuh=SENSIBLE, top=8)


def test_explicit_multi_diffuser_choice_is_not_replaced_by_best_ranked(geometry):
    ranked = _ranked(geometry)
    multi = next(o for o in ranked if o.qty > 1)
    layout = _layout(geometry, selected_option_key=option_key(multi))
    chosen = layout.selected_model
    assert (chosen.model, chosen.size_label, chosen.qty) == (
        multi.model, multi.size_label, multi.qty)
    assert layout.placed_quantity == multi.qty


def test_every_ranked_candidate_is_honoured(geometry):
    for option in _ranked(geometry):
        layout = _layout(geometry, selected_option_key=option_key(option))
        chosen = layout.selected_model
        assert option_key(chosen) == option_key(option)


def test_legacy_index_still_works(geometry):
    ranked = _ranked(geometry)
    index = next(i for i, o in enumerate(ranked) if o.qty > 1)
    layout = _layout(geometry, selected_option_index=index)
    assert option_key(layout.selected_model) == option_key(ranked[index])


def test_unknown_key_falls_back_to_best_ranked(geometry):
    layout = _layout(geometry, selected_option_key="nope|x|9")
    default = _layout(geometry)
    assert option_key(layout.selected_model) == option_key(default.selected_model)


def test_resolve_option_index_follows_key_when_order_changes(geometry):
    ranked = _ranked(geometry)
    target = ranked[3]
    reordered = list(reversed(ranked))
    assert resolve_option_index(
        reordered, option_key(target), fallback_index=3) == reordered.index(target)


def test_resolve_option_index_missing_key_uses_best_not_stale_index(geometry):
    ranked = _ranked(geometry)
    assert resolve_option_index(ranked, "gone|x|1", fallback_index=4) == 0


def test_resolve_option_index_legacy_clamps_index(geometry):
    ranked = _ranked(geometry)
    assert resolve_option_index(ranked, None, fallback_index=99) == len(ranked) - 1


def test_signature_changes_with_selected_key():
    args = (CFM, SENSIBLE, {"vertices": [], "height_m": 3.0}, "t", "office_priv",
            None, 0.2)
    a = selection_input_signature(*args, selected_option_key="A|1|1")
    b = selection_input_signature(*args, selected_option_key="B|1|3")
    assert a != b
    # The schema is invariant: the candidate keys are always present so a
    # signature written by one caller can be compared with one rebuilt by
    # another.  ``selected_option_index`` stays None when a key is supplied.
    assert a["selected_option_key"] == "A|1|1"
    assert a["selected_option_index"] is None
    assert set(a) == set(b)


def test_signature_schema_is_identical_with_and_without_candidate():
    args = (CFM, SENSIBLE, {"vertices": [], "height_m": 3.0}, "t", "office_priv",
            None, 0.2)
    without_candidate = selection_input_signature(*args)
    with_key = selection_input_signature(*args, selected_option_key="A|1|1")
    with_index = selection_input_signature(*args, selected_option_index=0)
    assert set(without_candidate) == set(with_key) == set(with_index)
    assert without_candidate["selected_option_key"] is None
    assert without_candidate["selected_option_index"] is None
    assert with_index["selected_option_index"] == 0
    # A candidate chosen by key must not compare equal to no candidate at all.
    assert with_key != without_candidate
    # Index 0 is a real candidate, not "no candidate".
    assert with_index != without_candidate



def test_explicit_candidate_outside_default_top_24_is_honoured(geometry):
    expanded = rank_options(
        CFM, application="office_priv", catalog=ANDALOSIA_SUPPLY_4SCD,
        max_dp_inwg=0.20, room=room_layout_from_geometry(geometry),
        sensible_load_btuh=SENSIBLE, top=1000)
    if len(expanded) <= 24:
        pytest.skip("This catalog/geometry does not produce more than 24 candidates.")
    target = expanded[24]
    layout = _layout(geometry, selected_option_key=option_key(target))
    assert layout.selected_model is not None
    assert option_key(layout.selected_model) == option_key(target)


@pytest.mark.parametrize(
    ("key", "delta", "expected"),
    [
        ("4SCD-9|9x9|3", -1, "4SCD-9|9x9|2"),
        ("4SCD-9|9x9|3", 1, "4SCD-9|9x9|4"),
        ("4SCD-9|9x9|1", -1, None),
        ("4SCD-9|9x9|24", 1, None),
        ("invalid", 1, None),
    ],
)
def test_adjust_option_key_changes_only_quantity(key, delta, expected):
    assert adjust_option_key(key, delta) == expected


@pytest.mark.parametrize("max_qty", [0, -1, True, 1.5])
def test_rank_options_rejects_invalid_max_quantity(max_qty):
    with pytest.raises(ValueError, match="max_qty"):
        rank_options(100.0, max_qty=max_qty)


def test_rank_options_returns_no_candidates_when_required_quantity_exceeds_cap():
    # The Table 4 ceiling-height CFM limit requires more than two outlets.
    assert rank_options(
        10_000.0, catalog=ANDALOSIA_SUPPLY_4SCD,
        max_qty=2, top=24,
    ) == []


def test_rank_options_rejects_negative_candidate_limit():
    with pytest.raises(ValueError, match="top"):
        rank_options(CFM, catalog=ANDALOSIA_SUPPLY_4SCD, top=-1)


def test_rank_options_allows_zero_candidate_limit():
    assert rank_options(CFM, catalog=ANDALOSIA_SUPPLY_4SCD, top=0) == []


def test_pressure_compliant_candidate_ranks_ahead_of_lower_quantity_failure():
    pressure_failing_one = DiffuserModel(
        model="PRESSURE-FAIL", kind="round", size_label='12"',
        neck_dia_inch=12, neck_area_ft2=1.0,
        v=(100.0, 1000.0), cfm=(100.0, 1000.0),
        pt=(0.40, 0.40), t100=(15.0, 15.0),
        t50=(10.0, 10.0), t50_back=(10.0, 10.0),
        nc=(25.0, 25.0),
    )
    pressure_compliant_two = DiffuserModel(
        model="PRESSURE-PASS", kind="round", size_label='8"',
        neck_dia_inch=8, neck_area_ft2=0.545,
        v=(100.0, 1000.0), cfm=(50.0, 500.0),
        pt=(0.10, 0.10), t100=(15.0, 15.0),
        t50=(10.0, 10.0), t50_back=(10.0, 10.0),
        nc=(25.0, 25.0),
    )

    ranked = rank_options(
        600.0, catalog=[pressure_failing_one, pressure_compliant_two],
        max_nc=35.0, max_dp_inwg=0.20, max_qty=2, top=10,
    )

    assert ranked[0].model == "PRESSURE-PASS"
    assert ranked[0].qty == 2
    assert ranked[0].pressure_ok
