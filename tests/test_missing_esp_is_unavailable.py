from types import SimpleNamespace

import pytest

import main


class _TextInput:
    def __init__(self, value=""):
        self.value = value

    def text(self):
        return self.value

    def blockSignals(self, value):
        return False

    def setText(self, value):
        self.value = value

    def clear(self):
        self.value = ""

    def currentText(self):
        return self.value


class _Widget:
    def __init__(self):
        self.value = None

    def setText(self, value):
        self.value = value

    def setStyleSheet(self, value):
        self.style = value

    def setEnabled(self, value):
        self.enabled = value


class _NumberInput:
    def value(self):
        return 0


class _CheckInput:
    def isChecked(self):
        return False


class _Table:
    def clearContents(self):
        self.cleared = True

    def setRowCount(self, value):
        self.row_count = value

    def setColumnCount(self, value):
        self.column_count = value


def _app_with_missing_esp():
    app = main.App.__new__(main.App)
    app.ocr = None
    app.btu = _TextInput("24000")
    app.sens = _TextInput("18000")
    app.cfm = _TextInput("800")
    app.esp = _TextInput()
    app.esp_source = _TextInput()
    app.heat = _TextInput("0")
    app._hap_validation_status = "VALID"
    app._esp_is_estimate = False
    app._project_loading = False
    app.table = _Table()
    app.export = _Widget()
    app.summary = _Widget()
    app.status = _Widget()
    app.stale_banner = None
    return app


def test_missing_hap_esp_clears_the_field_without_a_cfm_based_value():
    app = _app_with_missing_esp()
    app.esp.setText("0.20")

    assert not app._apply_imported_esp(None)

    assert app.esp.text() == ""


def test_hap_esp_import_records_source_filename_and_revision():
    app = _app_with_missing_esp()
    app.esp_source = _TextInput()
    app._hap_import_lifecycle = {
        "current": {"source_filename": "design.rtf", "import_revision": 3}
    }

    assert main.App._apply_imported_esp(app, 0.18)

    assert app.esp.text() == "0.180"
    assert app.esp_source.text() == "HAP report design.rtf (import revision 3)"
    assert app._esp_provenance_status == "SOURCE_RECORDED"
    assert app._esp_value_origin == "HAP_IMPORT"


def test_equipment_search_blocks_when_esp_is_missing():
    app = _app_with_missing_esp()

    main.App.search(app)

    assert app._last_search_blocked
    assert app.table.cleared
    assert app.table.row_count == 0
    assert app.export.enabled is False
    assert "ESP is unavailable" in app.status.value


def test_equipment_search_blocks_preliminary_calculator_value():
    app = _app_with_missing_esp()
    app.esp.setText("0.20")
    app._esp_is_estimate = True

    main.App.search(app)

    assert app._last_search_blocked
    assert "preliminary" in app.status.value


def test_equipment_search_blocks_manual_esp_without_source_reference():
    app = _app_with_missing_esp()
    app.esp.setText("0.20")

    main.App.search(app)

    assert app._last_search_blocked
    assert "source/reference" in app.status.value


def test_manual_esp_edit_clears_preliminary_estimate_state():
    app = _app_with_missing_esp()
    app._esp_is_estimate = True
    app._mark_project_dirty = lambda: None

    app._on_esp_input_changed("0.20")

    assert not app._esp_is_estimate


def test_preliminary_esp_is_not_persisted_as_a_selection_input():
    app = main.App.__new__(main.App)
    for name in (
        "btu",
        "sens",
        "cfm",
        "heat",
        "esp",
        "max_sound",
        "ceiling_void",
        "ceiling_clear",
        "drain_run",
        "catalog_family",
        "phase",
        "outdoor_temp",
        "fan_speed",
    ):
        setattr(app, name, _TextInput("0.20" if name == "esp" else ""))
    app.ceiling_enforce = _CheckInput()
    app.capm = _NumberInput()
    app.afm = _NumberInput()
    app.safm = _NumberInput()
    app._esp_is_estimate = True

    inputs = app._project_selection_inputs()

    assert inputs["esp"] == ""


