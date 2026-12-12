"""Regression tests for per-system diffuser UI state synchronization."""

import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")


class FakeWidget:
    def __init__(self, value=None, *, blocked=False):
        self._value = value
        self._blocked = blocked
        self.enabled = True
        self.tooltip = ""

    def blockSignals(self, blocked):
        previous = self._blocked
        self._blocked = blocked
        return previous

    def signalsBlocked(self):
        return self._blocked

    def setValue(self, value):
        self._value = value

    def value(self):
        return self._value

    def setCurrentText(self, value):
        self._value = value

    def currentText(self):
        return self._value

    def currentData(self):
        return self._value

    def findData(self, value):
        return 0 if value == self._value else -1

    def setCurrentIndex(self, index):
        self._value = "hard_limit" if index == 0 else self._value

    def setEnabled(self, enabled):
        self.enabled = enabled

    def setToolTip(self, text):
        self.tooltip = text

    def setText(self, text):
        self._value = text


class FakeCombo(FakeWidget):
    def __init__(self, items=(), current="", *, blocked=False):
        super().__init__(current, blocked=blocked)
        self.items = list(items)
        self.index = self.items.index(current) if current in self.items else -1

    def clear(self):
        self.items.clear()
        self.index = -1
        self._value = ""

    def addItem(self, text, data=None):
        self.items.append(text)
        if self.index < 0:
            self.index = 0
            self._value = text

    def count(self):
        return len(self.items)

    def findText(self, text):
        try:
            return self.items.index(text)
        except ValueError:
            return -1

    def setCurrentIndex(self, index):
        self.index = index
        self._value = self.items[index] if 0 <= index < len(self.items) else ""

    def currentIndex(self):
        return self.index

    def currentData(self):
        return None


def _fake_app_for_candidate_guards(system="SYS-B"):
    import main

    app = main.App.__new__(main.App)
    app.diff_sys_combo = SimpleNamespace(currentText=lambda: system)
    app.cart = {system: {"diffuser_selection": {"selected_option_key": "persisted"}}}
    app.diff_candidate_combo = FakeCombo(["old candidate"], "old candidate")
    app._diffuser_candidate_options = []
    app._diffuser_candidate_system_key = "SYS-A"
    app._diffuser_calculation_pending = False
    app._diffuser_quantity_option_keys = set()
    app._calculate_current_diffuser = lambda: pytest.fail(
        "a candidate from another system must not trigger recalculation")
    app._mark_project_dirty = lambda: pytest.fail(
        "a candidate from another system must not mutate project state")
    return app


def test_clearing_candidate_state_disables_all_candidate_controls():
    import main

    app = main.App.__new__(main.App)
    app.diff_candidate_combo = FakeCombo(["stale A"])
    app.diff_quantity_label = FakeWidget("Quantity: 4")
    app.diff_qty_minus_btn = FakeWidget()
    app.diff_qty_plus_btn = FakeWidget()
    app._diffuser_candidate_options = [object()]
    app._diffuser_quantity_option_keys = {"stale"}
    app._diffuser_candidate_system_key = "SYS-A"

    app._clear_diffuser_candidate_choices()

    assert app.diff_candidate_combo.count() == 0
    assert not app.diff_candidate_combo.enabled
    assert app.diff_quantity_label._value == "Quantity: —"
    assert not app.diff_qty_minus_btn.enabled
    assert not app.diff_qty_plus_btn.enabled
    assert app._diffuser_candidate_options == []
    assert app._diffuser_quantity_option_keys == set()
    assert app._diffuser_candidate_system_key is None


def test_candidate_change_from_previous_system_is_ignored():
    app = _fake_app_for_candidate_guards()

    app._on_diffuser_candidate_changed()

    assert app.cart["SYS-B"]["diffuser_selection"]["selected_option_key"] == "persisted"


