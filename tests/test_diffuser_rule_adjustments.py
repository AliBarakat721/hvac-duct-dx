import pytest

from diffuser_calculator import (
    ANDALOSIA_SUPPLY_4SCD,
    DiffuserSelection,
    RoomLayout,
    _selection_rank_key,
    evaluate_layout,
    rank_options,
    select_return_diffusers,
)


def _selection(neck_velocity_fpm: float, neck_area_ft2: float) -> DiffuserSelection:
    return DiffuserSelection(
        model="X", size_label="X", qty=2, cfm_per_unit=500.0,
        neck_velocity_fpm=neck_velocity_fpm, neck_area_ft2=neck_area_ft2,
        throw_t50_ft=8.0, throw_t100_ft=4.0, pressure_drop_inwg=0.05,
        nc_estimated=25.0, spacing_max_ft=20.0, wall_offset_ft=8.0)


def test_same_quantity_prefers_neck_velocity_in_preferred_band_over_larger_neck():
    large_slow_neck = _selection(neck_velocity_fpm=320.0, neck_area_ft2=1.5625)
    smaller_throwing_neck = _selection(neck_velocity_fpm=500.0, neck_area_ft2=1.0)
    ranked = sorted([large_slow_neck, smaller_throwing_neck], key=_selection_rank_key)
    assert ranked[0] is smaller_throwing_neck


def test_fewer_diffusers_still_rank_before_preferred_neck_band():
    fewer = _selection(neck_velocity_fpm=320.0, neck_area_ft2=1.5625)
    more = _selection(neck_velocity_fpm=500.0, neck_area_ft2=1.0)
    more.qty = 3
    assert sorted([more, fewer], key=_selection_rank_key)[0] is fewer


def test_preferred_neck_band_does_not_override_pressure_limit():
    in_band_over_pressure = _selection(neck_velocity_fpm=500.0, neck_area_ft2=1.0)
    in_band_over_pressure.pressure_ok = False
    compliant_slow_neck = _selection(neck_velocity_fpm=320.0, neck_area_ft2=1.5625)
    ranked = sorted([in_band_over_pressure, compliant_slow_neck], key=_selection_rank_key)
    assert ranked[0] is compliant_slow_neck


def test_return_area_rounding_noise_does_not_add_a_return():
    side = 800.0 ** 0.5
    assert side * side > 800.0
    assert select_return_diffusers(
        800, "office_open", floor_area_ft2=side * side).quantity == 2


def test_return_quantity_follows_floor_area_when_given():
    assert select_return_diffusers(995, "conference").quantity == 1
    by_area = select_return_diffusers(995, "conference", floor_area_ft2=724.0)
    assert by_area.quantity == 2
    assert by_area.cfm_each == pytest.approx(497.5)
    assert select_return_diffusers(
        995, "conference", floor_area_ft2=724.0,
        max_area_per_return_ft2=800.0).quantity == 1


@pytest.mark.parametrize("kwargs", [
    {"floor_area_ft2": -1.0},
    {"floor_area_ft2": float("nan")},
    {"floor_area_ft2": 724.0, "max_area_per_return_ft2": 0.0},
])
def test_return_area_inputs_are_validated(kwargs):
    with pytest.raises(ValueError):
        select_return_diffusers(995, "conference", **kwargs)


def test_area_limits_are_configurable_and_drive_minimum_quantity():
    room = RoomLayout(room_w_ft=33.5, room_l_ft=21.6, room_h_ft=9.2)
    default = rank_options(995, "conference", ANDALOSIA_SUPPLY_4SCD,
                           room=room, top=24)
    assert min(option.qty for option in default) == 2
    tighter = rank_options(995, "conference", ANDALOSIA_SUPPLY_4SCD,
                           room=room, top=24, max_area_per_diffuser_ft2=200.0)
    assert min(option.qty for option in tighter) == 4
    denser = rank_options(995, "conference", ANDALOSIA_SUPPLY_4SCD,
                          room=room, top=200, min_area_per_diffuser_ft2=30.0)
    assert max(option.qty for option in denser) > max(
        option.qty for option in rank_options(
            995, "conference", ANDALOSIA_SUPPLY_4SCD, room=room, top=200))


def test_evaluate_layout_uses_configured_coverage_limit_in_warning():
    room = RoomLayout(room_w_ft=33.5, room_l_ft=21.6, room_h_ft=9.2)
    positions = [(8.375, 10.8), (25.125, 10.8)]
    selection, _ = evaluate_layout(
        995, positions_ft=positions, room=room, application="conference",
        catalog=ANDALOSIA_SUPPLY_4SCD, top=1, max_area_per_diffuser_ft2=300.0)
    assert any(">300 ft² rule of thumb" in warning for warning in selection.warnings)


@pytest.mark.parametrize("kwargs", [
    {"max_area_per_diffuser_ft2": 0.0},
    {"min_area_per_diffuser_ft2": float("inf")},
    {"max_area_per_diffuser_ft2": 50.0, "min_area_per_diffuser_ft2": 60.0},
])
def test_invalid_area_limits_are_rejected(kwargs):
    room = RoomLayout(room_w_ft=33.5, room_l_ft=21.6, room_h_ft=9.2)
    with pytest.raises(ValueError):
        rank_options(995, "conference", ANDALOSIA_SUPPLY_4SCD, room=room, **kwargs)
