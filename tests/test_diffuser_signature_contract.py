"""Regression tests for the diffuser-selection signature contract.

The original defect was an asymmetric signature schema.  Writers in ``main.py``
called :func:`diffuser_calculator.selection_input_signature` with the chosen
candidate (``selected_option_index`` / ``selected_option_key``) and therefore
emitted nine keys.  Readers in ``diffuser_report.py`` and ``ui_shell.py`` called
the same function without the candidate and emitted seven keys.  Because
:func:`selection_signatures_match` is a strict ``==`` comparison, a stored
selection could never match a reconstructed one.  The Diffuser Selection tab
recalculated on every visit and reports replaced the user's approved diffuser
with a freshly ranked default.

The fix makes the schema invariant (the candidate keys are always present) and
routes every reader through
:func:`diffuser_calculator.selection_signature_from_stored`, which feeds the
stored candidate identity back into the signature.

These tests cover:

A. Signature consistency between writers and readers.
B. Cache invalidation when any engineering input changes.
C. Selection preservation across tab refresh.
D. Report reuse of a valid saved selection.
E. Project save/reopen round trip (the user-visible regression).
"""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from diffuser_calculator import (  # noqa: E402
    ft_to_m,
    selection_input_signature,
    selection_signature_from_stored,
    selection_signatures_match,
)
from diffuser_report import _solve_supply_diffuser  # noqa: E402
from room_geometry import RoomGeometry  # noqa: E402

CFM = 1000.0
SENSIBLE = 9000.0
TYPE_LABEL = "Circular (CCD)"
APP_KEY = "office_priv"
MAX_DP = 0.20
DEFAULT_MODEL = "CCD-24"
DEFAULT_SIZE = '24"'
DEFAULT_KEY = f"{DEFAULT_MODEL}|{DEFAULT_SIZE}|1"
_DEFAULT_KEY = object()


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


# ── helpers ──────────────────────────────────────────────────────────────────

def _geometry_signature(width_ft=20.0, length_ft=20.0, height_ft=10.0):
    """Rectangular room signature in the exact shape the readers build."""
    return {
        "vertices": [
            [0.0, 0.0],
            [ft_to_m(width_ft), 0.0],
            [ft_to_m(width_ft), ft_to_m(length_ft)],
            [0.0, ft_to_m(length_ft)],
        ],
        "height_m": ft_to_m(height_ft),
    }


def _signature(total_cfm=CFM, sensible=SENSIBLE, geometry=None,
               type_label=TYPE_LABEL, application=APP_KEY, max_nc=None,
               max_dp=MAX_DP, index=0, key=DEFAULT_KEY):
    """Writer-style signature (the calculation path supplies the candidate)."""
    return selection_input_signature(
        total_cfm, sensible, geometry if geometry is not None else _geometry_signature(),
        type_label, application, max_nc, max_dp, index, key)


def _item(**overrides):
    """A minimal but fully valid cart item."""
    item = {
        "system": "SYS-1",
        "model": "TEST-MODEL",
        "catalog": "TEST-CATALOG",
        "class_kbtu": 10,
        "total_btu": 10000,
        "sensible_btu": SENSIBLE,
        "cfm": CFM,
        "esp": 0.0,
        "outdoor": 95.0,
        "fan": "High",
        "status": "Selected",
        "equipment_airflow_cfm": CFM,
        "available_unit_cfm": CFM,
        "floor_area_ft2": 400.0,
        "room_w_ft": 20.0,
        "room_l_ft": 20.0,
        "room_h_ft": 10.0,
    }
    item.update(overrides)
    return item


def _stored_selection(model=DEFAULT_MODEL, size_label=DEFAULT_SIZE, qty=1, *,
                      key=_DEFAULT_KEY, index=0, **overrides):
    """A stored selection whose signature is self-consistent with its fields."""
    selection = {
        "success": True,
        "status": "valid",
        "fallback_accepted": False,
        "model": model,
        "size": size_label,
        "qty": qty,
        "cfm_each": CFM / qty,
        "v_fpm": 500.0,
        "dp_inwg": 0.08,
        "nc": 30,
        "t50_ft": 15.0,
        "t100_ft": 25.0,
        "ach": 6.0,
        "adpi_pass": True,
        "adpi_val": 1.0,
        "adpi_val_min": 0.8,
        "positions": [(10.0, 10.0)],
        "positions_m": [(ft_to_m(10.0), ft_to_m(10.0))],
        "room_w_ft": 20.0,
        "room_l_ft": 20.0,
        "room_h_ft": 10.0,
        "type_label": TYPE_LABEL,
        "app_key": APP_KEY,
        "max_nc": None,
        "max_dp": MAX_DP,
        "selected_option_index": index,
        "selected_option_key": (
            f"{model}|{size_label}|{qty}" if key is _DEFAULT_KEY else key),
        "warnings": [],
        "rationale": {},
    }
    selection.update(overrides)
    selection["input_signature"] = selection_input_signature(
        CFM,
        SENSIBLE,
        _geometry_signature(
            selection["room_w_ft"], selection["room_l_ft"], selection["room_h_ft"]),
        selection["type_label"],
        selection["app_key"],
        selection["max_nc"],
        selection["max_dp"],
        selection["selected_option_index"],
        selection["selected_option_key"],
    )
    return selection


