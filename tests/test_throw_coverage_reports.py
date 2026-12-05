import pytest

from diffuser_calculator import (
    THROW_COVERAGE_MIN,
    DiffuserSelection,
    _selection_rank_key,
    throw_coverage_fraction,
)
from diffuser_report import _attach_cad_layout, _position_rows, _supply_bom_rows

SQUARE = [(0.0, 0.0), (20.0, 0.0), (20.0, 20.0), (0.0, 20.0)]


def _sel(qty, coverage, adpi_ok=False):
    return DiffuserSelection(
        model="4SCD-15", size_label='15"', qty=qty, cfm_per_unit=500.0,
        neck_velocity_fpm=500.0, neck_area_ft2=1.2, throw_t50_ft=8.0,
        throw_t100_ft=5.0, pressure_drop_inwg=0.05, nc_estimated=25.0,
        spacing_max_ft=20.0, wall_offset_ft=5.0, adpi_ok=adpi_ok,
        throw_coverage=coverage)


def test_coverage_full_when_module_reaches_walls():
    assert throw_coverage_fraction([(10.0, 10.0)], SQUARE, 10.0) == 1.0


def test_coverage_partial_for_short_throw():
    assert throw_coverage_fraction([(10.0, 10.0)], SQUARE, 5.0) == pytest.approx(
        0.25, abs=0.02)


def test_coverage_counts_only_polygon_floor():
    l_room = [(0, 0), (30, 0), (30, 10), (10, 10), (10, 30), (0, 30)]
    cov = throw_coverage_fraction([(5.0, 5.0), (20.0, 5.0)], l_room, 5.0)
    assert cov == pytest.approx(200 / 500, abs=0.03)


def test_rank_prefers_full_coverage_over_fewer_diffusers():
    sparse, dense = _sel(2, 0.6), _sel(4, 1.0)
    assert dense.throw_coverage >= THROW_COVERAGE_MIN
    assert _selection_rank_key(dense) < _selection_rank_key(sparse)
    better = _sel(3, 0.8)
    assert _selection_rank_key(better) < _selection_rank_key(sparse)


def test_rank_unchanged_when_both_covered():
    assert _selection_rank_key(_sel(2, 1.0)) < _selection_rank_key(_sel(4, 1.0))


def _result():
    return {"system": "S", "model": "4SCD-15", "size": '15"', "qty": 2,
            "cfm_each": 498.0, "t50_ft": 8.4,
            "positions": [(3.28084, 3.28084), (13.12336, 3.28084)]}


def _cad():
    return {
        "diffusers": [
            {"tag": "D1", "x_m": 1.0, "y_m": 1.0, "pattern": "3-way",
             "blank_side_deg": 270},
            {"tag": "D2", "x_m": 4.0, "y_m": 1.0, "pattern": "4-way",
             "blank_side_deg": None},
        ],
        "returns": [{"tag": "R1", "x_m": 2.5, "y_m": 3.0, "size_in": 16}],
    }


def test_cad_layout_splits_three_way_model_and_lists_returns():
    result = _result()
    _attach_cad_layout(result, _cad())
    assert result["model_counts"] == {"3SCD-15": 1, "4SCD-15": 1}
    rows = _supply_bom_rows(result)
    assert [(r[1], r[2]) for r in rows] == [
        ('3SCD-15 (15")', 1), ('4SCD-15 (15")', 1)]
    assert "3-way" in rows[0][0]
    positions = _position_rows(result)
    assert positions[0][3:] == ("3SCD-15", "270° (-Y)")
    assert positions[1][3:] == ("4SCD-15", "—")
    assert positions[2][0] == "R1" and positions[2][3] == "RETURN-CCD-16"


def test_cad_layout_ignored_when_positions_differ():
    result = _result()
    result["positions"] = [(20.0, 20.0), (25.0, 20.0)]
    _attach_cad_layout(result, _cad())
    assert result["model_counts"] == {"4SCD-15": 2}
    assert _supply_bom_rows(result)[0][2] == 2


def test_coverage_exact_for_regular_grid_gaps():
    room = [(0.0, 0.0), (100.0, 0.0), (100.0, 75.0), (0.0, 75.0)]
    grid = [(12.5 + 25 * i, 12.5 + 25 * j) for i in range(4) for j in range(3)]
    assert throw_coverage_fraction(grid, room, 10.3125) == pytest.approx(
        0.825 * 0.825)


def test_grid_coverage_ignores_room_origin():
    from diffuser_calculator import RoomLayout, rank_options

    def top(dx, dy):
        poly = [(dx, dy), (dx + 40.0, dy), (dx + 40.0, dy + 30.0),
                (dx, dy + 30.0)]
        room = RoomLayout(40.0, 30.0, 9.0, polygon_ft=poly)
        return rank_options(1200.0, room=room)[0]

    base, shifted = top(0.0, 0.0), top(250.0, -80.0)
    assert (shifted.model, shifted.qty, shifted.throw_coverage) == (
        base.model, base.qty, base.throw_coverage)


def test_return_rows_use_current_schedule_model():
    result = _result()
    _attach_cad_layout(result, _cad())
    result["return_diffuser"] = {"model": "RETURN-CCD-20", "quantity": 1}
    assert _position_rows(result)[-1][3] == "RETURN-CCD-20"
    result["return_diffuser"]["quantity"] = 2
    assert "re-run Auto-Space" in _position_rows(result)[-1][3]


def test_excel_text_neutralises_formulas():
    from diffuser_report import _excel_text

    assert _excel_text("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert _excel_text("D1") == "D1" and _excel_text(2.5) == 2.5
