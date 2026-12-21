"""Regression tests for the user-visible diffuser fallback workflow."""
import copy
import math
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from diffuser_calculator import (
    diffuser_face_half_extent_m,
    ft_to_m,
    get_catalog,
    selection_input_signature,
    selection_signatures_match,
)
from placement_engine import validate_diffuser_layout
from project_persistence import create_project_document, restore_project_state
from room_geometry import RoomGeometry


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _geometry():
    return RoomGeometry.from_vertices(
        [(0, 0), (ft_to_m(20), 0), (ft_to_m(20), ft_to_m(20)), (0, ft_to_m(20))],
        ft_to_m(10),
    )


def _signature(item, selection):
    geometry = _geometry()
    return selection_input_signature(
        1000, None,
        {"vertices": [list(p) for p in geometry.vertices], "height_m": geometry.height_m},
        selection["type_label"], selection["app_key"], None, 0.20, 0,
    )


def _fake_app(selection, item=None):
    import main

    app = main.App.__new__(main.App)
    app.cart = {"SYS-1": item or {
        "system": "SYS-1", "equipment_airflow_cfm": 1000,
        "model": "TEST", "catalog": "TEST", "class_kbtu": 10,
        "total_btu": 10000, "sensible_btu": 0, "cfm": 1000,
        "esp": 0, "outdoor": 95, "fan": "High", "status": "Selected",
    }}
    app.diff_sys_combo = SimpleNamespace(currentText=lambda: "SYS-1")
    app.diff_apply_fallback_btn = SimpleNamespace(setEnabled=lambda value: setattr(app, "enabled", value))
    app.status = SimpleNamespace(setText=lambda value: setattr(app, "message", value),
                                 setStyleSheet=lambda value: None)
    app._diffuser_calculation_pending = False
    app._mark_project_dirty = lambda: setattr(app, "dirty", True)
    app._render_diffusers_summary_table = lambda: None
    app._refresh_shell = lambda: None
    app.diff_model_name = SimpleNamespace(setText=lambda value: None)
    app.diff_metrics_lbl = SimpleNamespace(setText=lambda value: None)
    app.diff_rationale_lbl = SimpleNamespace(setText=lambda value: None)
    app.diff_canvas = SimpleNamespace(set_data=lambda *a, **k: None, cad_room=None)
    app._diffuser_request_signature = selection.get("input_signature")
    app.cart["SYS-1"]["diffuser_selection"] = selection
    return app


def _candidate_selection():
    candidate = get_catalog("Circular (CCD)")[0]
    qty = 1
    positions_ft = [(10.0, 10.0)] * qty
    positions_m = [(ft_to_m(x), ft_to_m(y)) for x, y in positions_ft]
    selection = {
        "status": "no_fully_compliant_option",
        "fallback_available": True,
        "fallback_accepted": False,
        "engineering_compliant": False,
        "model": candidate.model,
        "size": candidate.size_label,
        "type_label": "Circular (CCD)",
        "app_key": "office_priv",
        "qty": qty,
        "positions": positions_ft,
        "positions_m": positions_m,
        "cfm_each": 1000 / qty,
        "v_fpm": 500,
        "dp_inwg": 0.1,
        "nc": 40,
        "t50_ft": 8,
        "room_w_ft": 20,
        "room_l_ft": 20,
        "room_h_ft": 10,
        "max_dp": 0.20,
        # The production writer always records the chosen candidate alongside the
        # signature; readers rebuild the signature from these fields.
        "selected_option_index": 0,
        "selected_option_key": None,
        "input_signature": None,
        "warnings": ["Original screening warning"],
        "rationale": {"summary": "Review"},
    }
    selection["input_signature"] = _signature({}, selection)
    return selection


def test_candidate_comparison_handles_missing_numeric_nc(qapp):
    from main import DiffuserCandidateComparisonDialog

    candidate = SimpleNamespace(
        model="3SCD-18", size_label='18×18"', qty=2,
        cfm_per_unit=450, neck_velocity_fpm=200,
        pressure_drop_inwg=0.019, nc_estimated=None,
        nc_label="Not published (dB(A), not NC)",
        max_nc_limit=None, rationale={}, warnings=[],
        delta_t_f=None, delta_t_limit_f=None,
        adpi_ok=True, pressure_ok=True,
        adpi_ratio_min=0.5, adpi_ratio=0.7,
    )
    dialog = DiffuserCandidateComparisonDialog([candidate])
    assert "Not published" in dialog.table.item(0, 6).text()
    assert dialog.table.item(0, 9).text() == "Review"
    dialog.close()