def _rebuild(selection, **overrides):
    """Reader-style signature rebuilt from a stored selection."""
    kwargs = {
        "total_cfm": CFM,
        "sensible_load_btuh": SENSIBLE,
        "geometry_signature": _geometry_signature(
            selection.get("room_w_ft", 20.0),
            selection.get("room_l_ft", 20.0),
            selection.get("room_h_ft", 10.0),
        ),
        "type_label": selection.get("type_label", TYPE_LABEL),
        "application": selection.get("app_key", APP_KEY),
        "max_nc": selection.get("max_nc"),
        "max_dp_inwg": selection.get("max_dp", MAX_DP),
    }
    kwargs.update(overrides)
    return selection_signature_from_stored(selection, **kwargs)


# ── A. Signature consistency ─────────────────────────────────────────────────

def test_writer_and_reader_signatures_are_identical():
    """The exact regression: a writer signature must equal a reader signature."""
    selection = _stored_selection()
    writer = _signature()
    reader = _rebuild(selection)
    assert writer == reader
    assert writer == selection["input_signature"]
    assert selection_signatures_match(selection["input_signature"], reader)


def test_signature_schema_is_invariant():
    """Every signature has the same keys, whether or not a candidate is given."""
    no_candidate = selection_input_signature(
        CFM, SENSIBLE, _geometry_signature(), TYPE_LABEL, APP_KEY, None, MAX_DP)
    with_key = _signature()
    with_index = _signature(key=None)
    assert set(no_candidate) == set(with_key) == set(with_index)
    assert no_candidate["selected_option_key"] is None
    assert no_candidate["selected_option_index"] is None
    assert with_index["selected_option_index"] == 0
    assert with_index["selected_option_key"] is None


def test_different_candidates_never_compare_equal():
    a = _stored_selection(model="CCD-18", size_label='18"')
    b = _stored_selection(model="CCD-24", size_label='24"')
    assert a["input_signature"] != b["input_signature"]
    assert not selection_signatures_match(a["input_signature"], _rebuild(b))


def test_reader_that_omits_the_candidate_cannot_match():
    """Reproduces the original defect: the 7-argument reader call."""
    selection = _stored_selection()
    legacy_reader = selection_input_signature(
        CFM, SENSIBLE, _geometry_signature(), TYPE_LABEL, APP_KEY, None, MAX_DP)
    assert legacy_reader != selection["input_signature"]
    assert not selection_signatures_match(selection["input_signature"], legacy_reader)


def test_legacy_signature_without_candidate_keys_is_invalidated():
    """Old saved projects must be recalculated, never silently reused."""
    selection = _stored_selection()
    legacy = dict(selection["input_signature"])
    legacy.pop("selected_option_key")
    legacy.pop("selected_option_index")
    assert not selection_signatures_match(legacy, _rebuild(selection))


# ── B. Cache invalidation ────────────────────────────────────────────────────

_INPUT_CHANGES = {
    "airflow": {"total_cfm": CFM + 100.0},
    "sensible-load": {"sensible_load_btuh": SENSIBLE + 500.0},
    "geometry": {"geometry_signature": _geometry_signature(25.0, 20.0, 10.0)},
    "diffuser-type": {"type_label": "3-Slot (3SCD)"},
    "application": {"application": "conference"},
    "nc-limit": {"max_nc": 25.0},
    "pressure-drop-limit": {"max_dp_inwg": 0.30},
}


@pytest.mark.parametrize(
    "change", list(_INPUT_CHANGES.values()), ids=list(_INPUT_CHANGES))
def test_changed_engineering_input_invalidates_the_saved_selection(change):
    selection = _stored_selection()
    assert selection_signatures_match(selection["input_signature"], _rebuild(selection))
    changed = _rebuild(selection, **change)
    assert not selection_signatures_match(selection["input_signature"], changed)


def test_changed_candidate_index_invalidates_index_only_selection():
    """Index-only legacy selections still invalidate when the index moves."""
    selection = _stored_selection(key=None, index=0)
    assert selection["input_signature"]["selected_option_key"] is None
    assert selection_signatures_match(selection["input_signature"], _rebuild(selection))
    moved = dict(selection)
    moved["selected_option_index"] = 1
    assert not selection_signatures_match(
        selection["input_signature"], _rebuild(moved))


def test_changed_candidate_key_invalidates_the_saved_selection():
    selection = _stored_selection()
    changed = dict(selection)
    changed["selected_option_key"] = "CCD-18|18\"|1"
    assert not selection_signatures_match(
        selection["input_signature"], _rebuild(changed))