def test_quantity_change_from_previous_system_is_ignored():
    app = _fake_app_for_candidate_guards()

    app._adjust_diffuser_quantity(1)

    assert app.cart["SYS-B"]["diffuser_selection"]["selected_option_key"] == "persisted"


def test_pending_calculation_rejects_candidate_change():
    app = _fake_app_for_candidate_guards()
    app._diffuser_candidate_system_key = "SYS-B"
    app._diffuser_calculation_pending = True

    app._on_diffuser_candidate_changed()

    assert app.cart["SYS-B"]["diffuser_selection"]["selected_option_key"] == "persisted"


def test_refresh_restores_system_by_stable_key_not_previous_index():
    from ui_shell import _restore_combo_text

    combo = FakeCombo(["SYS-B", "SYS-A"], "SYS-B")

    _restore_combo_text(combo, "SYS-A")

    assert combo.currentText() == "SYS-A"


def test_refresh_falls_back_when_previous_system_was_removed():
    from ui_shell import _restore_combo_text

    combo = FakeCombo(["SYS-C", "SYS-B"], "SYS-C")

    _restore_combo_text(combo, "SYS-A")

    assert combo.currentText() == "SYS-C"


def test_switching_system_uses_explicit_defaults_and_restores_signal_states():
    import main

    app = main.App.__new__(main.App)
    app.diff_sys_combo = SimpleNamespace(currentText=lambda: "SYS-B")
    app.cart = {"SYS-B": {
        "floor_area_ft2": 400,
        "return_cfm": 120,
        "vcd_duct_width_mm": 0,
        "vcd_duct_height_mm": 0,
        "rvcd_diameter_in": 0,
    }}
    app.diff_width = FakeWidget(99, blocked=True)
    app.diff_length = FakeWidget(88)
    app.diff_height = FakeWidget(77)
    app.diff_max_nc = FakeWidget(45)
    app.diff_max_dp = FakeWidget(0.65)
    app.diff_pressure_mode = FakeWidget("hard_limit")
    app.diff_return_cfm = FakeWidget(0)
    app.diff_vcd_width_mm = FakeWidget(12)
    app.diff_vcd_height_mm = FakeWidget(24)
    app.diff_rvcd_diameter_in = FakeWidget(8)
    app.diff_app_combo = FakeWidget("Server Room")
    app.diff_type_combo = FakeWidget("Square 3-way (3SCD)")
    app.diff_rvcd_pressure_class = FakeWidget("HP")
    app.diff_canvas = SimpleNamespace(cad_room=None, positions=[])
    app.diff_qty_minus_btn = FakeWidget()
    app.diff_qty_plus_btn = FakeWidget()
    app.diff_candidate_combo = FakeCombo(["stale"])
    app.diff_quantity_label = FakeWidget("Quantity: 2")
    app._diffuser_candidate_options = [object()]
    app._diffuser_candidate_system_key = "SYS-A"
    app._diffuser_quantity_option_keys = {"stale"}
    app._diffuser_active_system_key = "SYS-A"
    app._invalidate_diffuser_fallback = lambda: None
    app._cancel_diffuser_worker = lambda: None
    app._pending_diffuser_request = ("old", "SYS-A", False)
    app._calculate_current_diffuser = lambda: None

    app._on_diffuser_sys_changed(recalculate=True)

    assert app.diff_width.value() == pytest.approx(20.0)
    assert app.diff_length.value() == pytest.approx(20.0)
    assert app.diff_height.value() == pytest.approx(10.0)
    assert app.diff_app_combo.currentText() == "Office (Private)"
    assert app.diff_type_combo.currentText() == "Circular (CCD)"
    assert app.diff_max_nc.value() == pytest.approx(0.0)
    assert app.diff_max_dp.value() == pytest.approx(0.20)
    assert app.diff_rvcd_pressure_class.currentText() == "LP"
    assert app.diff_width.signalsBlocked() is True
    assert app.diff_length.signalsBlocked() is False
    assert app._pending_diffuser_request is None
    assert app._diffuser_candidate_system_key is None