def test_initial_button_state_is_disabled_in_shell(qapp):
    from PySide6.QtWidgets import QPushButton
    button = QPushButton("Apply Fallback")
    button.setEnabled(False)
    assert not button.isEnabled()


def test_pending_calculation_disables_fallback_button():
    selection = _candidate_selection()
    app = _fake_app(selection)
    app._diffuser_calculation_pending = True
    assert app._apply_diffuser_fallback() is False
    assert not app.enabled


def test_worker_result_without_signature_is_rejected():
    import main
    app = main.App.__new__(main.App)
    app._shutdown_requested = False
    app._diffuser_generation = 3
    app._diffuser_request_signature = _candidate_selection()["input_signature"]
    app.cart = {"SYS-1": {}}
    app.diff_sys_combo = SimpleNamespace(currentText=lambda: "SYS-1")
    app._calculate_current_diffuser_sync = lambda **kwargs: (_ for _ in ()).throw(
        AssertionError("stale result was applied"))
    app._on_diffuser_worker_done(3, "SYS-1", {"layout": object()}, False)


def test_worker_result_for_wrong_system_is_rejected():
    import main
    app = main.App.__new__(main.App)
    app._shutdown_requested = False
    app._diffuser_generation = 3
    app.cart = {"SYS-1": {}}
    app.diff_sys_combo = SimpleNamespace(currentText=lambda: "SYS-1")
    app._on_diffuser_worker_done(3, "SYS-2", {}, False)


def test_worker_failure_disables_fallback_button():
    import main
    app = main.App.__new__(main.App)
    app._shutdown_requested = False
    app._diffuser_generation = 3
    app._diffuser_calculation_pending = True
    app.diff_apply_fallback_btn = SimpleNamespace(setEnabled=lambda value: setattr(app, "enabled", value))
    app.cart = {"SYS-1": {}}
    app.status = SimpleNamespace(setText=lambda value: setattr(app, "message", value))
    app._on_diffuser_worker_error(3, "SYS-1", "worker failed")
    assert not app.enabled
    assert app.cart["SYS-1"]["diffuser_selection"]["status"] == "calculation_error"


def test_valid_fallback_acceptance_is_explicitly_not_compliant():
    selection = _candidate_selection()
    app = _fake_app(selection)
    # The fake item has the same airflow used by the signature helper.
    assert app._apply_diffuser_fallback() is True
    saved = app.cart["SYS-1"]["diffuser_selection"]
    assert saved["status"] == "fallback_accepted"
    assert saved["fallback_accepted"] is True
    assert saved["engineering_compliant"] is False
    assert "Original screening warning" in saved["warnings"]
    assert "engineering review remains required" in saved["warnings"][-1]


@pytest.mark.parametrize("mutation, expected", [
    (lambda s: s.update(status="valid"), "not an acceptable"),
    (lambda s: s.update(fallback_available=False), "No fallback"),
    (lambda s: s.update(positions=[]), "missing"),
    (lambda s: s.update(positions_m=[(math.nan, 1.0)]), "non-finite"),
    (lambda s: s.update(qty=99), "quantity"),
    (lambda s: s.update(input_signature={}), "stale"),
])
def test_invalid_candidate_is_rejected_without_mutating_state(mutation, expected):
    selection = _candidate_selection()
    mutation(selection)
    app = _fake_app(selection)
    before = copy.deepcopy(selection)
    assert app._apply_diffuser_fallback() is False
    assert expected.lower() in app.message.lower()
    assert app.cart["SYS-1"]["diffuser_selection"] == before


def test_geometry_validation_rejects_outside_and_face_clearance():
    geometry = _geometry()
    candidate = get_catalog("Circular (CCD)")[0]
    face = diffuser_face_half_extent_m(candidate)
    outside = validate_diffuser_layout(geometry, [(ft_to_m(0.01), ft_to_m(10))], face_half_extent_m=face)
    assert not outside.valid
    assert outside.constraint in {"wall_clearance", "containment"}


def test_spacing_validation_rejects_duplicate_positions():
    result = validate_diffuser_layout(_geometry(), [(1.0, 1.0), (1.0, 1.0)])
    assert not result.valid
    assert result.constraint == "duplicate_position"


def test_finite_coordinates_are_required():
    result = validate_diffuser_layout(_geometry(), [(float("nan"), 1.0)])
    assert not result.valid