# ── C. Selection preservation on the Diffuser tab ────────────────────────────

def _tab_matches(item):
    from ui_shell import _diffuser_selection_matches_inputs

    return _diffuser_selection_matches_inputs(None, item)


def test_unchanged_inputs_keep_the_saved_selection():
    item = _item(diffuser_selection=_stored_selection())
    assert _tab_matches(item)


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(
            lambda item: item.update(equipment_airflow_cfm=CFM + 100.0),
            id="airflow",
        ),
        pytest.param(
            lambda item: item.update(sensible_btu=SENSIBLE + 500.0),
            id="sensible-load",
        ),
        pytest.param(
            lambda item: item.update(
                cad_room_data=RoomGeometry.from_vertices(
                    [(0, 0), (ft_to_m(25.0), 0),
                     (ft_to_m(25.0), ft_to_m(20.0)), (0, ft_to_m(20.0))],
                    ft_to_m(10.0),
                ).to_dict()),
            id="geometry",
        ),
    ],
)
def test_changed_inputs_make_the_tab_recalculate(mutate):
    item = _item(diffuser_selection=_stored_selection())
    assert _tab_matches(item)
    mutate(item)
    assert not _tab_matches(item)


def test_changed_candidate_makes_the_tab_recalculate():
    selection = _stored_selection()
    item = _item(diffuser_selection=selection)
    assert _tab_matches(item)
    # The stored signature still describes the old candidate; claiming a new
    # candidate without recalculating must not be treated as the same selection.
    selection["selected_option_key"] = "CCD-18|18\"|1"
    assert not _tab_matches(item)


def test_missing_signature_is_never_reused():
    selection = _stored_selection()
    selection.pop("input_signature")
    assert not _tab_matches(_item(diffuser_selection=selection))


# ── D. Reporting consistency ─────────────────────────────────────────────────

def test_report_reuses_the_user_selected_diffuser():
    selection = _stored_selection(rationale={"marker": "user-approved"})
    result = _solve_supply_diffuser(_item(diffuser_selection=selection))
    assert result.get("error") is None
    assert result["model"] == DEFAULT_MODEL
    assert result["size"] == DEFAULT_SIZE
    assert result["qty"] == 1
    assert result["positions"] == [(10.0, 10.0)]
    assert result["rationale"].get("marker") == "user-approved"


def test_report_recalculates_when_the_engineering_inputs_change():
    selection = _stored_selection(rationale={"marker": "user-approved"})
    item = _item(diffuser_selection=selection, sensible_btu=SENSIBLE + 2000.0)
    result = _solve_supply_diffuser(item)
    assert result.get("error") is None
    # A fresh calculation must not carry the stored user-approved marker.
    assert result.get("rationale", {}).get("marker") != "user-approved"


def test_report_does_not_reuse_a_failed_selection():
    selection = _stored_selection(
        success=False, status="infeasible", errors=["no feasible layout"])
    result = _solve_supply_diffuser(_item(diffuser_selection=selection))
    assert "error" in result
    assert result.get("model") is None


# ── E. Persistence round trip ────────────────────────────────────────────────

def test_project_round_trip_keeps_the_selected_diffuser(qapp, tmp_path):
    """Save a user-selected diffuser, reopen, open the tab: it must survive."""
    from PySide6.QtWidgets import QMessageBox

    import main
    import ui_shell

    # Keep the test headless and non-interactive.
    for name in ("warning", "information", "critical"):
        setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.Ok))
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)

    selection = _stored_selection(rationale={"marker": "user-approved"})
    path = tmp_path / "signature-round-trip.ductdx"

    saver = main.App()
    saver.cart = {"SYS-1": _item(diffuser_selection=dict(selection))}
    assert saver.save_project(str(path)) is not False
    assert path.exists()

    opener = main.App()
    assert opener.open_project(str(path)) is not False

    restored = opener.cart["SYS-1"]["diffuser_selection"]
    assert restored["model"] == DEFAULT_MODEL
    assert restored["size"] == DEFAULT_SIZE
    assert restored["qty"] == 1
    assert restored["selected_option_key"] == DEFAULT_KEY
    assert restored["input_signature"] == selection["input_signature"]

    # Opening the Diffuser Selection tab must not silently replace the choice.
    ui_shell.go_page(opener, ui_shell.P_DIFF)

    after = opener.cart["SYS-1"]["diffuser_selection"]
    assert after["model"] == DEFAULT_MODEL
    assert after["size"] == DEFAULT_SIZE
    assert after["qty"] == 1
    assert [list(map(float, point)) for point in after["positions"]] == [[10.0, 10.0]]
    assert ui_shell._diffuser_selection_matches_inputs(
        opener, opener.cart["SYS-1"])
    assert opener._diffuser_calculation_pending is False