def test_phase_three_requirement_rejects_missing_esp():
    app = main.App.__new__(main.App)
    app.esp = _TextInput()
    app.max_sound = _TextInput()
    app.project_room_service = SimpleNamespace(has_rooms=False)

    with pytest.raises(ValueError, match="documented system ESP is required"):
        app._p3_requirement_for_room({})


def test_phase_three_requirement_rejects_preliminary_estimate():
    app = main.App.__new__(main.App)
    app.esp = _TextInput("0.20")
    app.max_sound = _TextInput()
    app.project_room_service = SimpleNamespace(has_rooms=False)
    app._esp_is_estimate = True

    with pytest.raises(ValueError, match="preliminary estimate"):
        app._p3_requirement_for_room({})


def test_preliminary_estimate_is_rejected_even_when_hap_room_has_an_esp():
    app = main.App.__new__(main.App)
    app.esp = _TextInput("0.20")
    app.max_sound = _TextInput()
    app.project_room_service = SimpleNamespace(has_rooms=False)
    app._esp_is_estimate = True

    with pytest.raises(ValueError, match="preliminary estimate"):
        app._p3_requirement_for_room({"esp": 0.25})


def test_requirement_captures_esp_source_as_provenance():
    app = main.App.__new__(main.App)
    app.esp = _TextInput("0.20")
    app.esp_source = _TextInput("Equipment schedule, page 4")
    app.max_sound = _TextInput()
    app.project_room_service = SimpleNamespace(has_rooms=False)
    app._esp_is_estimate = False
    app._esp_provenance_status = "USER_ENTERED_SOURCE_NOT_CAPTURED"
    app._esp_value_origin = "USER_ENTERED"
    app.phase = _TextInput("Any")

    requirement = app._p3_requirement_for_room({
        "room_id": "R-1",
        "room_name": "Office",
        "system_id": "SYS-1",
        "total_btuh": 24_000,
        "sensible_btuh": 18_000,
        "airflow_cfm": 800,
    })

    assert requirement.provenance["required_esp"] == {
        "status": "SOURCE_RECORDED",
        "value_inwg": 0.2,
        "source_reference": "Equipment schedule, page 4",
        "source_kind": "USER_ENTERED",
    }


def test_p3_rejects_user_entered_esp_without_source_reference():
    app = main.App.__new__(main.App)
    app.esp = _TextInput("0.20")
    app.max_sound = _TextInput()
    app.project_room_service = SimpleNamespace(has_rooms=False)
    app._esp_is_estimate = False
    app._esp_value_origin = "USER_ENTERED"
    app.phase = _TextInput("Any")

    with pytest.raises(ValueError, match="source/reference"):
        app._p3_requirement_for_room({
            "room_id": "R-1",
            "room_name": "Office",
            "system_id": "SYS-1",
            "total_btuh": 24_000,
            "sensible_btuh": 18_000,
            "airflow_cfm": 800,
        })


def test_missing_p3_esp_clears_old_candidates_and_disables_confirmation():
    app = main.App.__new__(main.App)
    app._p3_build_requirement = lambda: _raise_missing_esp()
    app._p3_requirement = object()
    app._p3_outcome = object()
    app._p3_rows = [object()]
    app.p3_requirement = _Widget()
    app.p3_search_btn = _Widget()
    app.p3_table = _Table()
    app.p3_confirm_btn = _Widget()

    app._p3_load_requirement()

    assert app._p3_requirement is None
    assert app._p3_outcome is None
    assert app._p3_rows == []
    assert app.p3_search_btn.enabled is False
    assert app.p3_table.row_count == 0
    assert app.p3_table.column_count == 0
    assert app.p3_confirm_btn.enabled is False


def _raise_missing_esp():
    raise ValueError("A documented system ESP is required before equipment selection.")