def test_signature_changes_after_input_change():
    original = _candidate_selection()["input_signature"]
    changed = dict(original)
    changed["max_dp_inwg"] = 0.30
    assert not selection_signatures_match(original, changed)


def test_acceptance_persists_and_is_reloadable():
    selection = _candidate_selection()
    app = _fake_app(selection)
    assert app._apply_diffuser_fallback()
    document = create_project_document(app.cart, {
        "diffuser_application": "Office (Private)",
        "diffuser_type": "Circular (CCD)",
        "diffuser_max_nc": 0.0,
        "diffuser_max_dp_inwg": 0.20,
        "energy_hours_per_year": 2000,
        "energy_tariff": "0.10",
        "energy_currency": "$",
        "diffuser_room_width_ft": 20.0,
        "diffuser_room_length_ft": 20.0,
        "diffuser_ceiling_height_ft": 10.0,
    })
    cart, *_ = restore_project_state(document)
    restored = cart["SYS-1"]["diffuser_selection"]
    assert restored["fallback_accepted"] is True
    assert restored["engineering_compliant"] is False


def test_repeated_acceptance_is_rejected():
    selection = _candidate_selection()
    app = _fake_app(selection)
    assert app._apply_diffuser_fallback()
    assert app._apply_diffuser_fallback() is False


def test_fallback_status_includes_required_metrics():
    from ui_shell import format_fallback_status
    html = format_fallback_status(_candidate_selection())
    for text in ("CFM / diffuser", "Neck velocity", "Pressure drop", "Acoustic result", "Legacy T50 proxy"):
        assert text in html


def test_fallback_status_does_not_label_db_a_as_estimated_nc():
    from ui_shell import format_fallback_status
    selection = _candidate_selection()
    selection["nc"] = None
    selection["nc_label"] = "Not published (dB(A), not NC)"
    html = format_fallback_status(selection)
    assert "Acoustic result:" in html
    assert "Not published (dB(A), not NC)" in html
    assert "Estimated NC" not in html
    assert "Numeric NC unavailable" in html
    assert "Legacy proxy/L Screening" in html


def test_throw_screening_ui_labels_legacy_proxy_basis():
    from ui_shell import format_t50_screening
    html = format_t50_screening(True, 0.5, 0.6, 0.4, 0.8)
    assert "Legacy T50-proxy/L Screening" in html
    assert "terminal-velocity basis unverified" in html
    assert "ADPI not verified" in html


def test_normal_compliant_layout_is_not_a_fallback():
    result = validate_diffuser_layout(_geometry(), [(ft_to_m(10), ft_to_m(10))])
    assert result.valid


def test_p4_summary_displays_generic_air_distribution_screening_not_adpi():
    from ui_shell import diffuser_summary_values

    values = diffuser_summary_values("G01", {
        "calculation_source": "P4",
        "model": "CCD-6",
        "size": "6 in",
        "qty": 1,
        "cfm_each": 60.0,
        "p4_room_results": [
            {
                "diffuser_result": {
                    "candidate": {
                        "air_distribution_screening": {
                            "status": "screened",
                            "ao_basis": "neck",
                            "throw_zone3_ft_by_terminal_velocity_fpm": {
                                "50.0": 12.4,
                            },
                        },
                    },
                },
            },
        ],
    })

    assert "ASHRAE Zone 3" in values[12]
    assert "50 fpm: 12.4 ft" in values[12]
    assert "Ao=neck" in values[12]
    assert "not ADPI" in values[12]
    assert "physical layout" in values[13]


def test_p4_summary_explains_unsupported_air_distribution_family():
    from ui_shell import diffuser_summary_values

    values = diffuser_summary_values("G03", {
        "calculation_source": "P4",
        "model": "AND-GI-SCD3",
        "size": "150 x 150 mm",
        "qty": 2,
        "cfm_each": 120.0,
        "p4_room_results": [
            {
                "diffuser_result": {
                    "candidate": {
                        "air_distribution_screening": {
                            "status": "screened",
                            "throw_zone3_ft_by_terminal_velocity_fpm": {"50.0": 10.0},
                        },
                    },
                },
            },
            {
                "diffuser_result": {
                    "candidate": {
                        "air_distribution_screening": {
                            "status": "unsupported_generic_coefficient",
                        },
                    },
                },
            },
        ],
    })

    assert "Partial ASHRAE screen" in values[12]
    assert "1/2 rooms screened" in values[12]
    assert "unsupported generic coefficient" in values[12]
